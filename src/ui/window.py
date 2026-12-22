"""Five-tab Ultra Lite shell; service-backed actions stay disabled until implemented."""
from datetime import datetime, timezone
import time
import sqlite3
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QByteArray, Qt, QTimer
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFormLayout, QFrame,
    QHBoxLayout, QMainWindow, QPlainTextEdit, QPushButton, QRadioButton, QSpinBox, QMessageBox,
    QStackedWidget, QVBoxLayout, QWidget, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QProgressBar)

from ..core.foundation import (DEFAULTS, MAX_NUMBER, POLICIES, ROLES, VERSION,
                                PRIORITY_SECONDS, GENERAL_SECONDS, rules)
from ..core.playstyles import Profiles, DEFAULT_PROFILES, LABELS, key
from ..core.suitability import Suitability
from ..core.official_roles import CLASSES
from ..core.ranking import RankingSearch, candidates, role_options, vehicle_row, slug
from ..core.statistics_cache import StatisticsCache
from ..core.tomato_browser import PublicBrowser
from ..core.tomato_dom import EvidenceUnavailable
from ..core.configured import ConfiguredProvider
from ..core.configuration import SetupService
from ..core.progression import ProgressionService,RouteEvidence,write_checklist
from ..core.progress import ProgressAdvice, current_tank, latest_objective, objective_text, brief_step
from ..core.affordability import AccountEvidence
from .widgets import STYLE, SearchDropdown, label, panel, scroll_page

PAGES = ("Progress", "Research Path", "Calculator", "Tank Setup", "Settings")


def choice(items):
    field = QComboBox()
    field.addItems(items)
    return field


def unavailable_button(text):
    button = QPushButton(text)
    button.setEnabled(False)
    return button


class Window(QMainWindow):
    def __init__(self, settings, logger, accounts=None, connector=None):
        super().__init__()
        self.settings, self.logger, self.accounts = settings, logger, accounts
        self.connector = connector
        self.updates=None
        self.controls = {}
        self.reference_cache = None
        self.scorer = None
        self.setup_service = None
        self.setup_future = None
        self.setup_epoch = 0
        self.setup_watch = []
        self.setup_crew_watch=[];self.progress_crew_watch=[];self.crew_roster_watch=False;self.setup_roster_watch=False
        self.progress_crew_token=None;self.progress_crew_plan=None;self.perk_advice=[]
        self.advice_service=None;self.advice_future=None;self.advice_token=None;self.advice_job=None
        self.advice_watch=[];self.advice_tank=None;self.advice_result=None
        self.advice_timer=QTimer(self);self.advice_timer.setInterval(100);self.advice_timer.timeout.connect(self.finish_advice)
        self.setup_last = None
        self.setup_timer = QTimer(self)
        self.setup_timer.setInterval(100)
        self.setup_timer.timeout.connect(self.finish_setup)
        self.profile_store = Profiles(settings.db)
        self.score_executor = ThreadPoolExecutor(max_workers=1)
        self.route_service=None;self.route_future=None;self.route_token=None;self.route_job=None;self.route_epoch=0;self.route_failed_token=None
        self.route_timer=QTimer(self);self.route_timer.setInterval(100);self.route_timer.timeout.connect(self.finish_route)
        self.rank_search = None
        self.rank_in_step = False
        self.rank_browser = None
        self.rank_cache = None
        self.rank_close_pending = False
        self.score_epoch = 0
        self.score_timer = QTimer(self)
        self.score_timer.setSingleShot(True)
        self.score_timer.setInterval(0)
        self.score_timer.timeout.connect(self.finish_calculation)
        self.result_rows = []
        self.preview_account = None
        self.preview_generation = None
        self.reference_vehicles = []
        self.garage_ids = None
        self.rendered_account_key = None
        self.setWindowTitle("Quartermaster Ultra Lite — v"+VERSION)
        self.setMinimumSize(680, 460)
        self.resize(900, 660)
        self.setStyleSheet(STYLE)
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        header = QFrame(objectName="header")
        row = QHBoxLayout(header)
        row.setContentsMargins(14, 10, 14, 10)
        brand = label("Quartermaster Ultra Lite", "brand")
        brand.setWordWrap(False)
        row.addWidget(brand)
        row.addStretch()
        self.account_header = label("Account: unavailable\nRegion: —", "muted")
        row.addWidget(self.account_header)
        self.connection_header = label("Offline\nLast sync: never", "warning")
        row.addWidget(self.connection_header)
        outer.addWidget(header)
        self.account_selector = SearchDropdown("Select saved account")
        self.account_selector.setAccessibleName("Select saved account offline")
        self.account_selector.selectionChanged.connect(self.select_saved_account)
        self.account_selector.hide()
        outer.addWidget(self.account_selector)
        nav = QFrame(objectName="navigation")
        bar = QHBoxLayout(nav)
        bar.setContentsMargins(12, 5, 12, 7)
        self.buttons, self.pages = {}, {}
        self.nav = QButtonGroup(self)
        self.nav.setExclusive(True)
        self.stack = QStackedWidget()
        builders = (self.progress, self.research_path, self.calculator, self.tank_setup, self.settings_page)
        for name, builder in zip(PAGES, builders):
            button = QPushButton(name)
            button.setCheckable(True)
            self.nav.addButton(button)
            self.buttons[name] = button
            bar.addWidget(button, 1)
            button.clicked.connect(lambda checked=False, page=name: self.navigate(page))
            page = builder()
            self.pages[name] = page
            self.stack.addWidget(page)
        outer.addWidget(nav)
        outer.addWidget(self.stack, 1)
        self.statusBar().showMessage(settings.warning or "Development foundation • no account data")
        self.navigate("Progress")
        self.render_account()
        if connector is not None:
            self.setup_tank.selectionChanged.connect(lambda _: self.refresh_connector_priority())
            self.render_connector()

    def select_saved_account(self, key):
        if self.accounts is None or key is None:
            return
        try:
            self.accounts.select(key)
        except (ValueError, OSError, sqlite3.Error):
            self.statusBar().showMessage("Account selection failed; saved data retained.")
        self.render_account()
        if self.connector is not None:self.render_connector()

    def refresh_connector_priority(self):
        c=self.connector
        if c is None or not c.ready():return
        state=self.accounts.view() or {}
        progression=state.get("progression") or {}
        target=progression.get("target") or {}
        route=progression.get("route") or []
        if target.get("status")=="completed":target={}
        # Current objective, actual progression tank and actionable advice first.
        step=route[0] if isinstance(route,list) and route and isinstance(route[0],dict) else {}
        ids=list(dict.fromkeys(x for x in [step.get("tank_id"),step.get("crew_source_tank_id"),self.advice_tank,target.get("current_tank_id"),target.get("tank_id"),self.setup_tank.current_data(),step.get("removal_tank_id")]+[r.get("tank_id") for r in route]+[r.get("removal_tank_id") for r in route] if type(x) is int and 0<x<=0xffffffff))[:8]
        crew=list(dict.fromkeys(([step["crew_id"]] if type(step.get("crew_id")) is int else [])+self.progress_crew_watch+self.setup_crew_watch+[r["crew_id"] for r in route if type(r.get("crew_id")) is int]))[:32]
        # Roster changes are detected on the priority cadence; request newly
        # observed IDs as well as named recommendations, bounded to 32.
        if self.crew_roster_watch or self.setup_roster_watch:
            e=AccountEvidence(state,self.reference_cache.reference.active["game_version"] if self.reference_cache and hasattr(self.reference_cache,"reference") else None)
            pr=e.section("priority_crew") or {};general=e.section("crew") or {}
            known=set((general.get("members") or {}))
            crew=list(dict.fromkeys(crew+[i for i in pr.get("roster_ids") or [] if str(i) not in known]))[:32]
        c.set_priority(tank_ids=ids,crew_ids=crew,item_ids=list(dict.fromkeys(([step["item_id"]] if type(step.get("item_id")) is int else [])+self.advice_watch+self.setup_watch+[r["item_id"] for r in route if type(r.get("item_id")) is int]))[:64],watch_roster=self.crew_roster_watch or self.setup_roster_watch)

    def render_connector(self):
        c=self.connector
        if c is None:return
        state=self.accounts.view()
        stamp=datetime.fromtimestamp(state["last_sync"], timezone.utc).strftime("%d %b %Y %H:%M UTC") if state else "never"
        self.connection_header.setText(c.status+"\nLast sync: "+stamp)
        self.sync_button.setEnabled(c.ready() and c.manual is None)
        self.connector_region.setEnabled(not self.accounts.connected)
        note=c.status+("\n"+c.note if c.note else "")
        if c.snapshot:
            note+="\nGame: "+c.snapshot["game_version"]+" • live compatibility not yet certified"
            incomplete=[k for k,v in c.snapshot["sections"].items() if v["status"]!="ok"]
            if incomplete:note+="\nPartial or unavailable: "+", ".join(sorted(incomplete))
        self.connector_status.setText(note)
        self.refresh_connector_priority()
        if self.updates:self.updates.render()

    def poll_connector(self):
        if self.connector.poll():
            self.render_account()
            self.render_connector()

    def change_connector_region(self):
        region=self.connector_region.currentData()
        if not region or region==self.connector.region:return
        try:self.connector.configure_region(region)
        except (ValueError,OSError):self.statusBar().showMessage("Region change failed.")
        self.connector_region.blockSignals(True)
        self.connector_region.setCurrentIndex(self.connector_region.findData(self.connector.region))
        self.connector_region.blockSignals(False)
        self.render_connector()

    def request_manual_sync(self):
        try:self.connector.manual_sync()
        except (ValueError,OSError):self.statusBar().showMessage("Manual sync could not be requested.")
        self.render_connector()

    def render_account(self):
        """Reload the shared header and saved route stub after every profile change."""
        if self.accounts is None:
            return
        try:
            state = self.accounts.view()
            summaries = self.accounts.summaries()
        except (ValueError, OSError, sqlite3.Error):
            self.statusBar().showMessage("Account storage unavailable; saved data retained.")
            self.account_header.setText("Account data unavailable")
            self.connection_header.setText("Storage error")
            self.account_selector.hide()
            self.clear_account_view()
            self.set_garage(None)
            return
        self.account_selector.blockSignals(True)
        options = []
        for row in summaries:
            title = f"{row['username'] or 'Unknown username'} · {row['region'].upper()}"
            if any(other['account_key'] != row['account_key'] and other['region'] == row['region']
                   and other['username'] == row['username'] for other in summaries):
                title += f" ({row['account_key'][-6:]})"
            options.append((title, row["account_key"]))
        self.account_selector.set_options(options)
        self.account_selector.set_current_data(state["account_key"] if state else None)
        self.account_selector.setVisible(bool(options) and not self.accounts.connected)
        self.account_selector.setEnabled(not self.accounts.connected)
        self.account_selector.blockSignals(False)
        if state is None:
            if self.rendered_account_key is not None:
                self.rendered_account_key=None
                self.invalidate_calculation()
                self.invalidate_setup()
                self.invalidate_advice()
            self.statusBar().showMessage(self.settings.warning or "No saved account • live sync not available")
            self.account_header.setText("Account: unavailable\nRegion: —")
            self.connection_header.setText("Offline\nLast sync: never")
            self.clear_account_view()
            self.set_garage(None)
            return
        if self.rendered_account_key != state["account_key"]:
            self.rendered_account_key=state["account_key"]
            self.invalidate_calculation()
            self.invalidate_setup()
            self.setup_tank.set_current_data(None)
            self.invalidate_advice()
        self.account_header.setText(f"{state['username'] or 'Unknown username'}\nRegion: {state['region'].upper()}")
        stamp = datetime.fromtimestamp(state["last_sync"], timezone.utc).strftime("%d %b %Y %H:%M UTC")
        self.connection_header.setText(("Connected" if state["live"] else "Offline • cached data") + "\nLast sync: " + stamp)
        self.statusBar().showMessage(self.settings.warning or ("Connected account" if state["live"] else "Cached account selected • live sync not available"))
        self.clear_account_view()
        self.set_garage(state["sections"].get("garage"))
        membership=state["sections"].get("ownership")
        garage=state["sections"].get("garage")
        if membership and garage and isinstance(garage["data"],dict) and isinstance(garage["data"].get("rows"),list) and membership["synced_at"]>=garage["synced_at"]:
            ids=set(membership["data"]["inventory_ids"])
            self.garage_ids={r["tank_id"] for r in garage["data"]["rows"] if r["inventory_id"] in ids}
            self.refresh_setup_tanks()
        progression = state["progression"]
        if progression:
            name = progression["target"].get("name")
            title = name if isinstance(name, str) and name.strip() else "Saved target"
            self.target_tank.setText("Target tank: " + title)
            self.render_route(state)
        self.refresh_progress_crew(state)
        if progression:self.render_advice(self.accounts.view())
        self.refresh_setup_evidence(state)
        state=self.accounts.view()
        self.request_route(state)
        self.request_advice(state)
        self.refresh_connector_priority()

    def route_identity(self,state):
        if not state or not state.get("progression") or not self.route_service:return None
        t=state["progression"]["target"]
        if t.get("status")=="completed":return None
        e=AccountEvidence(state,self.reference_cache.reference.active["game_version"])
        domains=("research","ownership","combat_xp","configuration","priority_configuration","depot","priority_prices","crew","priority_crew","barracks","other_resources")
        quality=e.quality.get("sections") or {}
        return (self.route_epoch,self.reference_cache.identity(),state["account_key"],{k:v for k,v in t.items() if k not in ("status","route_meta")},dict(self.settings.values),e.live,e.resources(),
                tuple((e.section(k),(quality.get(k) or {}).get("status")) for k in domains))

    def request_route(self,state):
        try:token=self.route_identity(state)
        except (ValueError,OSError,sqlite3.Error):return
        if token is None or token==self.route_token or self.route_future is not None:return
        self.route_token=token;self.route_failed_token=None
        self.route_job=(token,state)
        self.route_future=self.score_executor.submit(self.route_service.calculate,state,dict(self.settings.values))
        self.route_timer.start()
        self.show_rechecking_advice()
        self.render_route(state)

    def finish_route(self):
        if self.route_future is None or not self.route_future.done():return
        future=self.route_future;token,old=self.route_job
        self.route_future=None;self.route_timer.stop()
        try:
            result=future.result();state=self.accounts.view()
            if self.route_identity(state)!=token or state["progression"]["target"]!=old["progression"]["target"] or state["progression"]["route"]!=old["progression"]["route"]:
                self.route_token=None;self.request_route(state);return
            e=RouteEvidence(state,self.reference_cache.reference.active["game_version"])
            if result["status"]=="completed" and not e.live:
                # Cached data can preview a route but cannot establish a newly
                # completed target; actual completion requires fresh evidence.
                result={"status":"awaiting_sync","steps":old["progression"]["route"],
                        "notes":["Reconnect to verify target preparation and completion."],
                        "checklist":[],"quality":"cached completion not verified",
                        "remaining_xp":None,"remaining_credits":None}
            old_step=(old["progression"]["route"] or [{}])[0]
            new_state={**state,"progression":{"target":state["progression"]["target"],"route":result["steps"]}}
            source=state["progression"]["target"]["tank_id"] if result["status"]=="completed" else current_tank(new_state,e)
            if source is not None:result["current_tank_id"]=source
            if result["status"]=="completed":
                path=write_checklist(self.settings.root,state["account_key"],state["progression"]["target"],result["checklist"])
                result["checklist_path"]=str(path)
            prior=old["progression"]
            self.accounts.save_route(state["account_key"],prior["target"],prior["route"],result)
            new_step=(result["steps"] or [{}])[0]
            if (old_step.get("kind"),old_step.get("tank_id"),old_step.get("item_id"),old_step.get("description"))!=(new_step.get("kind"),new_step.get("tank_id"),new_step.get("item_id"),new_step.get("description")):
                self.logger.info("PROGRESS_OBJECTIVE_CHANGED tank=%s kind=%s item=%s",new_step.get("tank_id"),new_step.get("kind"),new_step.get("item_id"))
            self.logger.info("ROUTE_RECALCULATED status=%s steps=%s",result["status"],len(result["steps"]))
            self.render_account();self.refresh_connector_priority()
        except (ValueError,OSError,sqlite3.Error,KeyError,TypeError,RuntimeError):
            self.logger.exception("ROUTE_CALCULATION_FAILED")
            if self.route_identity(self.accounts.view())!=token:
                self.route_token=None;self.request_route(self.accounts.view());return
            self.route_failed_token=token
            self.render_route(self.accounts.view())
        except Exception:
            self.logger.exception("ROUTE_UNEXPECTED_FAILURE")
            if self.route_identity(self.accounts.view())!=token:
                self.route_token=None;self.request_route(self.accounts.view());return
            self.route_failed_token=token
            self.render_route(self.accounts.view())

    def invalidate_advice(self):
        self.advice_token=None;self.advice_result=None;self.advice_watch=[];self.advice_tank=None
        self.perk_advice=[];self.progress_crew_token=None;self.progress_crew_plan=None

    def advice_identity(self,state):
        if not state or not state.get("progression") or not self.advice_service:return None
        p=state["progression"];t=p["target"]
        if t.get("status")=="completed":return None
        token=self.route_identity(state)
        if token is None or self.route_future is not None or token!=self.route_token or token==self.route_failed_token:return None
        return (token,p["target"],p["route"],self.perk_advice)

    def request_advice(self,state):
        if not state or not state.get("progression") or not self.advice_service:return
        p=state["progression"]
        if p["target"].get("status")=="completed":
            self.advice_watch=[];self.advice_tank=None
            if p["recommendations"]:self.accounts.save_recommendations(state["account_key"],p["target"],p["route"],[])
            self.recommendations.setText("Progression complete. Remaining improvements are in the TXT checklist.")
            return
        token=self.advice_identity(state)
        if token is None or token==self.advice_token or self.advice_future is not None:return
        self.advice_token=token;self.advice_job=(token,state)
        self.advice_future=self.score_executor.submit(self.advice_service.calculate,state,dict(self.settings.values),list(self.perk_advice))
        self.advice_timer.start()

    def finish_advice(self):
        if self.advice_future is None or not self.advice_future.done():return
        future=self.advice_future;token,old=self.advice_job
        self.advice_future=None;self.advice_timer.stop()
        try:
            result=future.result();state=self.accounts.view()
            if self.advice_identity(state)!=token:
                self.advice_token=None;self.request_advice(state);return
            p=state["progression"]
            self.advice_result=result;self.advice_watch=result["item_ids"];self.advice_tank=result["tank_id"]
            if result["status"] in ("live","partial"):
                self.accounts.save_recommendations(state["account_key"],p["target"],p["route"],result["recommendations"])
            self.render_advice(self.accounts.view());self.refresh_connector_priority()
        except Exception:
            self.logger.exception("PROGRESS_ADVICE_FAILED")
            if self.advice_identity(self.accounts.view())!=token:
                self.advice_token=None;self.request_advice(self.accounts.view());return
            self.recommendations.setText("Setup changes unavailable; waiting for verified observations.")

    def show_rechecking_advice(self):
        # Crew selection is independent of the immediate resource objective.
        # Display freshly verified named perk changes even during path refresh;
        # do not display stale spending proposals.
        self.recommendations.setText("\n".join([a["text"] for a in self.perk_advice]+["Rechecking setup changes against the current route…"]))

    def render_advice(self,state):
        p=state.get("progression") or {};t=p.get("target") or {}
        if t.get("status")=="completed":
            self.recommendations.setText("Progression complete. Remaining improvements are in the TXT checklist.");return
        if not self.advice_service:
            self.recommendations.setText("Waiting for reference data.");return
        e=AccountEvidence(state,self.reference_cache.reference.active["game_version"])
        if not e.live:
            # Persisted advice is deliberately marked cached and cannot become
            # an instruction to spend or select a perk without fresh evidence.
            prior=[a.get("text","") for a in p.get("recommendations",[]) if a.get("text")]
            self.recommendations.setText("Cached advice — reconnect to verify."+("\n"+"\n".join(prior) if prior else ""));return
        identity=self.advice_identity(state)
        if self.route_failed_token is not None and self.route_failed_token==self.route_identity(state):
            self.recommendations.setText("Route could not be verified; waiting for new evidence before spending.");return
        if identity is None or identity!=self.advice_token or self.advice_future is not None or not self.advice_result:
            self.show_rechecking_advice();return
        result=self.advice_result;lines=[a["text"] for a in result["recommendations"]]
        if result["status"]!="live":lines.append("Configuration or current route evidence unavailable; waiting for sync.")
        self.recommendations.setText("\n".join(lines) or "No changes required.")

    def render_route(self,state):
        p=state["progression"];t=p["target"];rows=p["route"];meta=t.get("route_meta") or {}
        def number(v):return f"{v:,}" if type(v) is int else "unknown"
        if t.get("status")=="completed":
            self.progress_tank.setText("Current progression tank: "+t.get("name","Target"))
            self.objective.setText("Target prepared; remaining improvements saved to TXT.")
            self.route_steps.setText("Target completed. "+meta.get("checklist_path",""))
            self.next_objectives.setText("Select a new target when ready.")
        elif rows:
            r=rows[0]
            tid=None;live=False
            if self.reference_cache and hasattr(self.reference_cache,"reference"):
                e=RouteEvidence(state,self.reference_cache.reference.active["game_version"])
                tid=current_tank(state,e);live=e.live
                r=latest_objective(r,e,self.settings.values)
            tank=next((v for v in self.reference_vehicles if v["id"]==tid),None)
            name=tank["name"] if tank else r.get("tank_name","Unknown") if tid==r.get("tank_id") else None
            self.progress_tank.setText("Current progression tank: "+(name or "not yet verified"))
            self.objective.setText(objective_text(r,cached=not live))
            self.next_objectives.setText("\n".join(brief_step(x) for x in rows[1:3]) or "No further confirmed steps.")
            grouped=[];last=None
            for index,r in enumerate(rows):
                group=(r.get("tank_name","Unknown"),r.get("subrole"))
                if group!=last:grouped.append("\n"+group[0]+(" • "+group[1] if group[1] else ""));last=group
                grouped.append(("▶ Current: " if index==0 else "  • ")+brief_step(r))
            grouped+=meta.get("notes",[])
            if meta.get("limited"):grouped.append("Bounded search: additional alternatives may exist.")
            self.route_steps.setText("\n".join(grouped))
        else:
            self.objective.setText("Preparing research path…" if self.route_service else "Waiting for reference data to calculate the research path.")
            self.route_steps.setText(self.objective.text())
        if t.get("status")!="completed":
            if self.route_future is not None:
                message=("Recalculating route…" if rows else
                         "Calculating research path… The first calculation may take a few minutes.")
                self.objective.setText(self.objective.text()+"\n"+message if rows else message)
                self.route_steps.setText(message+"\n"+self.route_steps.text() if rows else message)
            elif self.route_failed_token is not None and self.route_failed_token==self.route_identity(state):
                message="Research path calculation failed; waiting for changed settings or account data. See the application log."
                self.objective.setText(self.objective.text()+"\n"+message if rows else message)
                self.route_steps.setText(message+"\n"+self.route_steps.text() if rows else message)
        self.route_totals.setText("Estimated XP: "+number(meta.get("remaining_xp"))+"   |   Estimated credits: "+number(meta.get("remaining_credits"))+" • "+meta.get("quality","awaiting evidence"))

    def set_reference(self, cache, note):
        self.reference_cache = cache
        self.scorer = Suitability(cache, ConfiguredProvider(cache)) if cache is not None and hasattr(cache,"identity") else None
        self.setup_service = SetupService(cache,self.scorer) if self.scorer else None
        self.route_service=ProgressionService(cache,self.scorer,self.setup_service) if self.scorer else None
        self.route_token=None;self.route_epoch+=1
        self.advice_service=ProgressAdvice(self.route_service) if self.route_service else None
        self.invalidate_advice()
        self.invalidate_setup()
        self.invalidate_calculation()
        if cache is None:
            self.reference_status.setText(note)
            self.reference_vehicles = []
            self.refresh_calc_roles()
            self.calc_tank.set_options([])
            self.calc_tank.setEnabled(False)
            self.nation.setEnabled(False)
            self.refresh_setup_tanks()
            return
        self.reference_vehicles = cache.vehicles()
        self.refresh_calc_roles()
        candidates = [v for v in self.reference_vehicles if v["researchable"]]
        m = cache.reference.active
        if self.connector is not None:self.connector.expected_patch=m["game_version"]
        self.reference_status.setText(f"{m['game_version']} r{m['revision']} • {note}\n"
                                      f"{len(self.reference_vehicles):,} catalogue vehicles; {len(candidates):,} researchable candidates. "
                                      "Reference observations are not live account quotes.")
        nations = sorted({v["nation"] for v in candidates if v["nation"]})
        self.nation.set_options([("All nations","all")] + [(n,n) for n in nations])
        self.nation.set_current_data("all")
        self.nation.setEnabled(bool(candidates))
        self.calc_tank.placeholder = "Choose researchable tank"
        self.calc_tank.set_options(self.tank_options(candidates))
        self.calc_tank.set_current_data(None)
        self.calc_tank.setEnabled(bool(candidates))
        self.refresh_setup_tanks()
        self.update_calculator_controls()
        if self.accounts:
            self.render_account()

    @staticmethod
    def tank_options(vehicles):
        counts = {}
        for v in vehicles:
            name = str(v["name"])
            counts[name] = counts.get(name,0) + 1
        return [(str(v["name"]) + (f" · {v['nation'] or 'Unknown'} · Tier {v['tier'] or '?'} · {v['id']}" if counts[str(v["name"])] > 1 else ""),v["id"]) for v in vehicles]

    def set_garage(self, section):
        data = section.get("data") if isinstance(section,dict) else None
        rows = data.get("rows") if isinstance(data,dict) else None
        self.garage_ids = ({r["tank_id"] for r in rows} if isinstance(rows,list) and
                           all(isinstance(r,dict) and type(r.get("tank_id")) is int and r["tank_id"] > 0 for r in rows) else None)
        self.refresh_setup_tanks()

    def refresh_setup_tanks(self):
        ready = self.reference_cache is not None
        self.garage_filter.setEnabled(ready and self.garage_ids is not None)
        if self.garage_filter.isChecked() and self.garage_ids is None:
            self.garage_filter.blockSignals(True)
            self.garage_filter.setChecked(False)
            self.garage_filter.blockSignals(False)
        vehicles = self.reference_vehicles if not self.garage_filter.isChecked() else [v for v in self.reference_vehicles if v["id"] in self.garage_ids]
        self.setup_tank.placeholder = "Choose tank" if ready else "Tank database unavailable"
        self.setup_tank.set_options(self.tank_options(vehicles))
        if self.setup_tank.current_data() is None:
            self.setup_tank.set_current_data(None)
        self.setup_tank.setEnabled(ready and bool(vehicles))
        self.update_setup_controls()

    def clear_account_view(self):
        self.progress_tank.setText("Current tank: unavailable")
        self.target_tank.setText("Target tank: none selected")
        self.objective.setText("No active route. Select a target in Calculator once tank data is available.")
        self.next_objectives.setText("No objectives available.")
        self.recommendations.setText("Account and configuration data unavailable.")
        self.route_totals.setText("Estimated XP: —   |   Estimated credits: —")
        self.route_steps.setText("No active progression route.")
        if hasattr(self,"route_crew"):self.route_crew.setText("")
        self.progress_crew_watch=[];self.crew_roster_watch=False

    def navigate(self, page):
        self.stack.setCurrentWidget(self.pages[page])
        self.buttons[page].setChecked(True)
        if page == "Settings":
            self.refresh_log()

    def progress(self):
        page, layout = scroll_page()
        box, body = panel("Active progression")
        self.progress_tank = label("Current tank: unavailable")
        self.target_tank = label("Target tank: none selected")
        body.addWidget(self.progress_tank)
        body.addWidget(self.target_tank)
        layout.addWidget(box)
        box, body = panel("Current objective")
        self.objective = label("No active route. Select a target in Calculator once tank data is available.", "muted")
        body.addWidget(self.objective)
        layout.addWidget(box)
        box, body = panel("Next two objectives")
        self.next_objectives = label("No objectives available.", "muted")
        body.addWidget(self.next_objectives)
        layout.addWidget(box)
        box, body = panel("Changes needing attention")
        self.recommendations = label("Account and configuration data unavailable.", "muted")
        body.addWidget(self.recommendations)
        layout.addWidget(box)
        layout.addStretch()
        return page

    def research_path(self):
        page, layout = scroll_page()
        box, body = panel("Remaining research and acquisition")
        self.route_totals = label("Estimated XP: —   |   Estimated credits: —", "accent")
        body.addWidget(self.route_totals)
        self.route_steps = label("No active progression route.", "muted")
        body.addWidget(self.route_steps)
        self.route_crew=label("", "muted");body.addWidget(self.route_crew)
        layout.addWidget(box)
        layout.addStretch()
        return page

    def calculator(self):
        page, layout = scroll_page()
        box, body = panel("Choose a progression target")
        self.by_role = QRadioButton("Rank tanks by official class and role")
        self.by_tank = QRadioButton("Choose a specific researchable tank")
        group = QButtonGroup(box)
        group.addButton(self.by_role);group.addButton(self.by_tank)
        self.by_role.setChecked(True)
        body.addWidget(self.by_role);body.addWidget(self.by_tank)
        self.calc_modes = QStackedWidget()
        role_page = QWidget();form = QFormLayout(role_page)
        self.calc_class = choice(CLASSES.values())
        self.calc_role = QComboBox()
        form.addRow("Class",self.calc_class);form.addRow("Official role",self.calc_role)
        self.nation = SearchDropdown("All nations")
        self.nation.setEnabled(False);form.addRow("Nation", self.nation)
        tiers = QWidget();tier_layout = QHBoxLayout(tiers)
        tier_layout.setContentsMargins(0,0,0,0);self.tiers = {}
        for i,name in enumerate(("I","II","III","IV","V","VI","VII","VIII","IX","X","XI"),1):
            check=QCheckBox(name);check.setChecked(i>=6);self.tiers[i]=check;tier_layout.addWidget(check)
        form.addRow("Tiers",tiers);self.calc_modes.addWidget(role_page)
        tank_page=QWidget();tank_form=QFormLayout(tank_page)
        self.calc_tank=SearchDropdown("Tank database unavailable");self.calc_tank.setEnabled(False)
        tank_form.addRow("Tank",self.calc_tank);self.calc_modes.addWidget(tank_page)
        self.by_role.toggled.connect(lambda checked:self.calc_modes.setCurrentIndex(0 if checked else 1))
        body.addWidget(self.calc_modes)
        actions=QHBoxLayout()
        self.calculate=unavailable_button("Calculate");self.cancel_calculation=unavailable_button("Cancel")
        actions.addWidget(self.calculate);actions.addWidget(self.cancel_calculation);body.addLayout(actions)
        self.calc_note=label("Tomato.gg • EU • Recent 30 days • 52–56% players • 24-hour cache", "muted")
        body.addWidget(self.calc_note);layout.addWidget(box)
        box,body=panel("Results")
        self.calc_results=label("No calculation yet.","muted");body.addWidget(self.calc_results)
        self.rank_progress=QProgressBar();self.rank_progress.hide();body.addWidget(self.rank_progress)
        self.result_table=QTableWidget(0,8)
        self.result_table.setHorizontalHeaderLabels(("Rank","Tank","Tier / nation","Official role","Differential","Cohort players / battles","EU 30d battles (all)","Cache"))
        self.result_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.result_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.result_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.result_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.result_table.horizontalHeader().setStretchLastSection(True)
        self.result_table.verticalHeader().hide()
        self.result_table.setMinimumHeight(240)
        self.result_table.itemSelectionChanged.connect(self.update_calculator_controls)
        body.addWidget(self.result_table)
        self.confirm_target=unavailable_button("Confirm selected target");body.addWidget(self.confirm_target)
        self.calculate.clicked.connect(self.start_calculation)
        self.cancel_calculation.clicked.connect(self.cancel_rank)
        self.confirm_target.clicked.connect(self.confirm_calculation_target)
        self.calc_class.currentTextChanged.connect(self.refresh_calc_roles)
        for signal in (self.by_role.toggled,self.calc_class.currentTextChanged,self.calc_role.currentIndexChanged,self.nation.selectionChanged):
            signal.connect(lambda *_:self.invalidate_calculation())
        for check in self.tiers.values():check.toggled.connect(lambda _:self.invalidate_calculation())
        self.calc_tank.selectionChanged.connect(self.direct_tank_selected)
        self.refresh_calc_roles()
        layout.addWidget(box);layout.addStretch()
        return page

    def refresh_calc_roles(self,*_):
        old=self.calc_role.currentData()
        self.calc_role.blockSignals(True);self.calc_role.clear()
        for name,tag in role_options(self.reference_vehicles,self.calc_class.currentText()):
            self.calc_role.addItem(name,tag)
        self.calc_role.setCurrentIndex(max(0,self.calc_role.findData(old)))
        self.calc_role.blockSignals(False)

    def rank_generation(self):
        if self.reference_cache is None or not hasattr(self.reference_cache,"identity"):
            raise ValueError("Verified reference database unavailable")
        return self.reference_cache.identity()

    def selected_rank_row(self):
        indexes=self.result_table.selectionModel().selectedRows()
        return self.result_rows[indexes[0].row()] if indexes and indexes[0].row()<len(self.result_rows) else None

    def invalidate_calculation(self):
        self.score_epoch+=1
        if self.rank_search:self.rank_search.cancelled=True
        self.result_rows=[];self.preview_account=None;self.preview_generation=None
        self.result_table.setRowCount(0)
        self.calc_results.setText("No calculation yet.")
        self.rank_progress.hide();self.update_calculator_controls()

    def update_calculator_controls(self):
        if not hasattr(self,"calculate"):return
        try:ready=bool(self.rank_generation())
        except (ValueError,OSError,sqlite3.Error):ready=False
        busy=self.rank_search is not None
        valid=any(c.isChecked() for c in self.tiers.values()) if self.by_role.isChecked() else self.calc_tank.current_data() is not None
        self.calculate.setEnabled(ready and not busy and valid)
        self.cancel_calculation.setEnabled(busy and not self.rank_search.cancelled)
        self.confirm_target.setEnabled(bool(self.preview_account and self.selected_rank_row() is not None and self.preview_account==self.rendered_account_key and not busy and ready))

    def direct_tank_selected(self,_):
        self.invalidate_calculation()
        if self.by_tank.isChecked() and self.calculate.isEnabled():self.start_calculation()

    def fetch_rank(self,vehicle,kind):
        # WebEngine is main-thread-only; its nested event loop keeps Qt responsive.
        if self.rank_search.cancelled:raise EvidenceUnavailable("Cancelled")
        try:
            if self.rank_browser is None:self.rank_browser=PublicBrowser()
            return self.rank_browser.read(vehicle["id"],slug(vehicle),kind,cancelled=lambda:self.rank_search.cancelled)
        except (ImportError,RuntimeError) as e:raise EvidenceUnavailable("Browser transport unavailable") from e

    def start_calculation(self):
        if not self.calculate.isEnabled():return
        self.invalidate_calculation()
        try:generation=self.rank_generation()
        except (ValueError,OSError,sqlite3.Error):return
        self.pending_context=(self.score_epoch,self.rendered_account_key,generation)
        if self.by_tank.isChecked():
            v=next((v for v in self.reference_vehicles if v["researchable"] and v["id"]==self.calc_tank.current_data()),None)
            if v:self.show_rank_results([vehicle_row(v)|{"status":"manual"}],"Manual selection — no statistics requested.",self.pending_context)
            return
        tiers={t for t,c in self.tiers.items() if c.isChecked()}
        vehicles=candidates(self.reference_vehicles,self.calc_class.currentText(),self.calc_role.currentData(),self.nation.current_data(),tiers)
        if not vehicles:
            self.calc_results.setText("No eligible tanks match these filters.");return
        try:
            if self.rank_cache is None:self.rank_cache=StatisticsCache(self.settings.root)
            self.rank_search=RankingSearch(vehicles,self.rank_cache,self.fetch_rank)
        except (ValueError,OSError,sqlite3.Error):
            self.calc_results.setText("Local statistics cache unavailable.");return
        self.rank_progress.setRange(0,len(vehicles));self.rank_progress.setValue(0);self.rank_progress.show()
        self.calc_results.setText(f"Retrieving statistics for {len(vehicles)} matching tanks. Cached entries are reused.")
        self.update_calculator_controls();self.score_timer.start()

    def cancel_rank(self):
        if self.rank_search:
            self.rank_search.cancelled=True;self.calc_results.setText("Cancelling search…");self.update_calculator_controls()

    def finish_calculation(self):
        search=self.rank_search
        if search is None or self.rank_in_step:return
        token,account,generation=self.pending_context
        self.rank_in_step=True
        try:
            if not search.done:search.step()
            if token==self.score_epoch:
                self.rank_progress.setValue(search.index)
                if not search.cancelled:self.calc_results.setText(f"Checked {search.index}/{len(search.vehicles)} tanks • {search.missing} missing • {search.stale} stale")
        except Exception:
            self.logger.warning("EMPIRICAL_RANKING_FAILED",exc_info=True)
            search.cancelled=True;search.failure=True
        finally:self.rank_in_step=False
        if not search.done:
            self.score_timer.start();return
        self.rank_search=None
        if self.rank_browser is not None:
            self.rank_browser.close();self.rank_browser=None
        self.rank_progress.hide()
        try:
            if token==self.score_epoch and generation==self.rank_generation():
                if search.cancelled:self.calc_results.setText("Calculation unavailable; check the application log. Retrieved data remains cached." if getattr(search,"failure",False) else "Search cancelled. Retrieved data remains cached; calculate again to resume.")
                else:
                    total=len(search.vehicles);fresh=total-search.stale-search.missing
                    message=f"{fresh}/{total} current • {search.stale} stale • {search.missing} missing"
                    if search.stale or search.missing:message+=" — incomplete ranking; not a fully current top 10."
                    if search.source_error:message+=" Source unavailable; remaining cached data retained."
                    self.show_rank_results(search.top(),message,self.pending_context)
        except (ValueError,OSError,sqlite3.Error):self.invalidate_calculation()
        finally:self.update_calculator_controls()
        if self.rank_close_pending:QTimer.singleShot(0,self.close)

    def show_rank_results(self,rows,message,context):
        self.result_rows=rows;self.preview_account=context[1];self.preview_generation=context[2]
        self.calc_results.setText(message if rows else message+" No measured results available.")
        table=self.result_table;table.setRowCount(len(rows));table.clearSelection()
        def number(n):return f"{n:,}" if n is not None else "—"
        for i,r in enumerate(rows):
            status=r["status"];manual=status=="manual"
            role=r["role"] or ("Class only" if r["role_status"]=="class-only" else "Unavailable")
            age=max(0,int((time.time()-r["retrieved_at"])/3600)) if r.get("retrieved_at") is not None else None
            values=("—" if manual else str(i+1),r["name"],f"{r['tier']} / {r['nation']}",role,
                "—" if manual else f"{r['differential_pp']:+.2f} pp",
                number(r.get("cohort_players"))+" / "+number(r.get("cohort_battles")),
                number(r.get("overall_battles")), "Not requested" if manual else f"{status.capitalize()} • {age}h" if age is not None else status)
            for j,value in enumerate(values):
                item=QTableWidgetItem(value);table.setItem(i,j,item)
        if len(rows)==1:table.selectRow(0)
        self.update_calculator_controls()

    def confirm_calculation_target(self):
        if not self.confirm_target.isEnabled() or self.accounts is None:return
        row=self.selected_rank_row();state=self.accounts.view();account=self.preview_account
        if row is None or not state or state["account_key"]!=account:return
        try:
            if self.preview_generation!=self.rank_generation():self.invalidate_calculation();return
        except (ValueError,OSError,sqlite3.Error):self.invalidate_calculation();return
        epoch=self.score_epoch
        text=f"Set {row['name']} as the active progression target for {state['username'] or 'this account'}? Existing route and advice will be replaced. The research route will be recalculated."
        if row["status"]=="stale" or "incomplete ranking" in self.calc_results.text():text+="\n\nRanking evidence is incomplete or stale."
        if QMessageBox.question(self,"Confirm progression target",text)!=QMessageBox.StandardButton.Yes:return
        try:
            if epoch!=self.score_epoch or self.preview_generation!=self.rank_generation():return
            target={k:row[k] for k in ("name","vehicle_class","role","role_tag","role_status")}
            target.update(tank_id=row["id"],reference_generation=self.preview_generation,status="pending_route")
            if row["status"]!="manual":
                target["ranking"]={k:row[k] for k in ("differential_pp","retrieved_at","status","source_url")}
            self.accounts.save_progression(account,target,[],[])
            self.invalidate_advice();self.route_epoch+=1;self.render_account();self.refresh_connector_priority()
            self.statusBar().showMessage("Target saved; route generation pending.")
        except (ValueError,OSError,sqlite3.Error):self.statusBar().showMessage("Target not saved; account or reference changed.")

    def load_profile_groups(self):
        group=self.profile_group
        group.blockSignals(True)
        group.clear()
        try:
            self.profile_current=self.profile_store.get(key(self.profile_picker.currentText()))
            group.addItems(list(self.profile_current["groups"]))
            self.profile_message.setText("Saved profile weights. Each group must total 100%; save before switching groups.")
        except (ValueError,KeyError,sqlite3.Error):
            self.profile_current=None
            self.profile_message.setText("Saved profile unreadable. Restore this profile to repair.")
        group.blockSignals(False)
        self.load_profile_fields()

    def load_profile_fields(self):
        while self.profile_fields.rowCount():self.profile_fields.removeRow(0)
        self.profile_spins={}
        if self.profile_current is not None:
            fields=self.profile_current["groups"].get(self.profile_group.currentText(),{})
            for name,value in fields.items():
                spin=QSpinBox();spin.setRange(0,100);spin.setSuffix("%");spin.setValue(value)
                spin.valueChanged.connect(lambda _:self.update_profile_total())
                self.profile_fields.addRow(LABELS.get(name,name),spin)
                self.profile_spins[name]=spin
        self.update_profile_total()

    def update_profile_total(self):
        total=sum(s.value() for s in self.profile_spins.values())
        self.profile_total.setText(f"Group total: {total}%")
        self.profile_save.setEnabled(bool(self.profile_spins) and total==100)

    def save_profile_group(self):
        try:
            profile=key(self.profile_picker.currentText())
            groups=self.profile_store.get(profile)["groups"]
            groups[self.profile_group.currentText()]={name:spin.value() for name,spin in self.profile_spins.items()}
            self.profile_store.save(profile,groups)
            self.invalidate_calculation()
            self.route_epoch+=1;self.request_route(self.accounts.view() if self.accounts else None)
            self.recalculate_setup()
            self.profile_current=self.profile_store.get(profile)
            self.profile_message.setText("Profile group saved.")
        except (ValueError,KeyError,sqlite3.Error):self.profile_message.setText("Profile not saved. Check weights and storage.")

    def reset_profile(self):
        try:
            self.profile_store.reset(key(self.profile_picker.currentText()))
            self.invalidate_calculation();self.route_epoch+=1;self.request_route(self.accounts.view() if self.accounts else None);self.recalculate_setup();self.load_profile_groups()
            self.profile_message.setText("Selected sub-role restored to agreed defaults.")
        except (ValueError,KeyError,sqlite3.Error):self.profile_message.setText("Restore failed; stored weights retained.")

    @staticmethod
    def change_subroles(combo, role):
        combo.clear()
        combo.addItems(ROLES[role])

    def tank_setup(self):
        page, layout = scroll_page()
        box, body = panel("Tank setup")
        form = QFormLayout()
        self.setup_tank = SearchDropdown("Tank database unavailable")
        self.setup_tank.setEnabled(False)
        form.addRow("Tank", self.setup_tank)
        self.garage_filter = QCheckBox("Garage only")
        self.garage_filter.setEnabled(False)
        self.garage_filter.toggled.connect(self.refresh_setup_tanks)
        form.addRow(self.garage_filter)
        self.setup_role = choice(("Automatic", *ROLES))
        self.setup_subrole = choice(("Automatic",))
        def change(role):
            self.setup_subrole.clear()
            self.setup_subrole.addItems(("Automatic",) if role == "Automatic" else ROLES[role])
        self.setup_role.currentTextChanged.connect(change)
        form.addRow("Role", self.setup_role)
        form.addRow("Sub-role", self.setup_subrole)
        self.setup_mode = choice(("Best", "Available"))
        form.addRow("Setup mode", self.setup_mode)
        body.addLayout(form)
        self.configure = unavailable_button("Calculate setup")
        self.configure.clicked.connect(self.start_setup)
        self.setup_tank.selectionChanged.connect(lambda *_:self.invalidate_setup())
        self.setup_role.currentTextChanged.connect(lambda *_:self.recalculate_setup())
        self.setup_subrole.currentTextChanged.connect(lambda *_:self.recalculate_setup())
        self.setup_mode.currentTextChanged.connect(lambda *_:self.recalculate_setup())
        body.addWidget(self.configure)
        body.addWidget(label("Best is an independent ideal preview. Available uses saved/live stock, prices and protected resources; no game changes are made.", "muted"))
        layout.addWidget(box)
        box, body = panel("Configuration")
        self.setup_results = label("No setup calculated.", "muted")
        body.addWidget(self.setup_results)
        layout.addWidget(box)
        layout.addStretch()
        return page

    def update_setup_controls(self):
        if hasattr(self,"configure"):
            self.configure.setEnabled(self.setup_service is not None and self.setup_tank.current_data() is not None and self.setup_future is None)

    def invalidate_setup(self):
        if not hasattr(self,"setup_results"):return
        self.setup_epoch+=1
        self.setup_last=None
        self.setup_watch=[];self.setup_crew_watch=[];self.setup_roster_watch=False
        self.setup_results.setText("No setup calculated.")
        self.update_setup_controls()

    def recalculate_setup(self):
        if not hasattr(self,"setup_results"):return
        had_result=self.setup_last is not None
        self.invalidate_setup()
        if had_result:QTimer.singleShot(0,self.start_setup)

    @staticmethod
    def crew_lines(plan,show_books=False):
        if not plan or not plan.get("members"):return ["Crew: documented seat layout unavailable"] if plan else []
        lines=["Crew — "+plan["tank_name"]+" / "+plan["subrole"]+(" (live)" if plan.get("status")=="live" else " (cached or ideal preview)")]
        for member in plan["members"]:
            name=member["name"] or ("Recruit" if member["origin"]=="recruit" else "Unassigned / unverified")
            lines.append(f"Seat {member['slot']+1}: {member['role']} — {name} ({member['origin']})"+(" | retraining required" if member["retrain"] else ""))
            for q in member.get("training_options",[]):
                lines.append(f"  Training option: {q['credits']:,} credits + {q['gold']:,} gold ({q['quality']}; check qualification/affordability)")
            for group in member["perks"]:
                rows=group["selected"]+group["recommended"]
                lines.append("  "+group["role"]+(" (bonus)" if group["bonus"] else "")+": "+", ".join(p["name"]+" ["+p["status"]+(" "+str(p["level"])+"%" if p["level"] is not None else "")+"]" for p in rows))
                if group["alternatives"]:lines.append("  Alternatives beyond observed slots: "+", ".join(p["name"] for p in group["alternatives"]))
        if show_books:
            for b in plan.get("books",[]):
                lines.append(f"Book candidate: {b['name']} ×{b['stock']} | {b['xp']:,} XP per recipient | {', '.join(b['names'])}")
            if plan.get("books"):lines.append("Book alternatives share stock; confirm eligibility in game before use.")
        return lines

    def refresh_progress_crew(self,state):
        if not state or not self.setup_service or not hasattr(self.setup_service,"crew") or not state.get("progression") or state["progression"]["target"].get("status")=="completed":
            self.progress_crew_watch=[];self.crew_roster_watch=False;self.progress_crew_token=None;self.progress_crew_plan=None;self.perk_advice=[]
            return
        progress=state["progression"];t=progress["target"];tid=t.get("tank_id");sub=t.get("subrole")
        route=progress.get("route") or []
        # 02A factual targets do not store custom subroles. Existing route
        # preparation still provides its temporary legacy setup choice.
        if not sub:sub=next((r.get("subrole") for r in route if r.get("tank_id")==tid and r.get("subrole")),None)
        if not tid or not sub:
            self.progress_crew_watch=[];self.crew_roster_watch=False;self.progress_crew_token=None;self.progress_crew_plan=None;self.perk_advice=[]
            self.route_crew.setText("Waiting for target preparation route.")
            return
        source=next((x.get("crew_source_tank_id",x.get("tank_id")) for x in route if isinstance(x,dict) and type(x.get("crew_source_tank_id",x.get("tank_id"))) is int and x.get("crew_source_tank_id",x.get("tank_id"))!=tid),t.get("crew_source") or tid)
        try:
            e=RouteEvidence(state,self.reference_cache.reference.active["game_version"])
            current=current_tank(state,e)
            if e.owns(source) is not True and current is not None:source=current
            token=(self.route_epoch,state["account_key"],tid,sub,t.get("crew_binding"),source,self.settings.values["crew_movement"],e.live,e.vehicle(source),e.vehicle(tid),e.section("priority_crew"),e.section("crew"),e.section("barracks"),e.section("other_resources"))
            if token!=self.progress_crew_token:
                plan=self.setup_service.crew.plan(source,sub,state,self.settings.values,target=tid,target_subrole=sub,designated=t.get("crew_binding"),progression=True)
                self.progress_crew_token=token;self.progress_crew_plan=plan
                if e.live and (route or (e.vehicle(tid) or {}).get("inventory_id")) and plan.get("binding") and plan["binding"]!=t.get("crew_binding"):
                    self.accounts.save_crew_binding(state["account_key"],t,plan["binding"])
            plan=self.progress_crew_plan
            if not plan:return
            self.progress_crew_watch=plan.get("watch_ids",[]);self.crew_roster_watch=plan.get("watch_roster",False)
            # Named selectable perks only. For transient crew, use the current
            # tank's own role; target-bound members keep their target plan.
            actual=e.vehicle(current) or {}
            mounted={c.get("crew_id") for c in actual.get("crew_slots") or [] if isinstance(c,dict)}
            target_members={a.get("member_id") for a in plan.get("members",[]) if a.get("member_id")}
            source_members={c.get("crew_id") for c in (e.vehicle(source) or {}).get("crew_slots") or [] if isinstance(c,dict)}
            advice=[a for a in plan.get("advice",[]) if a["kind"]=="perk" and a.get("crew_id") in mounted|source_members]
            if current is not None and current!=tid:
                role=next((r.get("subrole") for r in route if r.get("tank_id")==current and r.get("subrole")),None)
                if role and mounted-target_members:
                    local=self.setup_service.crew.plan(current,role,state,self.settings.values)
                    advice.extend(a for a in local.get("advice",[]) if a["kind"]=="perk" and a.get("crew_id") in mounted-target_members)
                    self.progress_crew_watch=list(dict.fromkeys(self.progress_crew_watch+local.get("watch_ids",[])))
            self.perk_advice=advice if e.live else []
            self.route_crew.setText("\n".join(self.crew_lines(plan,True)))
        except (ValueError,KeyError,TypeError,OSError,sqlite3.Error):
            self.progress_crew_watch=[];self.crew_roster_watch=False;self.progress_crew_token=None;self.perk_advice=[]
            self.route_crew.setText("Crew plan unavailable; waiting for verified reference/account data.")

    def setup_evidence(self,state):
        if not self.setup_service:return None
        e=AccountEvidence(state,self.reference_cache.reference.active["game_version"])
        if self.setup_mode.currentText()=="Best":
            # Best equipment ranking is account independent. Refresh only when
            # actual crew evidence changes, not on ordinary wallet updates.
            v=e.vehicle(self.setup_tank.current_data()) or {}
            return (e.live,v.get("crew_slots"),e.section("priority_crew"),e.section("crew"),e.section("barracks"))
        return (e.live,e.resources(),e.vehicle(self.setup_tank.current_data()),e.section("depot"),
                e.section("research"),e.section("priority_prices"),e.section("other_resources"),e.section("priority_crew"),e.section("crew"),e.section("barracks"),(state or {}).get("progression"))

    def refresh_setup_evidence(self,state):
        if self.setup_last is not None and self.setup_mode.currentText() in ("Available","Best"):
            if self.setup_evidence(state)!=self.setup_last and self.setup_future is None and self.configure.isEnabled():
                self.start_setup()

    def start_setup(self):
        if not self.configure.isEnabled():return
        state=self.accounts.view() if self.accounts else None
        self.setup_last=self.setup_evidence(state)
        self.setup_job=(self.setup_epoch,self.setup_tank.current_data())
        self.setup_results.setText("Calculating documented setup and costs…")
        self.setup_future=self.score_executor.submit(self.setup_service.calculate,self.setup_job[1],
            self.setup_subrole.currentText(),self.setup_mode.currentText(),dict(self.settings.values),state)
        self.update_setup_controls()
        self.setup_timer.start()

    def finish_setup(self):
        future=self.setup_future
        if future is None or not future.done():return
        self.setup_future=None
        self.setup_timer.stop()
        self.update_setup_controls()
        if self.setup_job!=(self.setup_epoch,self.setup_tank.current_data()):return
        try:r=future.result()
        except (ValueError,KeyError,TypeError,sqlite3.Error,OSError):
            self.logger.warning("SETUP_CALCULATION_UNAVAILABLE",exc_info=True)
            self.setup_results.setText("Setup unavailable for this tank or role; choose another role or check database.")
            return
        def coins(value):
            if value is None:return "unknown"
            return ", ".join(f"{v:,} { {'crystal':'bonds'}.get(k,k) }" for k,v in value.items()) or "0"
        lines=[f"{r['tank']['name']} — {r['subrole']} ({r['mode']})",
               f"Module preview: {r['score']:.1f}% | evidence coverage {r['coverage']:.0f}%",
               (f"Modeled configuration preview (supported effects only): {r['projected_score']:.1f}%" if r.get("projected_score") is not None else "Configuration projection unavailable"),
               "Historical stock fitting" if r["stock_fit"] else "Upgraded fitting: native component checks and vehicle filters; live fit not observed",
               "Full-loadout credit buffer: "+("unknown" if r["buffer"] is None else f"{r['buffer']:,}")+" ("+r["buffer_quality"]+")"]
        if r["priced"]:
            p=r["priced"]
            lines += ["Basket affordability: "+({True:"within permitted balances",False:"not affordable",None:"not established"}[p["affordable"]])+" ("+p["quality"]+")",
                      "Known purchase total: "+coins(p["total"]),
                      "Protected buffer: "+coins(None if p["limits"]["buffer"] is None else {"credits":p["limits"]["buffer"]}),
                      "Immediate objective reserve: "+coins(None if p["limits"]["objective_reserved"] is None else {"credits":p["limits"]["objective_reserved"]})]
            for row in p["rows"]:
                lines.append(f"{row['category']} — {row['name']} ×{row['count']} | mounted {row['mounted']}, included {row['included']}, depot {row['depot']}, buy {row['purchase']} | {coins(row['cost'])} ({row['price_source']})")
                for removal in row.get("removals",[]):lines.append("  Demount from "+removal["name"]+" | "+("1 kit" if removal["kits"] else coins(removal["fee"])))
                if row.get("upgrade"):lines.append("  Upgrade from depot: "+row["upgrade"]["name"]+" | "+coins(row["upgrade"]["cost"]))
            lines.extend(p["blocked"]+p["unknown"])
        else:
            for item in r["items"]:
                category=item["category"]
                if "slot" in item:category+=f" slot {item['slot']+1}"
                cats=", ".join(item.get("slot_categories",[]))
                lines.append(f"{category} — {item['name']} ×{item['count']}"+(f" | {cats} slot" if cats else ""))
        field=r.get("field_plan") or {}
        if field.get("status") not in (None,"not_applicable"):
            lines.append("Field modifications — reference ideal plan; "+("verified existing unlocks and paid choices" if (r.get("field_budget") or {}).get("status")=="known_state" else "existing unlocks and paid choices unverified"))
            if field.get("tree"):lines.append("Game tree: "+field["tree"])
            if field.get("xp") is not None:lines.append(f"From zero: {field['xp']:,} XP + {field['credits']:,} credits (not included in current Available basket)")
            for step in field.get("steps",[]):
                choice=step.get("choice")
                title=(choice.get("label") or choice["name"]) if choice else (step.get("label") or step["name"])
                if step["type"]=="pair_modification" and choice is None:title+=" (leave neutral)"
                lines.append(f"Step {step['id']} — {title} | {coins(step['cost'])}"+(f" + {coins(choice['cost'])}" if choice else ""))
                if choice or step.get("effects"):
                    lines.append("  "+", ".join(f"{e.get('name')}: {e.get('type')} {e.get('value')}" for e in step["effects"]))
            lines.extend(field.get("unknown",[]))
            budget=r.get("field_budget") or {}
            if budget.get("status")=="from_zero_forecast":
                lines.append(f"Conditional field spend from zero after loadout: {budget['credits']:,} credits; {budget['combat_xp']:,} combat XP; {budget['free_xp']:,} free XP — verify existing unlocks first")
            elif budget.get("status")=="deferred_optional":
                lines.append("Field improvements deferred behind mandatory loadout and crew preparation.")
            elif budget.get("status")=="known_state":
                lines.append(f"Incremental field spend included: {budget['credits']:,} credits; {budget['combat_xp']:,} combat XP; {budget['free_xp']:,} free XP")
        for slot,categories in r.get("slot_suggestions",[]):
            unlock=field.get("slot") or {}
            lines.append(f"Slot {slot+1}: candidate specialisation {', '.join(categories)} — field step {unlock.get('step','?')} ({coins(unlock.get('cost'))} XP unlock evidence, current state unknown)")
        if r.get("unsupported_effects"):lines.append("Effects not included in modeled combined score: "+", ".join(r["unsupported_effects"]))
        if r.get("crew_budget"):
            cb=r["crew_budget"]
            lines.append("Crew training forecast: "+coins(cb["total"])+" ("+cb["status"]+")")
            if cb["status"]=="estimated" and r.get("priced"):
                joint=dict(r["priced"]["total"])
                for cur,amount in cb["total"].items():joint[cur]=joint.get(cur,0)+amount
                lines.append("Loadout + crew forecast: "+coins(joint))
            for t in cb["rows"]:
                lines.append("  "+t["name"]+" — "+coins({k:t["quote"][k] for k in ("credits","gold") if t["quote"][k]})+" ("+t["quote"]["quality"]+")")
        if r.get("reference_crew") and self.setup_service:
            perks=r.get("reference_perk_names",{})
            lines.append("Ideal crew used in the projected score:")
            for seat in r["reference_crew"]:
                lines.append("  Seat "+str(seat["slot"]+1)+": "+", ".join(role+": "+", ".join(perks.get(i,i) for i in ids) for role,ids in seat["perks"].items()))
        if r.get("crew_plan"):
            lines.extend(self.crew_lines(r["crew_plan"],r["mode"]=="Available"))
            self.setup_crew_watch=r["crew_plan"].get("watch_ids",[]);self.setup_roster_watch=r["crew_plan"].get("watch_roster",False)
        lines.extend(r["notes"])
        if not r["complete"]:lines.append("Partial setup: complete compatibility/loadout not established.")
        self.setup_results.setText("\n".join(lines))
        self.logger.info("SETUP_CALCULATED tank=%s mode=%s complete=%s",r["tank"]["id"],r["mode"],r["complete"])
        self.setup_watch=r["watch_ids"]
        self.refresh_connector_priority()
        if self.accounts:self.refresh_setup_evidence(self.accounts.view())

    def settings_page(self):
        page, layout = scroll_page()
        box, body = panel("Progression and resources")
        self.setting_status = label(self.settings.warning, "warning")
        self.setting_status.setVisible(bool(self.settings.warning))
        body.addWidget(self.setting_status)
        form = QFormLayout()
        for key, name in (
            ("spending", "Progression spending"), ("wallet_base", "Wallet base reserve (credits)"),
            ("wallet_multiplier", "Replenishment multiplier"), ("free_xp_enabled", "Allow Free XP"),
            ("free_xp_buffer", "Protected Free XP"), ("gold_enabled", "Allow gold"),
            ("gold_buffer", "Protected gold"), ("crew_movement", "Allow crew movement")):
            default = DEFAULTS[key]
            field = choice(POLICIES) if key == "spending" else QCheckBox() if type(default) is bool else QSpinBox()
            field.setObjectName(key)
            if isinstance(field, QSpinBox):
                field.setRange(0, MAX_NUMBER)
                field.setGroupSeparatorShown(True)
                field.setMinimumWidth(130)
            self.controls[key] = field
            form.addRow(name, field)
        body.addLayout(form)
        restore = QPushButton("Restore wallet defaults")
        restore.clicked.connect(lambda: self.update_settings({"wallet_base": DEFAULTS["wallet_base"],
                                                               "wallet_multiplier": DEFAULTS["wallet_multiplier"]}))
        body.addWidget(restore)
        reset = QPushButton("Restore all preference defaults")
        reset.clicked.connect(lambda: self.update_settings({}, reset=True))
        body.addWidget(reset)
        layout.addWidget(box)
        self.populate_controls()
        for key, field in self.controls.items():
            signal = field.currentTextChanged if isinstance(field, QComboBox) else field.toggled if isinstance(field, QCheckBox) else field.valueChanged
            signal.connect(lambda value, k=key: self.update_settings({k: value}))
        box, body = panel("Connector")
        body.addWidget(label(f"UltraLiteConnector • priority {PRIORITY_SECONDS}s / general {GENERAL_SECONDS}s (garage only)", "muted"))
        self.sync_button = unavailable_button("Manual sync")
        body.addWidget(self.sync_button)
        if self.connector is not None:
            self.connector_status=label(self.connector.status,"muted")
            body.addWidget(self.connector_status)
            self.connector_region=QComboBox()
            for name,value in (("Choose region",None),("EU","eu"),("NA","na"),("ASIA","asia")):
                self.connector_region.addItem(name,value)
            self.connector_region.setCurrentIndex(self.connector_region.findData(self.connector.region))
            self.connector_region.currentIndexChanged.connect(self.change_connector_region)
            form=QFormLayout()
            form.addRow("Game region",self.connector_region)
            body.addLayout(form)
            self.sync_button.clicked.connect(self.request_manual_sync)
        self.mod_path=label("World of Tanks folder not selected","muted");body.addWidget(self.mod_path)
        self.mod_update_status=label("Connector installation not checked","muted");body.addWidget(self.mod_update_status)
        self.mod_choose=unavailable_button("Choose game folder");self.mod_detect=unavailable_button("Detect game folder")
        self.mod_check=unavailable_button("Check connector");self.mod_install=unavailable_button("Install / update / repair")
        self.mod_verify=unavailable_button("Verify installation");self.mod_rollback=unavailable_button("Restore previous connector")
        self.mod_remove=unavailable_button("Remove UltraLiteConnector")
        for buttons in ((self.mod_choose,self.mod_detect),(self.mod_check,self.mod_install),(self.mod_verify,self.mod_rollback),(self.mod_remove,)):
            row=QHBoxLayout()
            for button in buttons:row.addWidget(button)
            body.addLayout(row)
        layout.addWidget(box)
        box, body = panel("Shared database")
        self.reference_status = label("Checking local database…", "muted")
        body.addWidget(self.reference_status)
        self.db_update_status=label("Database updates not checked","muted");body.addWidget(self.db_update_status)
        self.db_check=unavailable_button("Check database");self.db_install=unavailable_button("Download / repair database")
        self.db_rollback=unavailable_button("Restore previous database")
        for button in (self.db_check,self.db_install,self.db_rollback):body.addWidget(button)
        layout.addWidget(box)
        box, body = panel("Application updates")
        body.addWidget(label("Installed: "+VERSION))
        self.app_update_status=label("Application updates not checked","muted");body.addWidget(self.app_update_status)
        self.app_check=unavailable_button("Check application");self.app_install=unavailable_button("Download application update")
        self.app_restart=unavailable_button("Restart and install")
        for button in (self.app_check,self.app_install,self.app_restart):body.addWidget(button)
        layout.addWidget(box)
        box, body = panel("Scoring profiles")
        self.profile_picker=choice([p["name"] for p in DEFAULT_PROFILES.values()])
        self.profile_group=QComboBox()
        profile_form=QFormLayout()
        profile_form.addRow("Sub-role",self.profile_picker)
        profile_form.addRow("Weight group",self.profile_group)
        body.addLayout(profile_form)
        self.profile_fields=QFormLayout();body.addLayout(self.profile_fields)
        self.profile_total=label("");body.addWidget(self.profile_total)
        self.profile_message=label("","muted");body.addWidget(self.profile_message)
        self.profile_save=QPushButton("Save weight group");body.addWidget(self.profile_save)
        reset_profile=QPushButton("Restore selected sub-role defaults");body.addWidget(reset_profile)
        self.profile_picker.currentTextChanged.connect(lambda _:self.load_profile_groups())
        self.profile_group.currentTextChanged.connect(lambda _:self.load_profile_fields())
        self.profile_save.clicked.connect(self.save_profile_group)
        reset_profile.clicked.connect(self.reset_profile)
        self.load_profile_groups()
        layout.addWidget(box)
        box, body = panel("Rules")
        self.rules_view = QPlainTextEdit()
        self.rules_view.setReadOnly(True)
        self.rules_view.setMinimumHeight(230)
        body.addWidget(self.rules_view)
        self.refresh_rules()
        layout.addWidget(box)
        box, body = panel("Diagnostics")
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(100)
        body.addWidget(self.log_view)
        refresh = QPushButton("Refresh log")
        refresh.clicked.connect(self.refresh_log)
        body.addWidget(refresh)
        layout.addWidget(box)
        layout.addStretch()
        return page

    def populate_controls(self):
        for key, field in self.controls.items():
            field.blockSignals(True)
            value = self.settings.values[key]
            if isinstance(field, QComboBox):
                field.setCurrentText(value)
            elif isinstance(field, QCheckBox):
                field.setChecked(value)
            else:
                field.setValue(value)
            field.blockSignals(False)

    def update_settings(self, changes, reset=False):
        try:
            self.settings.save(changes, reset=reset)
            self.setting_status.setText("")
            self.setting_status.hide()
            self.logger.info("SETTINGS_UPDATED %s", "defaults" if reset else ", ".join(changes))
        except (OSError, ValueError, sqlite3.Error) as exc:
            self.setting_status.setText(str(exc))
            self.setting_status.show()
            self.logger.warning("SETTINGS_SAVE_FAILED")
        self.populate_controls()
        self.refresh_rules()
        self.recalculate_setup()
        self.request_route(self.accounts.view() if self.accounts else None)

    def refresh_rules(self):
        self.rules_view.setPlainText("\n\n".join(title + "\n" + text for title, text in rules(self.settings.values)))

    def refresh_log(self):
        try:
            with (self.settings.root / "ultralite.log").open("rb") as file:
                file.seek(0, 2)
                file.seek(max(0, file.tell() - 16_384))
                data = file.read().decode("utf-8", errors="replace")
            self.log_view.setPlainText(data)
        except OSError:
            self.log_view.setPlainText("Log unavailable.")

    def show_restored(self):
        if self.settings.geometry:
            try:
                self.restoreGeometry(QByteArray.fromBase64(self.settings.geometry.encode("ascii")))
            except UnicodeError:
                pass
        self.show()

    def closeEvent(self, event):
        if self.rank_search is not None:
            self.rank_close_pending=True;self.cancel_rank();event.ignore();return
        if self.updates and self.updates.future is not None:
            self.statusBar().showMessage("Wait for the current update operation to finish.")
            event.ignore();return
        if self.updates:self.updates.close()
        try:
            self.settings.save(geometry=bytes(self.saveGeometry().toBase64()).decode("ascii"))
        except (OSError, ValueError, sqlite3.Error):
            self.logger.warning("WINDOW_STATE_NOT_SAVED")
        self.score_timer.stop()
        self.setup_timer.stop()
        self.route_timer.stop()
        self.advice_timer.stop()
        self.score_executor.shutdown(wait=False,cancel_futures=True)
        super().closeEvent(event)

"""Five-tab Ultra Lite shell; service-backed actions stay disabled until implemented."""
from datetime import datetime, timezone
import sqlite3

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFormLayout, QFrame,
    QHBoxLayout, QMainWindow, QPlainTextEdit, QPushButton, QRadioButton, QSpinBox,
    QStackedWidget, QVBoxLayout, QWidget)

from ..core.foundation import (DEFAULTS, MAX_NUMBER, POLICIES, ROLES, VERSION,
                                PRIORITY_SECONDS, GENERAL_SECONDS, rules)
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
        self.controls = {}
        self.reference_cache = None
        self.reference_vehicles = []
        self.garage_ids = None
        self.rendered_account_key = None
        self.setWindowTitle("Quartermaster Ultra Lite — development")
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
        # Section 08 supplies the first outstanding step in the persisted route.
        step=route[0] if isinstance(route,list) and route and isinstance(route[0],dict) else {}
        ids=[x for x in (step.get("tank_id"),target.get("tank_id"),self.setup_tank.current_data()) if type(x) is int and 0<x<=0xffffffff]
        c.set_priority(tank_ids=ids,crew_ids=c.priority["crew_ids"],item_ids=c.priority["item_ids"],watch_roster=c.priority["watch_roster"])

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
            self.statusBar().showMessage(self.settings.warning or "No saved account • live sync not available")
            self.account_header.setText("Account: unavailable\nRegion: —")
            self.connection_header.setText("Offline\nLast sync: never")
            self.clear_account_view()
            self.set_garage(None)
            return
        if self.rendered_account_key != state["account_key"]:
            self.rendered_account_key=state["account_key"]
            self.setup_tank.set_current_data(None)
        self.account_header.setText(f"{state['username'] or 'Unknown username'}\nRegion: {state['region'].upper()}")
        stamp = datetime.fromtimestamp(state["last_sync"], timezone.utc).strftime("%d %b %Y %H:%M UTC")
        self.connection_header.setText(("Connected" if state["live"] else "Offline • cached data") + "\nLast sync: " + stamp)
        self.statusBar().showMessage(self.settings.warning or ("Connected account • engines unavailable" if state["live"] else "Cached account selected • live sync not available"))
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
            self.objective.setText("Saved progression loaded. Objective engine unavailable.")
            self.route_steps.setText("Saved route loaded. Research path engine unavailable.")
            self.recommendations.setText("Saved advice retained; recommendation engine unavailable.")

    def set_reference(self, cache, note):
        self.reference_cache = cache
        if cache is None:
            self.reference_status.setText(note)
            self.reference_vehicles = []
            self.calc_tank.set_options([])
            self.calc_tank.setEnabled(False)
            self.nation.setEnabled(False)
            self.refresh_setup_tanks()
            return
        self.reference_vehicles = cache.vehicles()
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

    def clear_account_view(self):
        self.progress_tank.setText("Current tank: unavailable")
        self.target_tank.setText("Target tank: none selected")
        self.objective.setText("No active route. Select a target in Calculator once tank data is available.")
        self.next_objectives.setText("No objectives available.")
        self.recommendations.setText("Account and configuration data unavailable.")
        self.route_totals.setText("Estimated XP: —   |   Estimated credits: —")
        self.route_steps.setText("No active progression route.")
        self.calc_results.setText("No calculation yet.")
        self.setup_results.setText("No setup calculated.")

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
        box, body = panel("Setup recommendations")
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
        layout.addWidget(box)
        layout.addStretch()
        return page

    def calculator(self):
        page, layout = scroll_page()
        box, body = panel("Choose a progression target")
        self.by_role = QRadioButton("Find a suitable tank by role")
        self.by_tank = QRadioButton("Choose a specific researchable tank")
        group = QButtonGroup(box)
        group.addButton(self.by_role)
        group.addButton(self.by_tank)
        self.by_role.setChecked(True)
        body.addWidget(self.by_role)
        body.addWidget(self.by_tank)
        self.calc_modes = QStackedWidget()
        role_page = QWidget()
        form = QFormLayout(role_page)
        self.calc_role = choice(ROLES)
        self.calc_subrole = choice(ROLES[self.calc_role.currentText()])
        self.calc_role.currentTextChanged.connect(lambda role: self.change_subroles(self.calc_subrole, role))
        form.addRow("Role", self.calc_role)
        form.addRow("Sub-role", self.calc_subrole)
        self.nation = SearchDropdown("All nations")
        self.nation.setEnabled(False)
        form.addRow("Nation", self.nation)
        tiers = QWidget()
        tier_layout = QHBoxLayout(tiers)
        tier_layout.setContentsMargins(0, 0, 0, 0)
        self.tiers = {}
        for i, name in enumerate(("I","II","III","IV","V","VI","VII","VIII","IX","X","XI"), 1):
            checkbox = QCheckBox(name)
            checkbox.setChecked(i >= 6)
            self.tiers[i] = checkbox
            tier_layout.addWidget(checkbox)
        form.addRow("Tiers", tiers)
        self.calc_config = choice(("Fully Configured", "Upgraded"))
        form.addRow("Calculation mode", self.calc_config)
        self.calc_modes.addWidget(role_page)
        tank_page = QWidget()
        tank_form = QFormLayout(tank_page)
        self.calc_tank = SearchDropdown("Tank database unavailable")
        self.calc_tank.setEnabled(False)
        tank_form.addRow("Tank", self.calc_tank)
        self.calc_modes.addWidget(tank_page)
        self.by_role.toggled.connect(lambda checked: self.calc_modes.setCurrentIndex(0 if checked else 1))
        body.addWidget(self.calc_modes)
        self.calculate = unavailable_button("Calculate")
        body.addWidget(self.calculate)
        body.addWidget(label("Calculation requires tank data and the scoring engine.", "muted"))
        layout.addWidget(box)
        box, body = panel("Results")
        self.calc_results = label("No calculation yet.", "muted")
        body.addWidget(self.calc_results)
        self.confirm_target = unavailable_button("Confirm selected target")
        body.addWidget(self.confirm_target)
        layout.addWidget(box)
        layout.addStretch()
        return page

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
        body.addWidget(self.configure)
        body.addWidget(label("Recommendations and affordability require tank and account data.", "muted"))
        layout.addWidget(box)
        box, body = panel("Configuration")
        self.setup_results = label("No setup calculated.", "muted")
        body.addWidget(self.setup_results)
        layout.addWidget(box)
        layout.addStretch()
        return page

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
            body.addWidget(label("Connector installation and updates become available in Section 10.","muted"))
        layout.addWidget(box)
        box, body = panel("Shared database")
        self.reference_status = label("Checking local database…", "muted")
        body.addWidget(self.reference_status)
        layout.addWidget(box)
        box, body = panel("Scoring profiles")
        body.addWidget(label("Custom sub-role weights and individual resets will be available with the scoring engine.", "muted"))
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
        try:
            self.settings.save(geometry=bytes(self.saveGeometry().toBase64()).decode("ascii"))
        except (OSError, ValueError, sqlite3.Error):
            self.logger.warning("WINDOW_STATE_NOT_SAVED")
        super().closeEvent(event)

"""Qt controls for independent official updates; bounded work off the UI thread."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFileDialog,QMessageBox
from ..core.foundation import VERSION
from ..core.reference import description
from ..core.update_transport import Transport
from ..core.database_updates import DatabaseUpdates
from ..core.connector_install import ConnectorInstaller,AcceptanceTransport,detect_game,game_candidate
from ..core import updater

class Updates:
    def __init__(self,w,transport=None,auto=True):
        self.w=w;self.root=w.settings.root.resolve();self.transport=transport or Transport()
        self.db=DatabaseUpdates(self.root,self.transport)
        mod_transport=AcceptanceTransport(self.transport,Path(sys.executable).parent) if getattr(sys,"frozen",False) else self.transport
        self.connector=ConnectorInstaller(self.root,w.connector.token,mod_transport) if w.connector else None
        self.executor=ThreadPoolExecutor(max_workers=1)
        self.future=None;self.job=None;self.app_entry=None;self.db_entry=None;self.mod_entry=None;self.game=None
        self.enabled=False;self.auto=auto
        self.timer=QTimer(w);self.timer.setInterval(100);self.timer.timeout.connect(self.finish)
        self.schedule=QTimer(w);self.schedule.setInterval(updater.INTERVAL*1000);self.schedule.timeout.connect(self.check_all)
        for button,fn in ((w.app_check,self.check_app),(w.app_install,self.install_app),(w.app_restart,self.restart),
                          (w.db_check,self.check_db),(w.db_install,self.install_db),(w.db_rollback,self.rollback_db),
                          (w.mod_choose,self.choose_game),(w.mod_detect,self.detect),(w.mod_check,self.check_mod),
                          (w.mod_install,self.install_mod),(w.mod_verify,self.verify_mod),(w.mod_rollback,self.rollback_mod),(w.mod_remove,self.remove_mod)):
            button.clicked.connect(fn)
        try:
            if self.connector:
                m=self.connector.state();self.game=Path(m["game"]) if m["game"] else None
            result=updater.load(updater.update_dir(self.root)/"result.json")
            w.app_update_status.setText(result.get("message","Update status unavailable"))
        except (ValueError,OSError):pass
        self.render()
    def start(self):
        self.enabled=True;self.render()
        if self.auto:
            self.schedule.start()
            QTimer.singleShot(2000,self.check_all)
    def render(self):
        w=self.w;ready=self.enabled and self.future is None
        try:staged=updater.pending(self.root) is not None
        except (OSError,ValueError):staged=False
        w.app_check.setEnabled(ready and not staged)
        w.app_install.setEnabled(ready and bool(self.app_entry) and not staged and updater.can_install(self.root))
        w.app_restart.setEnabled(ready and staged and updater.can_install(self.root))
        w.db_check.setEnabled(ready);w.db_install.setEnabled(ready and bool(self.db_entry))
        try:prev=bool(self.db.reference.state()["previous"])
        except (ValueError,OSError):prev=False
        w.db_rollback.setEnabled(ready and prev)
        w.mod_path.setText(str(self.game) if self.game else "World of Tanks folder not selected")
        disconnected=not w.accounts or not w.accounts.connected
        m={}
        try:m=self.connector.state() if self.connector else {}
        except (OSError,ValueError):pass
        for b in (w.mod_choose,w.mod_detect):b.setEnabled(ready and bool(self.connector) and disconnected)
        w.mod_check.setEnabled(ready and bool(self.connector and self.game))
        local=m.get("current") if self.game and m.get("game")==str(self.game) else None
        w.mod_install.setEnabled(ready and disconnected and bool(self.connector and self.game and (self.mod_entry or local) and w.connector.region))
        w.mod_verify.setEnabled(ready and bool(m.get("current")))
        w.mod_rollback.setEnabled(ready and disconnected and bool(m.get("previous")) and m.get("region")==getattr(w.connector,"region",None))
        w.mod_remove.setEnabled(ready and disconnected and bool(m.get("current")))
    def submit(self,widget,message,fn,done):
        if not self.enabled or self.future is not None:return
        widget.setText(message);self.job=(widget,done);self.future=self.executor.submit(fn);self.timer.start();self.render()
    def finish(self):
        if self.future is None or not self.future.done():return
        future=self.future;widget,done=self.job;self.future=None;self.timer.stop()
        try:done(future.result())
        except Exception as exc:
            widget.setText("Update operation unavailable: "+str(exc)[:300])
            self.w.logger.warning("UPDATE_OPERATION_FAILED %s",type(exc).__name__)
        self.render()
    def confirm(self,title,message):
        return QMessageBox.question(self.w,title,message)==QMessageBox.StandardButton.Yes
    def app_result(self,e):
        self.app_entry=e
        self.w.app_update_status.setText(("New application "+e["version"]+" available"+("" if updater.can_install(self.root) else " (install from the original released Windows EXE)")) if e else "No newer published application")
    def check_app(self):
        self.app_entry=None;self.submit(self.w.app_update_status,"Checking application…",lambda:updater.available(self.transport),self.app_result)
    def install_app(self):
        if not self.app_entry or not updater.can_install(self.root):return
        e=self.app_entry
        if self.confirm("Application update","Download verified version "+e["version"]+" and approve installation on next restart?"):
            self.submit(self.w.app_update_status,"Downloading and verifying application…",lambda:updater.stage(self.root,e,self.transport),
                lambda token:self.w.app_update_status.setText("Verified update ready. Restart and install, or close and reopen later."))
    def restart(self):
        if not self.confirm("Restart and install","Close Ultra Lite and install the approved update now?"):return
        try:
            p=updater.pending(self.root);updater.start_helper(self.root,p["token"]);self.w.close()
        except (OSError,ValueError,TypeError) as exc:self.w.app_update_status.setText(str(exc))
    def db_result(self,result):
        self.db_entry,note=result
        active=self.w.reference_cache.reference.active if self.w.reference_cache else None
        installed=self.db.reference.active
        if installed and installed!=active and self.db_entry is None:note+=". Restart Ultra Lite to activate."
        self.w.db_update_status.setText(note)
    def check_db(self):
        self.db_entry=None;self.submit(self.w.db_update_status,"Checking database…",self.db.check,self.db_result)
    def install_db(self):
        e=self.db_entry
        if e and self.confirm("Database update","Download and verify "+description(e)+"? The new catalogue becomes active when you restart Ultra Lite."):
            self.submit(self.w.db_update_status,"Downloading and verifying database…",lambda:self.db.install(e),self.db_installed)
    def db_installed(self,m):
        self.db_entry=None;self.w.db_update_status.setText(description(m)+" verified. Restart Ultra Lite to activate.")
    def rollback_db(self):
        if self.confirm("Restore database","Activate the previous verified catalogue on next restart?"):
            self.submit(self.w.db_update_status,"Verifying previous database…",self.db.rollback,self.db_installed)
    def choose_game(self):
        p=QFileDialog.getExistingDirectory(self.w,"Select World of Tanks folder",str(self.game or Path.home()))
        if p:self.set_game(p)
    def detect(self):
        p=detect_game()
        if p:self.set_game(p)
        else:self.w.mod_update_status.setText("Game not found automatically. Choose game folder.")
    def set_game(self,p):
        game=game_candidate(p)
        if game is None:self.w.mod_update_status.setText("Not a valid World of Tanks folder.");return
        self.game=game;self.mod_entry=None;self.w.mod_update_status.setText("Check connector compatibility.");self.render()
    def mod_result(self,result):
        self.mod_entry,note=result;self.w.mod_update_status.setText(note)
    def check_mod(self):
        self.mod_entry=None;game=self.game
        self.submit(self.w.mod_update_status,"Checking connector…",lambda:self.connector.check(game),self.mod_result)
    def install_mod(self):
        game=self.game;region=self.w.connector.region;e=self.mod_entry
        if e is None:
            try:
                m=self.connector.state()
                if m["game"]==str(game):e=m["current"]
            except (ValueError,OSError):pass
        if e and not self.w.accounts.connected and self.confirm("Install or update connector","Close World of Tanks first. Install only UltraLiteConnector for "+region.upper()+" in the selected game folder? If using the unpublished acceptance bundle, live game compatibility is not yet certified."):
            self.submit(self.w.mod_update_status,"Installing verified connector…",lambda:self.connector.install(game,region,e),self.mod_installed)
    def mod_installed(self,m):
        self.w.mod_update_status.setText("Verified installed: "+m["current"]["version"]+" / game "+m["patch"]+". Start game to connect.")
        self.w.logger.info("CONNECTOR_INSTALLED %s",m["current"]["version"])
    def verify_mod(self):
        self.submit(self.w.mod_update_status,"Verifying connector…",self.connector.verify,self.mod_installed)
    def rollback_mod(self):
        if self.confirm("Restore connector","Close World of Tanks and restore the prior compatible verified connector?"):
            self.submit(self.w.mod_update_status,"Restoring connector…",self.connector.rollback,self.mod_installed)
    def remove_mod(self):
        if self.confirm("Remove connector","Close World of Tanks and remove only this installation's UltraLiteConnector?"):
            self.submit(self.w.mod_update_status,"Removing connector…",self.connector.remove,lambda _:self.w.mod_update_status.setText("Connector removed. Account data retained."))
    def check_all(self):
        if not self.enabled or self.future is not None:return
        try:
            if updater.pending(self.root):return
        except (ValueError,OSError):return
        game=self.game;self.app_entry=self.db_entry=self.mod_entry=None
        def run():
            results=[]
            for fn in (lambda:updater.available(self.transport),self.db.check,lambda:self.connector.check(game) if game and self.connector else (None,"Choose game folder to check compatibility")):
                try:results.append((True,fn()))
                except Exception as exc:results.append((False,str(exc)[:300]))
            return results
        def done(results):
            for (ok,result),widget,display in zip(results,(self.w.app_update_status,self.w.db_update_status,self.w.mod_update_status),(self.app_result,self.db_result,self.mod_result)):
                if ok:display(result)
                else:widget.setText("Check unavailable: "+result)
        self.submit(self.w.app_update_status,"Checking official updates…",run,done)
    def close(self):
        self.enabled=False;self.timer.stop();self.schedule.stop();self.executor.shutdown(wait=True,cancel_futures=True)

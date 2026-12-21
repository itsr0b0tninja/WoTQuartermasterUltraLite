"""Account-fenced background route, presentation and completion export."""
import os,tempfile,unittest
from concurrent.futures import Future
from types import SimpleNamespace
from pathlib import Path
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from PySide6.QtWidgets import QApplication
from src.core.accounts import Accounts
from src.core.database import Database
from src.core.foundation import Settings,setup_logging
from src.ui.window import Window
from test_accounts import report,A,B

class ProgressionUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])

    def test_route_calculation_status_survives_sync_refresh(self):
        with tempfile.TemporaryDirectory() as root:
            db=Database(root);log=setup_logging(root);accounts=Accounts(db,log)
            def sync(stamp):
                accounts.apply_report(report(A,stamp,"Alpha"),sections={"sync_quality":{"game_version":"2.4.2.2"}})
            sync(100)
            accounts.save_progression(A,{"tank_id":17,"name":"Target A","subrole":"Passive Scout","status":"pending_route"},[],[])
            w=Window(Settings(root,db),log,accounts)
            try:
                w.reference_cache=SimpleNamespace(identity=lambda:"fixture",reference=SimpleNamespace(active={"game_version":"2.4.2.2"}))
                w.route_service=SimpleNamespace()
                w.route_token=w.route_identity(accounts.view())
                w.route_future=Future()
                w.render_account()
                self.assertIn("Calculating research path",w.objective.text())
                self.assertIn("Calculating research path",w.route_steps.text())
                sync(101);w.render_account()
                self.assertIn("Calculating research path",w.objective.text())
                self.assertIn("Calculating research path",w.route_steps.text())
                w.route_future=None;w.route_failed_token=w.route_token
                w.render_account()
                self.assertIn("calculation failed",w.objective.text())
                self.assertIn("calculation failed",w.route_steps.text())
            finally:
                w.route_future=None;w.close()
                for h in list(log.handlers):log.removeHandler(h);h.close()

    def test_route_refresh_account_fence_and_completion_export(self):
        with tempfile.TemporaryDirectory() as root:
            db=Database(root);log=setup_logging(root);accounts=Accounts(db,log)
            accounts.apply_report(report(A,100,"Alpha"))
            target={"tank_id":17,"name":"Target A","subrole":"Passive Scout","status":"pending_route"}
            accounts.save_progression(A,target,[],[{"text":"retained"}])
            w=Window(Settings(root,db),log,accounts)
            try:
                w.reference_cache=SimpleNamespace(identity=lambda:"fixture",reference=SimpleNamespace(active={"game_version":"2.4.2.2"}))
                step={"tank_id":17,"tank_name":"Target A","crew_source_tank_id":17,"kind":"research","description":"Research target","remaining_xp":123,"cost":{},"credit_cost":0,"wallet_buffer":500000,"subrole":"Passive Scout"}
                def calculate(state,settings):
                    return {"status":"active","steps":[step],"notes":[],"remaining_xp":123,"remaining_credits":0,"quality":"test","checklist":[],"limited":False}
                w.route_service=SimpleNamespace(calculate=calculate)
                w.request_route(accounts.view());w.route_future.result(timeout=5)
                accounts.apply_report(report(B,101,"Beta"));w.render_account();w.finish_route()
                self.assertIsNone(accounts.view()["progression"])
                self.assertNotIn("Target A",w.objective.text())
                accounts.apply_report(report(A,102,"Alpha"),sections={"sync_quality":{"game_version":"2.4.2.2"}});w.render_account()
                w.route_future.result(timeout=5);w.finish_route()
                self.assertIn("123 XP",w.objective.text())
                p=accounts.view()["progression"]
                self.assertEqual(p["route"],[step]);self.assertEqual(p["recommendations"],[{"text":"retained"}])
                w.route_service=SimpleNamespace(calculate=lambda state,settings:{"status":"completed","steps":[],"notes":[],"remaining_xp":0,"remaining_credits":0,"quality":"test","checklist":["Improve gun"],"limited":False})
                w.route_epoch+=1;w.request_route(accounts.view())
                w.route_future.result(timeout=5);w.finish_route()
                p=accounts.view()["progression"]
                self.assertEqual(p["target"]["status"],"completed")
                path=Path(p["target"]["route_meta"]["checklist_path"])
                self.assertTrue(path.exists());self.assertIn("Improve gun",path.read_text())
                self.assertIn("Target prepared",w.objective.text());self.assertEqual(p["route"],[])
            finally:
                w.close()
                for h in list(log.handlers):log.removeHandler(h);h.close()

    def test_advice_worker_is_fenced_and_resolved_changes_removed(self):
        with tempfile.TemporaryDirectory() as root:
            db=Database(root);log=setup_logging(root);accounts=Accounts(db,log)
            def sync(account,stamp):
                accounts.apply_report(report(account,stamp,"Pilot"),sections={"sync_quality":{"game_version":"2.4.2.2"}})
            sync(A,100)
            target={"tank_id":17,"name":"Target A","subrole":"Passive Scout","status":"active"}
            step={"tank_id":17,"kind":"research","description":"Research target","credit_cost":0,"cost":{},"wallet_buffer":500000}
            accounts.save_progression(A,target,[step],[])
            w=Window(Settings(root,db),log,accounts)
            try:
                w.reference_cache=SimpleNamespace(identity=lambda:"fixture",reference=SimpleNamespace(active={"game_version":"2.4.2.2"}))
                w.route_service=SimpleNamespace()
                result={"status":"live","tank_id":17,"recommendations":[{"key":"perk:1","text":"Select Recon"}],"item_ids":[18],"crew_ids":[1]}
                w.advice_service=SimpleNamespace(calculate=lambda *args:result)
                w.route_token=w.route_identity(accounts.view())
                w.request_advice(accounts.view());w.advice_future.result(timeout=5)
                sync(B,101);w.render_account();w.finish_advice()
                self.assertIsNone(accounts.view()["progression"]);self.assertNotIn("Select Recon",w.recommendations.text())
                sync(A,102)
                w.route_token=w.route_identity(accounts.view());w.render_account()
                w.advice_future.result(timeout=5);w.finish_advice()
                self.assertIn("Select Recon",w.recommendations.text())
                self.assertEqual(accounts.view()["progression"]["recommendations"],result["recommendations"])
                self.assertEqual(w.advice_watch,[18])
                w.advice_service=SimpleNamespace(calculate=lambda *args:{**result,"recommendations":[]})
                w.advice_token=None;w.request_advice(accounts.view())
                w.advice_future.result(timeout=5);w.finish_advice()
                self.assertEqual(w.recommendations.text(),"No changes required.")
                self.assertEqual(accounts.view()["progression"]["recommendations"],[])
                self.assertEqual(accounts.view()["progression"]["route"],[step])
                accounts.disconnect();w.route_token=w.route_identity(accounts.view());w.render_account()
                self.assertIn("Cached advice",w.recommendations.text())
            finally:
                w.close()
                for h in list(log.handlers):log.removeHandler(h);h.close()

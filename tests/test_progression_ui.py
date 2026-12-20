"""Account-fenced background route, presentation and completion export."""
import os,tempfile,unittest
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
                accounts.apply_report(report(A,102,"Alpha"));w.render_account()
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

import os,tempfile,unittest
from types import SimpleNamespace
from PySide6.QtWidgets import QApplication
from src.core.database import Database
from src.core.accounts import Accounts
from src.core.foundation import Settings,setup_logging
from src.ui.window import Window
from test_accounts import report,A,B
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

class SetupUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def test_setup_independent_and_account_fenced(self):
        with tempfile.TemporaryDirectory() as root:
            db=Database(root);log=setup_logging(root);accounts=Accounts(db,log)
            accounts.apply_report(report(A,100,"Alpha"))
            accounts.save_progression(A,{"name":"Original"},[],[])
            w=Window(Settings(root,db),log,accounts)
            try:
                tank=dict(id=100,name="Test Tank",tier=6,nation="UK",researchable=True)
                w.reference_cache=SimpleNamespace(reference=SimpleNamespace(active={"game_version":"test"}))
                w.reference_vehicles=[tank]
                result=dict(tank=tank,subrole="Passive Scout",mode="Best",score=80,coverage=90,
                            items=[],priced=None,buffer=500000,buffer_quality="estimate",stock_fit=True,complete=True,notes=[],watch_ids=[100])
                w.setup_service=SimpleNamespace(calculate=lambda *args:result)
                w.refresh_setup_tanks()
                w.setup_tank.set_current_data(100,notify=True)
                self.assertTrue(w.configure.isEnabled());w.start_setup()
                w.setup_future.result(timeout=5);w.finish_setup()
                self.assertIn("Test Tank",w.setup_results.text())
                self.assertEqual(accounts.view()["progression"]["target"]["name"],"Original")
                accounts.apply_report(report(A,101,"Alpha"));w.render_account()
                self.assertIn("Test Tank",w.setup_results.text())
                accounts.apply_report(report(B,102,"Beta"));w.render_account()
                self.assertNotIn("Test Tank",w.setup_results.text())
                self.assertIsNone(accounts.view()["progression"])
            finally:
                w.close()
                for h in list(log.handlers):log.removeHandler(h);h.close()

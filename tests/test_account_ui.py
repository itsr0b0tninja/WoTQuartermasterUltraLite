import os
import tempfile
import unittest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from src.core.accounts import Accounts
from src.core.database import Database
from src.core.foundation import Settings, setup_logging
from src.ui.window import Window, PAGES
from test_accounts import report, A, B


class AccountUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_cached_account_switch_header_and_route_isolation(self):
        with tempfile.TemporaryDirectory() as root:
            db = Database(root)
            settings = Settings(root, db)
            log = setup_logging(root)
            accounts = Accounts(db, log)
            accounts.apply_report(report(A, 100, "Alpha"))
            accounts.save_progression(A, {"name": "Alpha Tank"}, [], [])
            accounts.apply_report(report(B, 101, "Beta"))
            accounts.save_progression(B, {"name": "Beta Tank"}, [], [])
            accounts.disconnect()
            w = Window(settings, log, accounts)
            w.show_restored()
            self.app.processEvents()
            self.assertEqual(tuple(w.pages), PAGES)
            self.assertIn("Beta", w.account_header.text())
            self.assertIn("NA", w.account_header.text())
            self.assertIn("cached", w.connection_header.text())
            self.assertIn("Beta Tank", w.target_tank.text())
            self.assertTrue(w.account_selector.isVisible())
            w.account_selector.set_current_data(A, notify=True)
            self.assertIn("Alpha", w.account_header.text())
            self.assertIn("Alpha Tank", w.target_tank.text())
            self.assertNotIn("Beta Tank", w.target_tank.text())
            accounts.apply_report(report(B, 102, "Beta"))
            w.render_account()
            self.assertIn("Connected", w.connection_header.text())
            self.assertFalse(w.account_selector.isVisible())
            self.assertIn("Beta Tank", w.target_tank.text())
            w.close()
            for handler in list(log.handlers):
                log.removeHandler(handler)
                handler.close()

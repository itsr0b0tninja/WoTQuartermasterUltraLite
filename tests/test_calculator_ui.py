import os
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtWidgets import QApplication,QMessageBox
from src.core.accounts import Accounts
from src.core.database import Database
from src.core.foundation import Settings,setup_logging
from src.ui.window import Window
from test_accounts import report,A,B
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

class Scorer:
    def available(self,mode):return mode=="Upgraded"
    def generation(self):return "fixture-generation"
    def top(self,profile,mode,tiers,nation):
        return [dict(id=100+i,name=f"Tank {i}",tier=6,nation="UK",score=80-i,coverage=90,
                     role="Scout",subrole="Passive Scout",provisional=True) for i in range(5)]
    def optimal(self,tank,mode):return self.top(None,mode,None,None)[0]

class CalculatorUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        self.root=tempfile.TemporaryDirectory();db=Database(self.root.name);self.log=setup_logging(self.root.name)
        self.accounts=Accounts(db,self.log);self.accounts.apply_report(report(A,100,"Alpha"))
        self.accounts.save_progression(A,{"name":"Old target"},[{"action":"old"}],[])
        self.w=Window(Settings(self.root.name,db),self.log,self.accounts)
        self.w.scorer=Scorer();self.w.calc_config.setCurrentText("Upgraded")
    def tearDown(self):
        self.w.close()
        for handler in list(self.log.handlers):self.log.removeHandler(handler);handler.close()
        self.root.cleanup()
    def finish(self):
        self.w.score_future.result(timeout=5);self.w.finish_calculation()
    def test_rank_preview_and_confirm_any_of_five(self):
        w=self.w;self.assertTrue(w.calculate.isEnabled());w.start_calculation();self.finish()
        self.assertEqual(len(w.result_rows),5)
        self.assertEqual(self.accounts.view()["progression"]["target"]["name"],"Old target")
        w.result_select.set_current_data(104,notify=True)
        self.assertTrue(w.confirm_target.isEnabled())
        with patch("src.ui.window.QMessageBox.question",return_value=QMessageBox.StandardButton.No):w.confirm_calculation_target()
        self.assertEqual(self.accounts.view()["progression"]["target"]["name"],"Old target")
        with patch("src.ui.window.QMessageBox.question",return_value=QMessageBox.StandardButton.Yes):w.confirm_calculation_target()
        p=self.accounts.view()["progression"];self.assertEqual(p["target"]["tank_id"],104)
        self.assertEqual(p["route"],[]);self.assertEqual(p["target"]["status"],"pending_route")
    def test_account_switch_invalidates_preview_and_heartbeat_does_not(self):
        w=self.w;w.start_calculation();self.finish()
        w.result_select.set_current_data(102,notify=True)
        self.accounts.apply_report(report(A,101,"Alpha"));w.render_account()
        self.assertTrue(w.confirm_target.isEnabled())
        self.accounts.apply_report(report(B,102,"Beta"));w.render_account()
        self.assertFalse(w.confirm_target.isEnabled());self.assertIsNone(self.accounts.view()["progression"])
    def test_cached_account_can_confirm_target_offline(self):
        w=self.w;self.accounts.disconnect();w.render_account()
        self.assertFalse(self.accounts.live)
        w.start_calculation();self.finish()
        w.result_select.set_current_data(103,notify=True)
        self.assertTrue(w.confirm_target.isEnabled())
        with patch("src.ui.window.QMessageBox.question",return_value=QMessageBox.StandardButton.Yes):
            w.confirm_calculation_target()
        self.assertEqual(self.accounts.view()["progression"]["target"]["tank_id"],103)
    def test_direct_method_and_filter_invalidation(self):
        w=self.w;w.by_tank.setChecked(True);w.calc_tank.set_options([("Tank 0",100)])
        w.calc_tank.set_current_data(100,notify=True);self.finish()
        self.assertEqual(w.result_rows[0]["subrole"],"Passive Scout");self.assertTrue(w.confirm_target.isEnabled())
        w.calc_config.setCurrentText("Fully Configured");self.assertFalse(w.calculate.isEnabled());self.assertFalse(w.confirm_target.isEnabled())
    def test_weight_ui_total_and_save_reset(self):
        w=self.w;w.profile_group.setCurrentText("Concealment")
        w.profile_spins["still"].setValue(70);self.assertFalse(w.profile_save.isEnabled())
        w.profile_spins["moving"].setValue(25);self.assertTrue(w.profile_save.isEnabled());w.save_profile_group()
        self.assertEqual(w.profile_store.get("passive_scout")["groups"]["Concealment"]["still"],70)
        w.reset_profile();self.assertEqual(w.profile_store.get("passive_scout")["groups"]["Concealment"]["still"],75)

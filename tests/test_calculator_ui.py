import os,tempfile,unittest
from unittest.mock import patch
from PySide6.QtWidgets import QApplication,QMessageBox
from src.core.accounts import Accounts
from src.core.database import Database
from src.core.foundation import Settings,setup_logging
from src.ui.window import Window
from test_accounts import report,A,B
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

class Ref:
    def identity(self):return "fixture-generation"
def tank(i,**kw):
    return dict(id=100+i,name=f"Tank {i}",tier=6,nation="UK",researchable=True,**{"class":"lightTank"},game_tags=["role_LT_scout"])|kw

class CalculatorUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        self.root=tempfile.TemporaryDirectory();db=Database(self.root.name);self.log=setup_logging(self.root.name)
        self.accounts=Accounts(db,self.log);self.accounts.apply_report(report(A,100,"Alpha"))
        self.accounts.save_progression(A,{"name":"Old target"},[{"action":"old"}],[])
        self.w=Window(Settings(self.root.name,db),self.log,self.accounts)
        self.w.reference_cache=Ref();self.w.reference_vehicles=[tank(i) for i in range(12)]
        self.w.refresh_calc_roles();self.w.update_calculator_controls();self.calls=[]
        def fetch(v,k):
            self.calls.append(v["id"])
            return {"tank_id":v["id"],"region":"EU","period_days":30,"cohort":"52–56%","differential_pp":v["id"]-105}
        self.w.fetch_rank=fetch
    def tearDown(self):
        if self.w.rank_search:self.w.cancel_rank();self.finish()
        self.w.close()
        for handler in list(self.log.handlers):self.log.removeHandler(handler);handler.close()
        self.root.cleanup()
    def finish(self):
        while self.w.rank_search:
            self.w.rank_timer.stop();self.w.finish_calculation()
    def test_rank_preview_and_confirm_any_of_ten(self):
        w=self.w;self.assertTrue(w.calculate.isEnabled());w.start_calculation();self.finish()
        self.assertEqual([r["id"] for r in w.result_rows],list(range(111,101,-1)))
        self.assertEqual(len(self.calls),12)
        self.assertEqual(self.accounts.view()["progression"]["target"]["name"],"Old target")
        w.result_table.selectRow(7)
        self.assertTrue(w.confirm_target.isEnabled())
        with patch("src.ui.window.QMessageBox.question",return_value=QMessageBox.StandardButton.No):w.confirm_calculation_target()
        self.assertEqual(self.accounts.view()["progression"]["target"]["name"],"Old target")
        with patch("src.ui.window.QMessageBox.question",return_value=QMessageBox.StandardButton.Yes):w.confirm_calculation_target()
        p=self.accounts.view()["progression"];self.assertEqual(p["target"]["tank_id"],104)
        self.assertEqual(p["target"]["role"],"Scout");self.assertNotIn("score",p["target"]);self.assertNotIn("subrole",p["target"])
        self.assertEqual(p["route"],[]);self.assertEqual(p["target"]["status"],"pending_route")
    def test_account_switch_invalidates_preview_and_heartbeat_does_not(self):
        w=self.w;w.start_calculation();self.finish()
        w.result_table.selectRow(1)
        self.accounts.apply_report(report(A,101,"Alpha"));w.render_account()
        self.assertTrue(w.confirm_target.isEnabled())
        self.accounts.apply_report(report(B,102,"Beta"));w.render_account()
        self.assertFalse(w.confirm_target.isEnabled());self.assertIsNone(self.accounts.view()["progression"])
    def test_cached_account_can_confirm_target_offline(self):
        w=self.w;self.accounts.disconnect();w.render_account()
        self.assertFalse(self.accounts.live)
        w.start_calculation();self.finish();w.result_table.selectRow(0)
        self.assertTrue(w.confirm_target.isEnabled())
        with patch("src.ui.window.QMessageBox.question",return_value=QMessageBox.StandardButton.Yes):w.confirm_calculation_target()
        self.assertEqual(self.accounts.view()["progression"]["target"]["tank_id"],111)
    def test_direct_method_and_filter_invalidation(self):
        w=self.w;w.by_tank.setChecked(True);w.calc_tank.set_options([("Tank 0",100)])
        w.calc_tank.set_current_data(100,notify=True)
        self.assertEqual(w.result_rows[0]["role"],"Scout");self.assertTrue(w.confirm_target.isEnabled())
        self.assertEqual(self.calls,[])
        w.by_role.setChecked(True);self.assertFalse(w.confirm_target.isEnabled())
    def test_cancel_and_reuse_cache(self):
        w=self.w;w.start_calculation();w.finish_calculation();w.cancel_rank();self.finish()
        self.assertEqual(self.calls,[100]);self.assertFalse(w.confirm_target.isEnabled())
        w.start_calculation();self.finish();self.assertEqual(len(self.calls),12)
        w.start_calculation();self.finish();self.assertEqual(len(self.calls),12)
    def test_partial_results_are_labelled_and_generation_fenced(self):
        from src.core.tomato_dom import EvidenceUnavailable
        w=self.w;original=w.fetch_rank
        def fetch(v,k):
            if v["id"]==101:raise EvidenceUnavailable("No cohort data")
            return original(v,k)
        w.fetch_rank=fetch;w.start_calculation();self.finish()
        self.assertIn("11/12 current",w.calc_results.text())
        self.assertIn("incomplete ranking",w.calc_results.text())
        self.assertEqual(len(w.result_rows),10)
        w.result_table.selectRow(0)
        w.reference_cache.identity=lambda:"different-generation"
        with patch("src.ui.window.QMessageBox.question") as prompt:w.confirm_calculation_target();prompt.assert_not_called()
        self.assertFalse(w.confirm_target.isEnabled())
    def test_account_switch_during_search(self):
        w=self.w
        w.start_calculation();w.finish_calculation()
        self.accounts.apply_report(report(B,102,"Beta"));w.render_account();self.finish()
        self.assertEqual(self.calls,[100]);self.assertFalse(w.confirm_target.isEnabled())
        self.assertEqual(w.result_rows,[])
    def test_role_explanation_tracks_official_selection(self):
        w=self.w
        w.reference_vehicles += [tank(20,**{"class":"heavyTank","game_tags":["role_HT_break"]}),
            tank(21,tier=5,game_tags=[])]
        w.refresh_calc_roles()
        self.assertIn("all roles",w.calc_role_description.text().lower())
        w.calc_role.setCurrentIndex(w.calc_role.findData("role_LT_scout"))
        self.assertIn("concealment",w.calc_role_description.text())
        w.calc_role.setCurrentIndex(w.calc_role.findData("class-only"))
        self.assertIn("no verified individual role",w.calc_role_description.text())
        w.calc_class.setCurrentText("Heavy Tank")
        w.calc_role.setCurrentIndex(w.calc_role.findData("role_HT_break"))
        self.assertIn("spearhead",w.calc_role_description.text())
        w.by_tank.setChecked(True)
        self.assertTrue(w.calc_role_description.parentWidget().isHidden())
    def test_no_weight_controls(self):
        self.assertFalse(hasattr(self.w,"profile_store"))
        self.assertFalse(hasattr(self.w,"profile_picker"))
        self.assertFalse(hasattr(self.w,"setup_subrole"))

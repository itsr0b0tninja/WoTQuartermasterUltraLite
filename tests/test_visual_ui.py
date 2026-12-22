"""Native Qt rendering and controls for the approved five-tab redesign."""
import os,tempfile,unittest,time
from concurrent.futures import Future
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QToolButton
from src.core.foundation import Settings,setup_logging
from src.ui.window import Window,PAGES
from src.ui.presentation import objective_meter,route_sections,advice_sections,configuration_sections,crew_sections
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

class VisualUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        self.root=tempfile.TemporaryDirectory();self.log=setup_logging(self.root.name)
        self.w=Window(Settings(self.root.name),self.log)
        self.w.show();self.app.processEvents()
    def tearDown(self):
        self.w.close();self.app.processEvents()
        for h in list(self.log.handlers):self.log.removeHandler(h);h.close()
        self.root.cleanup()
    def test_objective_meter_and_unknown(self):
        b=self.w.objective_progress
        objective_meter(b,dict(kind="research",xp_cost=10000,combat_xp=5000,free_xp=1000))
        self.assertFalse(b.isHidden());self.assertEqual(b.value(),600)
        self.assertIn("6,000 / 10,000",b.format())
        objective_meter(b,dict(kind="purchase_tank",credit_cost=6000000,spending_credits=3000000))
        self.assertEqual(b.value(),500)
        objective_meter(b,dict(kind="research",xp_cost=1000,combat_xp=None))
        self.assertTrue(b.isHidden())
    def test_long_route_fold_persistence_and_order(self):
        w=self.w
        rows=[dict(tank_id=i//3,tank_name=f"Vehicle {i//3} with long name",kind="research",description=f"Research module {i} — detailed native module description",xp_cost=1000+i,mandatory=i%2==0,forecast=i%3==2) for i in range(42)]
        groups=route_sections(rows,[dict(id=i,tier=6+i%5,**{"class":"lightTank"},game_tags=["role_LT_scout"]) for i in range(14)])
        self.assertEqual(sum(len(g[2]) for g in groups),42)
        self.assertIn("Tier 6",groups[0][1]);self.assertIn("Scout",groups[0][1])
        self.assertTrue(groups[0][3]);self.assertFalse(groups[1][3])
        w.navigate("Research Path");w.route_steps.render("test route",groups);self.app.processEvents()
        buttons=w.route_steps.findChildren(QToolButton)
        self.assertEqual(len(buttons),14);self.assertTrue(buttons[0].isChecked());self.assertFalse(buttons[1].isChecked())
        buttons[1].setFocus();QTest.keyClick(buttons[1],Qt.Key.Key_Space);self.assertTrue(buttons[1].isChecked())
        w.route_steps.render("updated",groups);self.assertTrue(w.route_steps.findChildren(QToolButton)[1].isChecked())
        w.route_steps.clear_folds();w.route_steps.render("new target",groups);self.assertFalse(w.route_steps.findChildren(QToolButton)[1].isChecked())
    def test_configuration_and_resize_all_five(self):
        w=self.w
        rows=[dict(category="gun",id=1,name="Long-barrelled gun — example long module designation",count=1,base={"credits":10000}),
              dict(category="equipment",id=2,name="Improved ventilation",count=1,slot=0,slot_categories=["Mobility"],base={"credits":500000}),
              dict(category="ammunition",id=3,name="Standard shell",count=30,base={"credits":1000})]
        setup=dict(items=rows,priced=None,current_configuration={"gun":[dict(name="Current gun",count=1)]},current_configuration_quality="Cached observation")
        groups=configuration_sections(setup)
        self.assertEqual(len(groups),3)
        self.assertEqual(groups[0][2][0],("Current","Gun: Current gun","Cached observation"))
        self.assertIn("not assessed",groups[0][2][1][2])
        w.setup_results.render("setup",groups)
        plan={"members":[{"slot":0,"role":"Commander","name":"An exceptionally long crew member name","origin":"transfer","retrain":True,"perks":[{"role":"Commander","bonus":False,"selected":[{"name":"Recon","status":"Trained","level":100}],"recommended":[{"name":"Concealment","status":"Select","level":None,"usage_pct":97.6}]}]}]}
        groups=crew_sections(plan,False);self.assertIn("97.6% usage",groups[0][2][-1][-1])
        w.route_crew.render("crew",groups)
        a=advice_sections([{"kind":"equipment","text":"Mount optics"},{"kind":"perk","text":"Select Concealment for named crew"}])
        self.assertEqual([x[0] for x in a],["Equipment","Crew perks"])
        w.recommendations.render("advice",a)
        for width,height in ((680,460),(900,660),(1280,800)):
            w.resize(width,height)
            for name in PAGES:
                w.navigate(name);self.app.processEvents()
                self.assertEqual(w.width(),width,(name,width))
                self.assertEqual(w.height(),height,(name,height))
                page=w.pages[name]
                self.assertEqual(page.horizontalScrollBar().maximum(),0,(name,width))
                self.assertFalse(w.grab().isNull())
        self.assertTrue(w.rules_view.findChildren(QToolButton))
        w.resize(680,460);w.navigate("Settings")
        for toggle in w.rules_view.findChildren(QToolButton):toggle.setChecked(True)
        self.app.processEvents()
        self.assertEqual(w.pages["Settings"].horizontalScrollBar().maximum(),0)
        for key in ("wallet_base","gold_buffer","spending"):
            field=w.controls[key]
            self.assertGreaterEqual(field.width(),field.minimumSizeHint().width())
    def test_rank_table_keyboard_and_long_names(self):
        w=self.w
        rows=[dict(id=i,name="Very long tank designation "+str(i),tier=10,nation="UK",role="Scout",role_status="verified",status="fresh",differential_pp=10-i,cohort_players=100,cohort_battles=1000,overall_battles=2000,retrieved_at=time.time()) for i in range(10)]
        w.show_rank_results(rows,"10/10 current",(None,None,None))
        w.navigate("Calculator");w.result_table.selectRow(0);w.result_table.setFocus()
        QTest.keyClick(w.result_table,Qt.Key.Key_Down)
        self.assertEqual(w.result_table.currentRow(),1)
        self.assertEqual(w.result_table.rowCount(),10)
        self.assertEqual(w.result_table.item(9,1).toolTip(),rows[9]["name"])
        # A wide table must scroll internally, rather than forcing the whole
        # page to grow horizontally under native style/column size hints.
        for i in range(8):w.result_table.setColumnWidth(i,250)
        w.resize(680,460);self.app.processEvents()
        self.assertEqual(w.pages["Calculator"].horizontalScrollBar().maximum(),0)
        self.assertGreater(w.result_table.horizontalScrollBar().maximum(),0)
        self.assertEqual(w.result_table.currentRow(),1)

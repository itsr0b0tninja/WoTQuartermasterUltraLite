import unittest,os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from src.core.tomato_dom import parse_snapshot,EvidenceUnavailable,tank_url,DOM_SCRIPT

def snap(tab):
    return {"url":tank_url(58961,"manticore",tab),"tank":"Manticore","region":["EU"],"tab":{"stats":"Stats","loadouts":"Loadout Analytics","pro-loadouts":"Pro Loadouts"}[tab]}

class TomatoTests(unittest.TestCase):
    def test_ranking(self):
        s=snap("stats");s["ranking"]={"period":["Recent 30 Days"],"cohort":"52–56% players\n−0.70%"}
        r=parse_snapshot(s,58961,"stats");self.assertEqual(r["differential_pp"],-.7);self.assertIsNone(r["cohort_battles"])
        fixed={**s,"ranking":{**s["ranking"],"period":["Combat"],"fixed_period":True,"summary":"Updated 18 hours ago\n401,986\nBattles"}}
        self.assertEqual(parse_snapshot(fixed,58961,"stats")["overall_30_day_battles"],401986)
        for updates in ({"period":["Onslaught"]},{"cohort":"48–52% players 1%"},{"cohort":"52–56% players —"}):
            with self.subTest(updates=updates),self.assertRaises(EvidenceUnavailable):
                parse_snapshot({**s,"ranking":{**s["ranking"],**updates}},58961,"stats")
        for updates in ({"region":["NA"]},{"tab":"Specs"},{"url":"https://tomato.gg/tanks/1/other/EU"}):
            with self.subTest(updates=updates),self.assertRaises(EvidenceUnavailable):parse_snapshot({**s,**updates},58961,"stats")
    def test_analytics(self):
        s=snap("loadouts");s["analytics"]={"Equipment (In-game)":{"header":"Sample","headers":["#","","Usage","Battles","Adjusted WR ±"],"rows":[[{"text":"1"},{"images":["optics","exhaust"]},{"text":"76.79%"},{"text":"383,971"},{"text":"+0.09%"}]]}}
        s["crew"]=[{"header":"Commander\nAll","roles":["commander","radioman"],"perks":[{"id":"brotherhood","text":"Brothers in Arms\n97.9%"}]}]
        r=parse_snapshot(s,58961,"loadouts");self.assertEqual(r["tables"]["Equipment (In-game)"]["rows"][0]["adjusted_wr_pp"],.09);self.assertEqual(r["crew"][0]["perks"][0]["usage_pct"],97.9);self.assertIn("Field Mods (In-game)",r["gaps"])
        s["analytics"]["Equipment (In-game)"]["rows"][0][-1]["text"]="—"
        self.assertIn("Equipment (In-game)",parse_snapshot(s,58961,"loadouts")["gaps"])
    def test_neutral_field_icon_preserved(self):
        s=snap("loadouts");s["analytics"]={"Field Mods (In-game)":{"header":"Sample","headers":["#","","Usage","Battles","Adjusted WR ±"],"rows":[[{"text":"1"},{"images":["Neutral","Sensitive Optics"],"image_paths":["/field-mods/choice_disabled.webp","/field-mods/improvedScope.webp"]},{"text":"10%"},{"text":"100"},{"text":"+0.1%"}]]}}
        row=parse_snapshot(s,58961,"loadouts")["tables"]["Field Mods (In-game)"]["rows"][0]
        self.assertEqual(row["disabled_indices"],[0])
        self.assertEqual(row["item_keys"],["choice","improvedScope"])
    def test_public_image_ids(self):
        s=snap("loadouts");s["analytics"]={"Consumables (In-game)":{"header":"Sample","headers":["#","","Usage","Battles","Adjusted WR ±"],"rows":[[{"text":"1"},{"images":["Test Skill","Small Repair Kit"],"image_paths":["/equipment/ration_uk.webp","/equipment/smallRepairkit.webp"]},{"text":"10%"},{"text":"100"},{"text":"+0.1%"}]]}}
        row=parse_snapshot(s,58961,"loadouts")["tables"]["Consumables (In-game)"]["rows"][0]
        self.assertEqual(row["item_keys"],["ration_uk","smallRepairkit"])
        self.assertEqual(row["items"],["Test Skill","Small Repair Kit"])
    def test_pro_missing_and_zero(self):
        s=snap("pro-loadouts")
        with self.assertRaises(EvidenceUnavailable):parse_snapshot(s,58961,"pro-loadouts")
        s["pro"]={"ammo":[{"type":"AP","count":"0"},{"type":"HE","count":"3"}],"equipment":[],"consumables":[],"specs":[]}
        self.assertEqual(parse_snapshot(s,58961,"pro-loadouts")["ammo"][0]["count"],0)
    def test_policy_cancel_and_denial(self):
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import QTimer
        from unittest.mock import patch
        from src.core.tomato_browser import PublicBrowser
        from urllib.robotparser import RobotFileParser
        import time
        app=QApplication.instance() or QApplication([])
        # Policy wait is cancellable even while the HTTP worker is blocked.
        browser=PublicBrowser();flag=[False]
        def slow(*a,**k):time.sleep(.4);raise OSError("offline")
        try:
            QTimer.singleShot(20,lambda:flag.__setitem__(0,True))
            with patch("src.core.tomato_browser.urlopen",side_effect=slow):
                with self.assertRaisesRegex(EvidenceUnavailable,"Cancelled"):
                    browser._check(tank_url(58961,"manticore","stats"),lambda:flag[0])
            from unittest.mock import MagicMock
            response=MagicMock();response.status=200;response.geturl.return_value="https://tomato.gg/robots.txt"
            response.read.return_value=b"User-agent: *\nAllow: /"
            manager=MagicMock();manager.__enter__.return_value=response
            with patch("src.core.tomato_browser.urlopen",return_value=manager):
                browser._check(tank_url(58961,"manticore","stats"),lambda:False)
            self.assertTrue(browser.robots.can_fetch("*",tank_url(58961,"manticore","stats")))
            browser.robots=RobotFileParser();browser.robots.parse(["User-agent: *","Disallow: /tanks/"])
            with self.assertRaisesRegex(EvidenceUnavailable,"policy does not allow"):
                browser._check(tank_url(58961,"manticore","stats"),lambda:False)
        finally:browser.close()
    def test_qt_dom(self):
        from PySide6.QtWidgets import QApplication
        from PySide6.QtWebEngineCore import QWebEnginePage
        from PySide6.QtCore import QEventLoop,QUrl,QTimer
        app=QApplication.instance() or QApplication([])
        page=QWebEnginePage();loop=QEventLoop();result=[]
        page.loadFinished.connect(lambda ok:page.runJavaScript(DOM_SCRIPT,lambda v:(result.append(v),loop.quit())))
        page.setHtml('<main><h1>Manticore</h1><button aria-pressed="true">EU</button><button role="tab" aria-selected="true">Stats</button><div><button role="radio" aria-checked="true">Recent 30 Days</button></div><div><span>52–56% players</span><div>−0.70%</div></div></main>',QUrl(tank_url(58961,"manticore","stats")))
        QTimer.singleShot(10000,loop.quit);loop.exec()
        self.assertTrue(result);self.assertEqual(parse_snapshot(result[0],58961,"stats")["differential_pp"],-.7)
if __name__=="__main__":unittest.main()

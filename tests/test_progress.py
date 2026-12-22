import copy, tempfile, unittest, logging
from types import SimpleNamespace
from src.core.progress import ProgressAdvice, current_tank, objective_text, brief_step, latest_objective
from src.core.progression import RouteEvidence
from src.core.affordability import AccountEvidence
from src.core.foundation import DEFAULTS
from src.core.accounts import Accounts
from src.core.database import Database
from src.core.connector import validate_domain
from test_progression import state_for
from test_accounts import A,B,report

PATCH="2.4.2.2"
def add(s,k,v,stamp=1):
    s["sections"][k]={"data":v,"synced_at":stamp}
    s["sections"]["sync_quality"]["data"]["sections"][k]={"status":"ok","sampled_at":stamp}
def fixture():
    s=state_for(2,[1],{1:1255})
    s["account_key"]=A
    s["progression"]["target"]["status"]="active"
    s["sections"]["resources"]["data"]["credits"]=1000
    add(s,"ownership",{"inventory_ids":[7]})
    modules={k:{"id":i} for i,k in enumerate(("chassis","engine","radio","fuelTank","turret","gun"),10)}
    row={"tank_id":1,"inventory_id":7,"modules":modules,"ammunition":[],"equipment":[],"consumables":[],"crew_slots":[]}
    add(s,"priority_configuration",{"1":row})
    first={"kind":"research","tank_id":1,"tank_name":"Current","item_id":2,"description":"Research target","xp_cost":3500,"combat_xp":1255,"free_xp":0,"remaining_xp":2245,"credit_cost":0,"cost":{},"wallet_buffer":600,"mandatory":True}
    s["progression"]["route"]=[first]
    s["progression"]["recommendations"]=[]
    return s,row,first

class ProgressTests(unittest.TestCase):
    def setUp(self):
        self.s,self.row,self.first=fixture()
        self.service=ProgressAdvice(SimpleNamespace(
            cache=SimpleNamespace(reference=SimpleNamespace(active={"game_version":PATCH}),get=lambda *a:{"name":"Current"}),
            supplies=lambda tid,sig,e,settings:([{"id":sig[-1]+100,"name":"Shell "+str(sig[-1]),"count":10,"category":"ammunition","base":{"credits":10},"shop":True}],600)))
    def test_objective_credit_xp_and_acquisition_progress(self):
        e=RouteEvidence(self.s,PATCH)
        text=objective_text(latest_objective(self.first,e,DEFAULTS))
        self.assertIn("Combat XP 1,255 / 3,500",text);self.assertIn("2,245 XP remaining",text)
        self.assertIn("3,500 XP",brief_step(self.first))
        add(self.s,"combat_xp",{"1":3500})
        self.assertIn("requirement met",objective_text(latest_objective(self.first,RouteEvidence(self.s,PATCH),DEFAULTS)))
        add(self.s,"research",{"unlocked_item_ids":[1,2],"initial_unlocks":[]})
        self.assertIn("Research detected",objective_text(latest_objective(self.first,RouteEvidence(self.s,PATCH),DEFAULTS)))
        purchase={**self.first,"kind":"purchase_tank","tank_id":2,"description":"Purchase target","credit_cost":800,"preparation_cost":100,"crew_source_tank_id":1}
        self.s["progression"]["route"]=[purchase]
        e=RouteEvidence(self.s,PATCH)
        self.assertEqual(current_tank(self.s,e),1)
        text=objective_text(latest_objective(purchase,e,DEFAULTS))
        self.assertIn("Spending credits 400 / 800",text);self.assertIn("Includes preparation: 100",text)
        self.assertIn("Cached objective",objective_text(purchase,cached=True))
    def test_supply_resolution_new_gun_perk_and_wallet(self):
        # Independent setup must not use the immediate objective's accumulated funds.
        self.first.update(kind="purchase_tank",tank_id=2,crew_source_tank_id=1,credit_cost=350)
        self.first["cost"]={"credits":350}
        perk={"kind":"perk","crew_id":6,"perk":"commander_recon","role":"commander","text":"Pilot — select Recon"}
        r=self.service.calculate(self.s,DEFAULTS,[perk,perk])
        self.assertEqual(len(r["recommendations"]),2)
        self.assertIn("not currently affordable",r["recommendations"][1]["text"])
        self.s["sections"]["resources"]["data"]["credits"]=1100
        r=self.service.calculate(self.s,DEFAULTS,[perk])
        self.assertIn("affordable after objective",r["recommendations"][1]["text"])
        self.assertEqual(r["crew_ids"],[6]);self.assertEqual(r["item_ids"],[115])
        self.row["ammunition"]=[{"id":115,"count":10}]
        self.assertEqual(self.service.calculate(self.s,DEFAULTS,[])["recommendations"],[])
        self.row["modules"]["gun"]["id"]=16
        r=self.service.calculate(self.s,DEFAULTS,[])
        self.assertEqual(r["item_ids"],[116]);self.assertIn("Shell 16",r["recommendations"][0]["text"])
        self.s["live"]=False
        self.assertEqual(self.service.calculate(self.s,DEFAULTS,[perk])["status"],"unavailable")
    def test_current_optional_upgrade_and_no_future_advice(self):
        self.first.update(kind="purchase_module",description="Purchase gun",item_id=21,mandatory=False,affordable=True,credit_cost=100,cost={"credits":100})
        r=self.service.calculate(self.s,DEFAULTS)
        self.assertTrue(any(a["kind"]=="upgrade" for a in r["recommendations"]))
        self.first["forecast"]=True
        self.assertFalse(any(a["kind"]=="upgrade" for a in self.service.calculate(self.s,DEFAULTS)["recommendations"]))
    def test_cached_equipment_delta_and_minimal_policy(self):
        self.service.route.cache.get=lambda *a:{"name":"Current","tier":6}
        gear={"id":900,"name":"Observed Optics","count":1,"category":"equipment","base":{"credits":100},"shop":True}
        ammo={"id":115,"name":"Shell","count":10,"category":"ammunition","base":{"credits":10},"shop":True}
        calls=[]
        def setup(tank,mode,settings,state,**kw):
            calls.append(kw)
            return {"items":[ammo,gear],"buffer":600,"priced":{"affordable":True,"quality":"estimate"},"recommendation_status":"evidence_available"}
        self.service.route.setup=SimpleNamespace(calculate=setup)
        r=self.service.calculate(self.s,DEFAULTS)
        self.assertTrue(any(x["kind"]=="equipment" and x["item_id"]==900 for x in r["recommendations"]))
        self.assertFalse(calls[0]["precious"]);self.assertEqual(calls[0]["allowed_signature"][-1],15)
        self.row["equipment"]=[{"id":900}]
        self.assertFalse(any(x["kind"]=="equipment" for x in self.service.calculate(self.s,DEFAULTS)["recommendations"]))
        n=len(calls)
        self.service.calculate(self.s,{**DEFAULTS,"spending":"Minimal"})
        self.assertEqual(len(calls),n)
        self.service.route.setup.calculate=lambda *a,**k: (_ for _ in ()).throw(ValueError("fixture failure"))
        degraded=self.service.calculate(self.s,DEFAULTS)
        self.assertEqual(degraded["status"],"partial")
        self.assertTrue(any(x["kind"]=="ammunition" for x in degraded["recommendations"]))
    def test_watched_stock_latest_and_validation(self):
        add(self.s,"depot",{"SHELL":{"115":10}})
        add(self.s,"priority_prices",{"115":{"intCD":115,"inventoryCount":0}},2)
        self.assertEqual(AccountEvidence(self.s,PATCH).depot("ammunition",115),0)
        self.s["sections"]["priority_prices"]["data"]["115"]["inventoryCount"]=None
        self.assertIsNone(AccountEvidence(self.s,PATCH).depot("ammunition",115))
        add(self.s,"depot",{"SHELL":{"115":2}},3)
        self.assertEqual(AccountEvidence(self.s,PATCH).depot("ammunition",115),2)
        with self.assertRaises(ValueError):validate_domain("priority_prices",{"115":{"intCD":115,"inventoryCount":-1}},PATCH,1)
    def test_advice_persistence_fence_and_dedup(self):
        with tempfile.TemporaryDirectory() as root:
            a=Accounts(Database(root),logging.getLogger("progress"))
            a.apply_report(report(A));t={"tank_id":2};route=[self.first]
            a.save_progression(A,t,route,[])
            rows=[{"key":"x","text":"Mount item"}]
            self.assertTrue(a.save_recommendations(A,t,route,rows))
            self.assertFalse(a.save_recommendations(A,t,route,rows))
            with self.assertRaises(ValueError):a.save_recommendations(A,t,[],[])
            a.apply_report(report(B,101))
            with self.assertRaises(ValueError):a.save_recommendations(A,t,route,[])
            a.apply_report(report(A,102))
            self.assertTrue(a.save_recommendations(A,t,route,[]))
            self.assertEqual(a.view()["progression"]["recommendations"],[])

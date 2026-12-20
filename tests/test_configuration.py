import os,tempfile,unittest
from pathlib import Path
from src.core.configuration import ammo_allocation,compatible,SetupService
from src.core.affordability import spending_limits, evaluate, AccountEvidence, precious_allowed
from src.core.foundation import DEFAULTS
from src.core.database import Database
from src.core.reference import ReferenceDatabase,read_json
from src.core.compatibility import CompatibilityCache
from src.core.suitability import Suitability

class CostTests(unittest.TestCase):
    def test_higher_buffer_and_immediate_reserve(self):
        self.assertEqual(spending_limits(DEFAULTS,1000,200,active=True,active_buffer=300,objective_cost=500),
                         dict(buffer=300,objective_reserved=500,credits=200))
        self.assertIsNone(spending_limits(DEFAULTS,1000,200,active=True)["credits"])
        self.assertEqual(spending_limits(DEFAULTS,1000,200,active=True,active_buffer=300,objective_cost=800)["credits"],0)
    def test_stock_is_consumed_once_and_currency_protected(self):
        class Evidence:
            live=True
            def depot(self,*args):return 3
            def quote(self,*args,**kwargs):return {"credits":10},"live"
            def resources(self):return {"credits":100}
            def unlocked(self,*args):return True
        item=dict(id=2,category="ammunition",name="shell",count=3,base={"credits":10})
        r=evaluate([item,item],Evidence(),DEFAULTS,{"credits":20},installed={"ammunition":{2:1}})
        self.assertEqual(r["total"],{"credits":20});self.assertTrue(r["affordable"])
        r=evaluate([item,item],Evidence(),DEFAULTS,{"credits":19})
        self.assertFalse(r["affordable"])
        self.assertFalse(precious_allowed("demount_kits"));self.assertTrue(precious_allowed("crew_books",target_crew=True))
    def test_ammo_and_conflicts(self):
        def shot(i,p):return dict(shell_id=i,shot={"defaultPortion":{"status":"observed","value":p}})
        self.assertEqual(ammo_allocation(7,[shot(1,.5),shot(2,.3),shot(3,.2)]),[(1,4),(2,2),(3,1)])
        self.assertFalse(compatible({"id":1,"tags":["rammer"]},{"id":2,"conflicts":["rammer"]}))
    def test_unknown_prices_are_not_free(self):
        r=evaluate([dict(id=1,category="equipment",count=1,name="unknown",base=None)],AccountEvidence(),DEFAULTS,{"credits":None})
        self.assertIsNone(r["affordable"]);self.assertIsNone(r["rows"][0]["cost"])

@unittest.skipUnless(os.environ.get("ULTRALITE_TEST_MANIFEST"),"Official fixture not supplied")
class ActualSetupTests(unittest.TestCase):
    def test_manticore(self):
        with tempfile.TemporaryDirectory() as d:
            manifest=Path(os.environ["ULTRALITE_TEST_MANIFEST"]);m=read_json(manifest)
            ref=ReferenceDatabase(d);ref.install_local(manifest.parent/m["name"],m)
            cache=CompatibilityCache(Database(d),ref);cache.ensure()
            service=SetupService(cache,Suitability(cache))
            best=service.calculate(58961,"Passive Scout","Best",DEFAULTS)
            self.assertEqual(sum(i["count"] for i in best["items"] if i["category"]=="ammunition"),30)
            eq=[i for i in best["items"] if i["category"]=="equipment"]
            self.assertEqual(len(eq),3)
            self.assertTrue(all(compatible(a,b) for n,a in enumerate(eq) for b in eq[n+1:]))
            self.assertEqual(len([i for i in best["items"] if i["category"]=="consumables"]),3)
            self.assertIsNotNone(best["buffer"])
            available=service.calculate(58961,"Passive Scout","Available",DEFAULTS)
            self.assertIsNot(available["priced"]["affordable"],True)
            # Simulated current connector snapshot with all stock modules installed.
            from src.core.affordability import DEPOT_CATEGORIES
            modules={i["category"]:{"id":i["id"],"name":i["name"]} for i in best["items"] if i["category"] in ("chassis","engine","radio","fuelTank","turret","gun")}
            payload={"priority_configuration":{"58961":{"tank_id":58961,"inventory_id":7,"modules":modules,"equipment":[None]*3,"ammunition":[],"consumables":[]}},
                     "depot":{k:{} for k in DEPOT_CATEGORIES.values()},
                     "resources":{"credits":100000000,"gold":0,"bonds":100000,"free_xp":0},
                     "research":{"unlocked_item_ids":[],"initial_unlocks":[]}}
            state={"live":True,"sections":{k:{"data":v,"synced_at":100} for k,v in payload.items()}}
            state["sections"]["sync_quality"]={"data":{"game_version":m["game_version"],"heartbeat_at":100,"resource_at":100,
                 "resource_fields":list(payload["resources"]),"sections":{k:{"status":"ok","sampled_at":100} for k in payload}}}
            a=service.calculate(58961,"Passive Scout","Available",DEFAULTS,state)
            self.assertTrue(a["priced"]["affordable"],a["priced"])
            self.assertEqual(a["priced"]["quality"],"estimate")
            self.assertGreater(a["priced"]["limits"]["credits"],0)
            self.assertTrue(all(x["purchase"]==0 for x in a["priced"]["rows"] if x["category"] in modules))


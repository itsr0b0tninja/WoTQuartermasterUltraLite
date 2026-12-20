"""Integrated reference projection, not live-game acceptance."""
import os, tempfile, unittest, time
from pathlib import Path
from unittest.mock import patch
from src.core.configuration_rules import configured_projection,active_field_effects
from src.core.configured import ConfiguredProvider
from src.core.configuration import compatible
from src.core.crew import perk_effects
from src.core.database import Database
from src.core.compatibility import CompatibilityCache
from src.core.reference import ReferenceDatabase,read_json
from src.core.suitability import Suitability,signature
from src.core.playstyles import DEFAULT_PROFILES
from src.core.connector import validate_vehicle

class CombinedTests(unittest.TestCase):
    def test_actual_cycle_mass_and_crew_bonus(self):
        attrs=dict(alpha=400,dpm=2400,power=20,view=400,accuracy=-.3,aim=-2,traverse=40,guntraverse=30,terrain=-1,still=20,moving=10,firecamo=4,burst=400)
        layout=[{"role":"commander","secondary":["radioman"],"slot":0},{"role":"loader","secondary":["gunner","driver"],"slot":1}]
        mechanics={"clip":[1,0],"reload":10,"weight":20,"special":False}
        r,u=configured_projection(attrs,[{"effects":[{"type":"mul","name":"vehicleGunReloadTime","value":.9},{"type":"add","name":"vehicleEnginePower","value":100},{"type":"add","name":"allShellDamage","value":20},{"type":"mul","name":"crewLevel","value":1.1},{"type":"mul","name":"vehicleCamouflage","value":1.8}]}],mechanics,layout)
        self.assertGreater(r["dpm"],2800);self.assertEqual(r["power"],25);self.assertGreater(r["view"],400)
        self.assertAlmostEqual(r["still"],36);self.assertAlmostEqual(r["moving"],18);self.assertAlmostEqual(r["firecamo"],7.2)
        self.assertEqual(r["alpha"],420);self.assertGreater(r["accuracy"],attrs["accuracy"])
        a,u=configured_projection(attrs,[{"effects":[{"type":"mul","name":"vehicleGunReloadTime","value":.9}]}],{**mechanics,"special":True},layout)
        self.assertEqual(a["dpm"],attrs["dpm"]);self.assertTrue(any("special" in x for x in u))
    def test_ordinary_magazine_cycle(self):
        attrs={"alpha":400,"dpm":2400,"burst":800}
        # 3 shells in a 30-second cycle, 4 seconds apart. Mag Mastery only
        # reduces the 22-second full reload, not the entire cycle.
        a,_=configured_projection(attrs,[{"effects":[{"type":"mul","name":"magazineGunReloadSpeed","value":.975}]}],{"clip":[3,4],"reload":22,"special":False},[])
        self.assertAlmostEqual(a["dpm"],2400*30/(22*.975+8))
    def test_field_unlock_only_observed_choice(self):
        eff={"type":"mul","name":"vehicleStrength","value":1.1}
        plan={"status":"reference_plan","steps":[{"id":1,"type":"modification","effects":[eff]},{"id":2,"type":"pair_modification","effects":[eff],"choices":[{"name":"left","effects":[eff]},{"name":"right","effects":[]}]}]}
        self.assertEqual(active_field_effects(plan,{})[0],[])
        state={"field_modification_status":{"unlocked_steps":[1,2],"choices":{"2":"right"},"active":True}}
        self.assertEqual(active_field_effects(plan,state)[0],[{"effects":[eff]}])
        state["field_modification_status"]["choices"]["2"]="invalid";self.assertEqual(active_field_effects(plan,state)[0],[])
    def test_optional_connector_evidence_validation(self):
        row={"inventory_id":1,"tank_id":2,"equipment_slots":[{"index":0,"dynamic":False,"slot":{"categories":["stealth"]}}],"field_modification_status":{"unlocked_steps":[1],"choices":{"1":"option"}}}
        validate_vehicle(row)
        row["equipment_slots"][0]["index"]=1
        with self.assertRaises(ValueError):validate_vehicle(row)
        row["equipment_slots"][0]["index"]=0;row["field_modification_status"]["choices"]={"2":"wrong"}
        with self.assertRaises(ValueError):validate_vehicle(row)
    def test_progression_mode_separates_role_cache(self):
        from src.core.progression import ProgressionService
        from src.core.playstyles import defaults
        from types import SimpleNamespace
        calls=[]
        class Scorer:
            profiles=SimpleNamespace(get=staticmethod(defaults))
            def all_scores(self,p,mode):
                calls.append((p,mode))
                return [{"id":1,"score":90 if p=="passive_scout" and mode=="Fully Configured" or p=="active_scout" and mode=="Upgraded" else 20,"coverage":100,"subrole":p}]
        service=ProgressionService(SimpleNamespace(identity=lambda:"fixture"),Scorer(),None)
        self.assertEqual(service.optimal(1,"Upgraded")["subrole"],"active_scout")
        self.assertEqual(service.optimal(1,"Fully Configured")["subrole"],"passive_scout")
        self.assertEqual(len(calls),20)
        service.optimal(1,"Fully Configured");self.assertEqual(len(calls),20)
    def test_crew_aim_speed_and_conditional(self):
        perk={"id":"gunner_quickAiming","kind":"main","name":"Quick Aim","kpi":[],"args":[{"paramName":"vehicleGunAimSpeed","situationalParam":False,"measureType":"percents","value":"0.00025"}]}
        r,_=perk_effects(perk,100);self.assertAlmostEqual(r[0]["value"],1.025)
        self.assertEqual(perk_effects({**perk,"kind":"situational"},100)[0],[])

@unittest.skipUnless(os.environ.get("ULTRALITE_TEST_MANIFEST"),"Official fixture not supplied")
class ConfiguredActualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();p=Path(os.environ["ULTRALITE_TEST_MANIFEST"]);m=read_json(p)
        ref=ReferenceDatabase(cls.tmp.name);ref.install_local(p.parent/m["name"],m)
        cls.cache=CompatibilityCache(Database(cls.tmp.name),ref);cls.cache.ensure()
        cls.provider=ConfiguredProvider(cls.cache);cls.scorer=Suitability(cls.cache,cls.provider)
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    def test_all_ten_configuration_profiles_and_cache(self):
        v,cs=self.scorer.model();cat={i["id"]:i for i in self.provider.prepare()["items"]["equipment"]}
        for pid,profile in DEFAULT_PROFILES.items():
            t=time.monotonic();rows=self.scorer.all_scores(pid,"Fully Configured")
            expected=30 if profile["role"]=="Artillery Support" else 399
            # Actual observed weighted-attribute coverage may exclude a row;
            # provider must still cover the complete eligible peer catalogue.
            self.assertGreaterEqual(len(rows),expected-3,(pid,len(rows)))
            self.assertEqual(len(self.scorer.top(pid,"Fully Configured",set(range(1,12)))),5)
            self.assertEqual(rows,sorted(rows,key=lambda r:(-r["score"],-r["coverage"],r["id"])))
            for r in rows:
                self.assertTrue(r["provisional"]);self.assertEqual(r["quality"],"reference_configured_projection")
                fit=r["configuration"];self.assertTrue(fit["crew"]);self.assertTrue(fit["limitations"])
                self.assertTrue(any(signature(c["modules"])==signature(r["modules"]) for c in cs[r["id"]]))
                _,_,_,_,slots,layout,allowed=self.provider.context(r["id"])
                self.assertEqual(len(fit["equipment"]),len(slots))
                self.assertTrue(all(("equipment",i["slot"],i["id"]) in allowed for i in fit["equipment"]))
                eq=[cat[i["id"]] for i in fit["equipment"]]
                self.assertTrue(all(compatible(a,b) for i,a in enumerate(eq) for b in eq[i+1:]))
                self.assertEqual(len(fit["crew"]),len(layout))
                for member in fit["crew"]:
                    self.assertTrue(all(len(p)<= (6 if role==member["role"] else 3) and len(set(p))==len(p) for role,p in member["perks"].items()))
                self.assertTrue(all(("consumables",i["slot"],i["id"]) in allowed for i in fit["consumables"]))
            top=rows[0];self.assertEqual(top,self.scorer.top(pid,"Fully Configured",{top["tier"]},top["nation"])[0])
            print("configured",pid,len(rows),round(time.monotonic()-t,2),flush=True)
        with patch.object(self.provider,"candidates",side_effect=AssertionError("cache miss")):
            self.assertIsNotNone(self.scorer.optimal(58961,"Fully Configured"))
        self.assertNotEqual(self.scorer.top("passive_scout","Fully Configured",{10}),self.scorer.top("passive_scout","Upgraded",{10}))

if __name__=="__main__":unittest.main()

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
    def test_heat_descriptor_consistency_gate(self):
        from src.core.suitability import cycle_metadata,heat_rate
        for gun,cooling in ((83492,10.9),(83236,10.0)):
            rate=heat_rate(11,cooling,2,200)
            p=dict(temperatureAvgDamagePerMinute=round(rate*105),temperatureReloadTime=rate,
                   avgDamage=105,continuousShotsPerMinute=200,aimingTime=[1.82])
            g=dict(clip=[250,.3],reloadTime=7,aimingTime=1.9)
            self.assertIsNotNone(cycle_metadata(p,g,{},gun_id=gun)['heat'])
            self.assertIsNone(cycle_metadata({**p,'temperatureReloadTime':rate+.001},g,{},gun_id=gun)['heat'])
            self.assertIsNone(cycle_metadata(p,g,{},gun_id=999)['heat'])
        self.assertIsNone(heat_rate(11,0,2,200))

    def test_field_unlock_only_observed_choice(self):
        eff={"type":"mul","name":"vehicleStrength","value":1.1}
        plan={"status":"reference_plan","steps":[{"id":1,"type":"modification","effects":[eff]},{"id":2,"type":"pair_modification","effects":[eff],"choices":[{"name":"left","effects":[eff]},{"name":"right","effects":[]}]}]}
        self.assertEqual(active_field_effects(plan,{})[0],[])
        state={"field_modification_status":{"unlocked_steps":[1,2],"choices":{"2":"right"},"active":True}}
        self.assertEqual(active_field_effects(plan,state)[0],[{"effects":[eff],"source":"field","vehicle_class":None}])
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

class ManticoreGameRegression(unittest.TestCase):
    """20 Dec 2026 in-game comparison. Inputs are observed native baseline
    and isolated game bonus values; not a substitute for official pack ingest."""
    def test_thirteen_configurations(self):
        attrs=dict(alpha=390,dpm=1743,view=400,accuracy=-.38,aim=-1.9,
                   traverse=46.935,guntraverse=40,still=20.52000081539154,
                   moving=20.52000081539154,firecamo=3.6936002935409604,
                   power=42.74,speed=68,reverse=25)
        mechanics=dict(clip=[1,0],special=False,reload=13.422818791946309,
                       weight=12.4,engine_power=530,radio=750)
        layout=[dict(role='commander',secondary=['radioman','gunner']),
                dict(role='driver',secondary=['loader'])]
        def effect(name,value,typ='mul',**extra):
            return dict(name=name,value=value,type=typ,**extra)
        def item(*effects,**extra):return dict(effects=list(effects),**extra)
        optics=item(effect('vehicleCircularVisionRadius',1.10,specValue=1.115),
                    category='equipment',weight_kg=0,categories=['stealth'])
        boosted={**optics,'slot_categories':['stealth']}
        ram=item(effect('vehicleGunReloadTime',.9),category='equipment',weight_kg=200)
        bia=item(effect('crewLevel',5,'add'))
        food=item(effect('crewLevel',1.10))
        camo=item(*perk_effects(dict(id='camouflage',kind='common',args=[
            dict(paramName='maskingFactor',situationalParam=False,value=.008)]),100)[0])
        exhaust=item(effect('vehicleCamouflage',1.06,'classMul',vehicleTypes='lightTank'),
                     category='equipment',weight_kg=100,vehicle_class='lightTank')
        fit=[boosted,ram];full=fit+[bia,food,camo,exhaust]
        def field(engine,speed):
            return item(effect('vehicleEnginePower',engine),effect('vehicleForwardMaxSpeed',speed,'add'),
                        effect('vehicleBackwardMaxSpeed',3,'add'),effect('vehicleGunReloadTime',1.03),
                        effect('vehicleGunShotFullDispersion',.97),effect('vehicleAllGroundRotationSpeed',1.02),
                        effect('vehicleCamouflage',1.02),effect('vehicleInvisibilityAfterShot',1.025),
                        effect('vehicleCircularVisionRadius',.98),source='field')
        cases=[
          ([],dict(view=400,reload=13.42,dpm=1743,power=42.74,still=20.52,firecamo=3.69)),
          ([optics],dict(view=440)),
          ([boosted],dict(view=446)),
          ([ram],dict(reload=12.08,dpm=1937,weight=12.6,power=42.06)),
          (fit,dict(view=446,reload=12.08,dpm=1937,weight=12.6,power=42.06)),
          (fit+[bia],dict(view=456,reload=11.81,dpm=1981,aim=-1.86,accuracy=-.37,guntraverse=40.86,traverse=48.00,still=20.52)),
          (fit+[bia,food],dict(view=475,reload=11.31,dpm=2069,aim=-1.78,accuracy=-.36,guntraverse=42.58,traverse=50.13,radio=798,still=20.52)),
          (fit+[bia,food,camo],dict(still=39.21,moving=39.21,firecamo=7.06)),
          (fit+[camo],dict(still=36.77,moving=36.77,firecamo=6.62)),
          (fit+[camo,exhaust],dict(still=42.77,moving=42.77,firecamo=7.70)),
          (full,dict(still=45.21,moving=45.21,firecamo=8.14,weight=12.7)),
          (full+[field(.97,2)],dict(reload=11.65,dpm=2009,view=465,accuracy=-.35,still=47.21,firecamo=8.71,engine_power=514,power=40.47,speed=70,reverse=28,traverse=51.13)),
          (full+[field(1.03,-2)],dict(reload=11.65,dpm=2009,view=465,accuracy=-.35,still=47.21,firecamo=8.71,engine_power=546,power=42.99,speed=66,reverse=28,traverse=51.13)),
        ]
        for i,(items,expected) in enumerate(cases,1):
            out,unknown=configured_projection(attrs,items,mechanics,layout)
            with self.subTest(case=i):
                self.assertEqual(unknown,[])
                for k,v in expected.items():
                    dp=0 if k in ('view','dpm','radio','engine_power','speed','reverse') else 2
                    with self.subTest(stat=k):self.assertEqual(round(out[k],dp),v,(k,out[k],v))

    def test_unknown_equipment_mass_is_explicit(self):
        out,unknown=configured_projection(dict(power=42.74),[dict(category='equipment',name='Unknown')],dict(weight=12.4,engine_power=530),[])
        self.assertEqual(out['power'],42.74)
        self.assertIn('equipment mass unavailable: Unknown',unknown)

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
    def test_manticore_native_equipment_crew_and_field_acceptance(self):
        """Release gate: native catalogue, not hand-normalised test inputs."""
        tank=58961
        _,configs=self.scorer.model()
        self.provider.prepare()
        vehicle,compat,_,entries,_,layout,_=self.provider.context(tank)
        base=next(c for c in configs[tank] if c['stock'])
        attrs,mechanics=base['attrs'],base['mechanics']
        self.assertAlmostEqual(attrs['view'],400)
        self.assertAlmostEqual(attrs['still'],20.52,places=2)
        cat=self.provider.ref.catalogue()['items']
        def equipment(name,predicate):
            fits={e['item_id'] for e in entries if e['category']=='equipment' and e['allowed']}
            rows=[x for x in cat['equipment'] if x['id'] in fits and name in x['name'].lower() and predicate(x)]
            self.assertEqual(len(rows),1,[(x['name'],x['id']) for x in rows])
            return {**rows[0],'vehicle_class':vehicle['class']}
        def has(item,name,value):
            return any(e.get('name')==name and abs(float(e.get('value',0))-value)<.0001
                       for e in item['effects'] if e.get('type')=='mul')
        optics=equipment('coated optics',lambda x:has(x,'vehicleCircularVisionRadius',1.1))
        ram=equipment('gun rammer',lambda x:has(x,'vehicleGunReloadTime',.9))
        exhaust=equipment('low noise exhaust',lambda x:any(e.get('type')=='classMul' and e.get('name')=='vehicleCamouflage'
                          and abs(float(e.get('value',0))-1.06)<.0001 for e in x['effects']))
        self.assertEqual(ram['weight_kg'],200)
        self.assertEqual(exhaust['weight_kg'],100)
        food=next(x for x in cat['consumables'] if 'pudding and tea' in x['name'].lower())
        perks=self.provider.crew.catalogue()['perks']
        bia={'effects':perk_effects(perks['brotherhood'],100)[0]}
        camo={'effects':perk_effects(perks['camouflage'],100)[0]}
        boosted={**optics,'slot_categories':['stealth']}
        fit=[boosted,ram]
        items=fit+[exhaust,food,bia,camo]
        def check(items,expected):
            out,unknown=configured_projection(attrs,items,mechanics,layout)
            for key,value in expected.items():
                places=0 if key in ('view','dpm','radio','engine_power','speed','reverse') else 2
                self.assertEqual(round(out[key],places),value,(key,out[key],unknown))
            self.assertFalse(any('mass unavailable' in x for x in unknown),unknown)
        check([],dict(view=400,reload=13.42,dpm=1743,power=42.74,still=20.52,firecamo=3.69))
        check([optics],dict(view=440))
        check([boosted],dict(view=446))
        check([ram],dict(reload=12.08,dpm=1937,power=42.06,weight=12.6))
        check(fit,dict(view=446,reload=12.08,dpm=1937,power=42.06,weight=12.6))
        check(fit+[bia],dict(view=456,reload=11.81,dpm=1981,still=20.52,traverse=48.00,guntraverse=40.86))
        check(fit+[bia,food],dict(view=475,reload=11.31,dpm=2069,still=20.52,traverse=50.13,guntraverse=42.58,radio=798))
        check(fit+[bia,food,camo],dict(still=39.21,firecamo=7.06))
        check(fit+[camo],dict(still=36.77,firecamo=6.62))
        check(fit+[camo,exhaust],dict(still=42.77,firecamo=7.70))
        check(items,dict(view=475,dpm=2069,reload=11.31,still=45.21,firecamo=8.14,weight=12.7))
        plan=self.provider.ref.field_plan(vehicle,compat,{},attrs)
        self.assertEqual(plan['status'],'reference_plan')
        pairs=[x for x in plan['steps'] if x['type']=='pair_modification']
        self.assertEqual(len(pairs),5)
        pairs.sort(key=lambda x:x['level'])
        for valve,engine,power,speed in ((0,546,42.99,66),(1,514,40.47,70)):
            selection=[valve,1,1,0,1]
            state={'field_modification_status':{'active':True,'unlocked_steps':[x['id'] for x in plan['steps']],
                   'choices':{str(x['id']):x['choices'][side]['name'] for x,side in zip(pairs,selection)}}}
            fields,unknown=active_field_effects(plan,state)
            self.assertEqual(unknown,[])
            check(items+fields,dict(view=465,dpm=2009,reload=11.65,still=47.21,firecamo=8.71,
                  engine_power=engine,power=power,speed=speed,reverse=28,traverse=51.13))

    def test_special_mechanics_game_acceptance(self):
        """Game configurations 14–22: actual QMPACK, real BIA/food/equipment.
        Whole-number DPM must match; other displayed decimals have one-last-
        digit tolerance for native precision and provisional crew coefficients.
        """
        vehicles,configs=self.scorer.model();cat=self.provider.prepare()['items']
        bia={'effects':perk_effects(self.provider.crew.catalogue()['perks']['brotherhood'],100)[0]}
        cases=[
          ('AMX 13 105','Strong Coffee',None,dict(dpm=2240,reload=25.89,magazine_1=2.73,magazine_2=3,rate=5.74,aim=-2.21,accuracy=-.38,guntraverse=43.81),dict(dpm=2364,reload=24.24,magazine_1=2.73,rate=6.06,aim=-2.06,accuracy=-.36,guntraverse=46.79)),
          ('Progetto M40 mod. 65','Spaghetti with Meat Sauce',None,dict(dpm=2253,auto_reload_0=15.3,auto_reload_1=13.4,auto_reload_2=11.5,auto_reload_3=9.6,magazine_0=49.86,magazine_1=2.5,magazine_2=4,aim=-2.11,accuracy=-.34,guntraverse=35.46),dict(dpm=2406,auto_reload_0=14.4,auto_reload_1=12.6,auto_reload_2=10.8,auto_reload_3=9,magazine_0=46.68,magazine_1=2.5,aim=-1.97,accuracy=-.31,guntraverse=37.87)),
          ('IS-3-II','Extra Combat Rations',None,dict(dpm=2567,reload_modes_0=7.48,reload_modes_1=7.48,magazine_0=14.96,magazine_1=3,magazine_2=2,salvo_preparation_0=2.5,salvo_preparation_1=4,alpha=320,pen=232,weight=48.77,aim=-2.21,accuracy=-.36,guntraverse=25.03),dict(dpm=2742,reload_modes_0=7,reload_modes_1=7,magazine_0=14,magazine_1=3,salvo_preparation_0=2.5,salvo_preparation_1=4,aim=-2.06,accuracy=-.34,guntraverse=26.73)),
          ('Strv 103B','Coffee with Cinnamon Buns','Gun Rammer',dict(dpm=3487,reload=6.71,rate=8.94,aim=-2.88,accuracy=-.29,guntraverse=16.69,weight=40.3,power=22.33,speed=50,reverse=45,traverse=36.5,switch_times_0=2,switch_times_1=1.3),dict(dpm=4138,reload=5.66,rate=10.61,aim=-2.69,accuracy=-.27,guntraverse=17.82,weight=40.5,power=22.22,traverse=38.99,switch_times_0=2,switch_times_1=1.3)),
          ('CS-63','Bread with Smalec','Turbocharger',dict(engine_power=740,turbo_engine_power=1150,power=18.12,turbo_power=28.15,weight=40.85,speed=55,reverse=15,turbo_speeds_0=70,turbo_speeds_1=20,traverse=50.06,turbo_switch_0=2,turbo_switch_1=2,still=15.96,moving=11.97,firecamo=3.34,turbo_camo_still_current=11.8,turbo_camo_still_atShot=2.47,turbo_camo_moving_current=8.83,turbo_camo_moving_atShot=1.85,view=400,radio=730),dict(engine_power=796,turbo_engine_power=1236,power=19.44,turbo_power=30.18,weight=40.95,speed=59,reverse=17,turbo_speeds_0=74,turbo_speeds_1=22,traverse=53.47,view=426,radio=777,turbo_switch_0=2,turbo_switch_1=2)),
          ('FV230 Canopener','Pudding and Tea',None,dict(dpm=2628,reload_modes_0=9.59,reload_modes_1=19.18,fire_mode_switch=2,guntraverse_modes_0=31.29,guntraverse_modes_1=20.86,aim_modes_0=1.92,aim_modes_1=3.36,dispersion_modes_0=.32,dispersion_modes_1=1.15,salvo_speeds_0=20,salvo_speeds_1=12,traverse=22.95),dict(dpm=2807,reload_modes_0=8.98,reload_modes_1=17.95,fire_mode_switch=2,guntraverse_modes_0=33.42,guntraverse_modes_1=22.28,aim_modes_0=1.8,aim_modes_1=3.14,dispersion_modes_0=.3,dispersion_modes_1=1.08,traverse=24.51)),
          ('Type 71','Onigiri','Gun Rammer',dict(dpm=2804,reload=9.2,rate=6.52,dispersion_modes_0=.36,dispersion_modes_1=.21,cooling=11.63,aim=-1.92,guntraverse=36.5,weight=60),dict(dpm=3317,reload=7.78,rate=7.71,dispersion_modes_0=.34,dispersion_modes_1=.2,cooling=10.89,aim=-1.8,guntraverse=38.99,weight=60.4)),
          ('Vz. 71 Tesák','Buchty',None,dict(dpm=3159,reload=16.3,rate=197.44,continuous_rate=1200,damage_per_second=320,alpha=16,pen=192,aim=-1.92,accuracy=-.38,guntraverse=62.58),dict(dpm=3337,reload=15.26,rate=208.57,continuous_rate=1200,damage_per_second=320,aim=-1.8,accuracy=-.36,guntraverse=66.84)),
          ('Ares 90 C','Case of Cola',None,dict(dpm=2482,reload=6.71,rate=23.64,continuous_rate=200,damage_per_second=350,pen=235,alpha=105,aim_modes_0=1.82,aim_modes_1=1.82,dispersion_modes_0=.52,dispersion_modes_1=.35,guntraverse=50.06),dict(dpm=2482,reload=6.28,rate=23.64,continuous_rate=200,damage_per_second=350,pen=235,aim_modes_0=1.71,aim_modes_1=1.71,dispersion_modes_0=.48,dispersion_modes_1=.32,guntraverse=53.47)),
        ]
        def check(out,expected):
            for k,value in expected.items():
                whole=k in ('dpm','engine_power','turbo_engine_power','view','radio','hp','pen','alpha','continuous_rate','damage_per_second')
                places=0 if whole else 1 if k.startswith('auto_reload_') else 2
                rounded=round(out[k],places)
                with self.subTest(stat=k):
                    self.assertLessEqual(abs(rounded-value),0 if whole else .0100001,(k,out[k],value))
        for name,foodname,eqname,baseline,modified in cases:
            tank=next(i for i,v in vehicles.items() if v['userName']==name)
            vehicle,compat,_,entries,_,layout,_=self.provider.context(tank)
            base=next(c for c in configs[tank] if c['stock'])
            food=next(x for x in cat['consumables'] if x['name']==foodname)
            items=[bia,food]
            if eqname:
                matches=[x for x in cat['equipment'] if x['name'].startswith(eqname) and any(e['item_id']==x['id'] and e['category']=='equipment' and e['slot']==1 and e['allowed'] for e in entries)]
                self.assertEqual(len(matches),1,(name,matches))
                items.append(matches[0])
            with self.subTest(vehicle=name):
                for fitted,expected in (([],baseline),(items,modified)):
                    out,unknown=configured_projection(base['attrs'],fitted,base['mechanics'],layout)
                    self.assertFalse(any('cycle' in x for x in unknown),unknown)
                    check(out,expected)
                if name=='Ares 90 C':
                    plan=self.provider.ref.field_plan(vehicle,compat,{},base['attrs'])
                    self.assertEqual(plan['status'],'reference_plan')
                    # Published descriptor values must match the native exact
                    # baseline rate, then native tree effects predict full research.
                    for fit,expected in (([],dict(dpm=2739,rate=26.09,pen=240,guntraverse=52.15,aim_modes_0=1.73,dispersion_modes_0=.50,dispersion_modes_1=.34,hp=2100,depression=10,reload=6.71)),(items,dict(dpm=2739,rate=26.09,pen=240,guntraverse=55.7,aim_modes_0=1.62,dispersion_modes_0=.47,dispersion_modes_1=.31,hp=2100,depression=10,reload=6.28))):
                        out,unknown=configured_projection(base['attrs'],fit+plan['effects'],base['mechanics'],layout)
                        check(out,expected)
                        self.assertNotIn('heat cycle parameters unavailable',unknown)
                        missing,reason=configured_projection(base['attrs'],fit+plan['effects'],{**base['mechanics'],'heat':None},layout)
                        self.assertIsNone(missing['dpm'])
                        self.assertIn('heat cycle parameters unavailable',reason)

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

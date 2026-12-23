import os,tempfile,unittest
from pathlib import Path
from src.core.configuration import ammo_allocation,compatible,SetupService
from src.core.configuration_rules import FieldTrees,project,kpis,vehicle_filter,field_budget
from src.core.affordability import spending_limits, evaluate, AccountEvidence, precious_allowed
from src.core.foundation import DEFAULTS
from src.core.database import Database
from src.core.reference import ReferenceDatabase,read_json
from src.core.compatibility import CompatibilityCache
from src.core.crew import crew_projection,merged_members,training_budget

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
    def test_class_specific_camo_and_combined_ordinary_effects(self):
        item={"vehicle_class":"lightTank","effects":[{"type":"classMul","name":"vehicleCamouflage","value":"1.06","vehicleTypes":"lightTank mediumTank"},
                 {"type":"classMul","name":"vehicleCamouflage","value":"1.03","vehicleTypes":"SPG"}]}
        a,u=project({"still":15.96,"moving":11.97,"firecamo":3.79848,"hp":100},[item])
        self.assertAlmostEqual(a["still"],21.96);self.assertAlmostEqual(a["moving"],17.97)
        self.assertAlmostEqual(a["firecamo"],5.22648)
        a,u=project({"hp":100},[{"effects":[{"name":"vehicleStrength","type":"mul","value":1.1}]},{"effects":[{"name":"vehicleStrength","type":"mul","value":1.2}]}])
        self.assertAlmostEqual(a["hp"],132)
    def test_upgrade_consumes_predecessor_and_raw_currency_once(self):
        class E:
            live=True
            def depot(self,cat,mid):return 1 if mid==10 else 0
            def quote(self,*a,**k):return None,"unavailable"
            def resources(self):return {}
            def section(self,name):return {"equipCoin":400}
            def unlocked(self,*a):return True
        item={"id":11,"category":"equipment","name":"upgraded","count":1,"shop":False,
              "upgrade_sources":[{"id":10,"name":"base","cost":{"equipCoin":400}}]}
        r=evaluate([item],E(),DEFAULTS,{"credits":0})
        self.assertTrue(r["affordable"]);self.assertEqual(r["total"],{"equipCoin":400})
        r=evaluate([item,item],E(),DEFAULTS,{"credits":0})
        self.assertFalse(r["affordable"])
    def test_field_budget_existing_state_and_conservative_forecast(self):
        choice={"name":"option A","cost":{"credits":20}}
        plan={"status":"reference_plan","root":1,"steps":[
            {"id":1,"name":"first","unlocks":[2],"cost":{"xp":50}},
            {"id":2,"name":"second","unlocks":[],"cost":{"xp":60},"choice":choice,"choices":[choice]}]}
        state={"inventory_id":7,"elite":True}
        r=field_budget(plan,state,100,100,10,70)
        self.assertEqual(r["status"],"from_zero_forecast")
        self.assertEqual((r["credits"],r["combat_xp"],r["free_xp"]),(20,100,10))
        state["field_modification_status"]={"unlocked_steps":[1,2],"choices":{"2":"option A"}}
        r=field_budget(plan,state,100,0,0)
        self.assertEqual(r["status"],"known_state");self.assertEqual(r["steps"],[])
        state["field_modification_status"]["choices"]["2"]="invalid"
        self.assertEqual(field_budget(plan,state,100,100,10)["status"],"from_zero_forecast")
    def test_training_forecast_joint_budget(self):
        plan={"members":[{"slot":i,"name":str(i),"origin":"transfer","retrain":True,"member_id":i+1,"native_vehicle_id":1,
              "training_options":[{"credits":0,"gold":0,"role_level":50,"quality":"reference"},{"credits":20000,"gold":0,"role_level":75,"quality":"reference"}]} for i in range(2)]}
        r=training_budget(plan,{"limits":{"credits":25000},"total":{"credits":5000}},AccountEvidence(),DEFAULTS)
        self.assertEqual(r["total"],{"credits":20000})
        self.assertEqual([x["quote"]["credits"] for x in r["rows"]],[20000,0])
    def test_unknown_prices_are_not_free(self):
        r=evaluate([dict(id=1,category="equipment",count=1,name="unknown",base=None)],AccountEvidence(),DEFAULTS,{"credits":None})
        self.assertIsNone(r["affordable"]);self.assertIsNone(r["rows"][0]["cost"])

@unittest.skipUnless(os.environ.get("ULTRALITE_TEST_MANIFEST"),"Official fixture not supplied")
class ActualSetupTests(unittest.TestCase):
    def test_tornrigg_public_replay(self):
        from src.core.statistics_cache import StatisticsCache
        from src.core.loadout_selection import family
        # Observed EU Equipment (In-game), 23 Dec 2026, 5,413 players,
        # 18,555 battles. Exact rendered image identifiers, not invented rows.
        captured=[
            (["aimingStabilizer","improvedVentilation","rammer"],27.94,1.06,5185),
            (["aimingStabilizer","rammer","turbocharger"],7.51,-1.52,1393),
            (["improvedVentilation","rammer","turbocharger"],4.22,-.13,783),
            (["improvedSights","improvedVentilation","rammer"],3.13,-2.29,581),
            (["coatedOptics","improvedVentilation","rammer"],2.73,-.19,506),
            (["aimingStabilizer","modernizedTurbochargerRotationMechanism","rammer"],2.72,-.27,505),
            (["improvedVentilation","modernizedTurbochargerRotationMechanism","rammer"],2.55,-1.56,473),
            (["improvedVentilation","modernizedImprovedSightsEnhancedAimDrives","rammer"],1.77,1.09,328),
            (["enhancedAimDrives","improvedVentilation","rammer"],1.66,-4.37,308),
        ]
        with tempfile.TemporaryDirectory() as d:
            manifest=Path(os.environ["ULTRALITE_TEST_MANIFEST"]);m=read_json(manifest)
            ref=ReferenceDatabase(d);ref.install_local(manifest.parent/m["name"],m)
            cache=CompatibilityCache(Database(d),ref);cache.ensure()
            stats=StatisticsCache(d)
            rows=[dict(items=items,item_keys=items,usage_pct=usage,adjusted_wr_pp=wr,battles=battles) for items,usage,wr,battles in captured]
            stats.demand(65921,"loadouts",lambda *_:dict(tank_id=65921,region="EU",tables={"Equipment (In-game)":{"rows":rows}},crew=[],gaps=["Field Mods (In-game)","Consumables (In-game)","Crew Skills (Garage)"]))
            result=SetupService(cache,stats).calculate(65921,"Best",DEFAULTS)
            self.assertEqual(result["tank"]["name"],"Tornrigg")
            self.assertIsNone(result["equipment_issue"])
            self.assertEqual(result["equipment_preview_evidence"]["usage_pct"],27.94)
            self.assertEqual(result["equipment_preview_evidence"]["adjusted_wr_pp"],1.06)
            self.assertEqual({family(i) for i in result["equipment_preview"]},{"aimingStabilizer","improvedVentilation","tankRammer"})
            self.assertEqual(len(result["equipment_preview"]),3)
            from src.ui.presentation import configuration_sections
            equipment=next(x for x in configuration_sections(result) if x[0]=="Equipment")
            self.assertIn("27.94%",str(equipment))
            self.assertNotIn("No build invented",str(equipment))

    def test_manticore(self):
        with tempfile.TemporaryDirectory() as d:
            manifest=Path(os.environ["ULTRALITE_TEST_MANIFEST"]);m=read_json(manifest)
            ref=ReferenceDatabase(d);ref.install_local(manifest.parent/m["name"],m)
            cache=CompatibilityCache(Database(d),ref);cache.ensure()
            service=SetupService(cache)
            # Audit coverage, not just a single success: all eligible VI–XI
            # vehicles have resolvable tree, action definitions and price rows.
            fields=FieldTrees(cache.list("definition"));verified=0
            for v in cache.vehicles(researchable=True):
                if v["tier"]<6:continue
                c=cache.get("compatibility",v["id"])["field_tree_candidates"]
                self.assertEqual(len(c),1,v["name"])
                plan=fields.plan(v,cache.get("definition",c[0]))
                self.assertEqual(plan["status"],"reference_plan",(v["name"],plan.get("unknown")))
                self.assertIsNotNone(plan["xp"]);verified+=1
            self.assertEqual(verified,330)
            cr=service.crew.ref;crew_cat=cr.catalogue()
            self.assertEqual(len(crew_cat["perks"]),43) # 44 native role entries, Sixth Sense built in
            self.assertEqual(set(crew_cat["perks"]),set(crew_cat["native_roles"])-{"commander_sixthSense"})
            self.assertEqual(len(crew_cat["books"]),37)
            self.assertEqual(crew_cat["shop"]["tankmanCost"][1]["credits"],20000)
            self.assertEqual(sum(cr.layout(v["id"]) is not None for v in cache.vehicles(researchable=True)),429)
            self.assertEqual(cr.layout(58961)[0]["secondary"],["radioman","gunner"])
            self.assertEqual(cr.layout(7169)[4]["secondary"],["radioman"])
            self.assertEqual([s["role"] for s in cr.layout(7169)].count("loader"),2)
            for role in ("commander","gunner","driver","radioman","loader"):
                self.assertTrue(cr.eligible_perks(role))
                self.assertNotIn("commander_sixthSense",[x["id"] for x in cr.eligible_perks(role)])

            best=service.calculate(58961,"Best",DEFAULTS)
            self.assertEqual(sum(i["count"] for i in best["items"] if i["category"]=="ammunition"),30)
            eq=[i for i in best["items"] if i["category"]=="equipment"]
            self.assertEqual(len(eq),0)
            self.assertTrue(all(compatible(a,b) for n,a in enumerate(eq) for b in eq[n+1:]))
            self.assertEqual(len([i for i in best["items"] if i["category"]=="consumables"]),3)
            self.assertIsNotNone(best["buffer"])
            self.assertEqual(len(best["crew_plan"]["members"]),2)
            self.assertFalse(cr.magazine(58961));self.assertTrue(cr.magazine(17217))
            self.assertNotIn("loader_magMastery",[x["id"] for x in cr.eligible_perks("loader",magazine=False)])
            self.assertEqual(best["field_plan"]["xp"],224000)
            self.assertEqual(best["field_plan"]["tree"],"role_LT_scout")
            self.assertEqual(best["field_plan"]["slot"]["step"],6)
            self.assertNotIn("projected_score",best)
            self.assertFalse(best["complete"])
            self.assertGreaterEqual(len(best["field_plan"]["steps"]),13)
            catalogue=service.ref.catalogue()["items"]["equipment"]
            self.assertEqual(len(catalogue),89)
            self.assertTrue(any(i.get("upgrade_sources") for i in catalogue))
            self.assertTrue(any(e.get("type")=="classMul" for i in catalogue for e in i["effects"]))
            # Captured public EU Manticore analytics, 22 Dec 2026. Replay
            # observed rows, not a claim that this test makes live requests.
            from src.core.statistics_cache import StatisticsCache
            stats=StatisticsCache(d)
            def row(items,keys,usage,wr,battles):
                return dict(items=items,item_keys=keys,usage_pct=usage,adjusted_wr_pp=wr,battles=battles)
            eq=["additionalInvisibilityDevice","coatedOptics","commandersView"]
            fields=["Ejector Tuning","Sensitive Optics","Valves Tuning (Setup 2)","Aiming Mechanism Tuning","Reinforced Spalling Protection"]
            fk=["improvedMuzzleBreak","increasedSensitivityOptics","improvedSpeedIndicator","improvedScope","improvedSpallingResistance"]
            con=["Large First Aid Kit","Repair Kit","Test Skill"];ck=["largeMedkit","largeRepairkit","ration_uk"]
            tables={"Equipment (In-game)":{"rows":[row(eq,eq,76.79,.09,383971)]},
                    "Field Mods (In-game)":{"rows":[row(fields,fk,11.84,.24,59211)]},
                    "Consumables (In-game)":{"rows":[row(con,ck,28.04,.32,140177)]}}
            def perk(mid,name,pct):return dict(id=mid,name=name,usage_pct=pct)
            observed_crew=[dict(seat="Commander",roles=["commander","radioman","gunner"],perks=[
                perk("brotherhood","Brothers in Arms",97.9),perk("camouflage","Concealment",97.6),perk("commander_eagleEye","Recon",95.1),perk("repair","Repairs",79.1)]),
                dict(seat="Driver",roles=["driver","loader"],perks=[
                perk("brotherhood","Brothers in Arms",97.8),perk("camouflage","Concealment",97.6),perk("repair","Repairs",75.1),perk("driver_badRoadsKing","Off-Road Driving",68.9)])]
            stats.demand(58961,"loadouts",lambda *_:dict(tank_id=58961,region="EU",tables=tables,crew=observed_crew,gaps=[]))
            empirical=SetupService(cache,stats).calculate(58961,"Best",DEFAULTS)
            self.assertEqual(len([i for i in empirical["items"] if i["category"]=="equipment"]),3)
            self.assertEqual({i["internal"] for i in empirical["items"] if i["category"]=="consumables"},set(ck))
            self.assertEqual(empirical["field_evidence"]["matched_choices"],3)
            self.assertEqual(empirical["field_evidence"]["unmapped_choices"],2)
            self.assertIsNotNone(empirical["projection"])
            self.assertTrue(any("since retrieval" in note for note in empirical["notes"]))
            available=service.calculate(58961,"Available",DEFAULTS)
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
            a=service.calculate(58961,"Available",DEFAULTS,state)
            self.assertTrue(a["priced"]["affordable"],a["priced"])
            self.assertEqual(a["current_configuration"]["equipment"],[])
            self.assertEqual(a["current_configuration"]["gun"][0]["id"],modules["gun"]["id"])
            self.assertEqual(a["current_configuration"]["gun"][0]["name"],modules["gun"]["name"])
            self.assertEqual(a["current_configuration_quality"],"Live observation")
            self.assertEqual(a["priced"]["quality"],"estimate")
            self.assertGreater(a["priced"]["limits"]["credits"],0)
            self.assertTrue(all(x["purchase"]==0 for x in a["priced"]["rows"] if x["category"] in modules))
            # Named target-bound crew and real combined-role layout. Observe
            # one selectable primary and one secondary, plus already trained.
            def member(cid,seat,name):
                return {"invID":cid,"fullUserName":name,"nationID":5,"role":seat["role"],"combinedRoles":seat["secondary"],
                        "isDismissed":False,"isInTank":True,"vehicleInvID":7,"vehicleSlotIdx":seat["slot"],
                        "native_vehicle_id":58961,"roleLevel":100,"currentVehicleSkillsEfficiency":1.,
                        "skills":[{"name":"commander_eagleEye" if seat["slot"]==0 else "driver_virtuoso","level":100}],
                        "maxSkillsCount":6,"selectedFreeSkillsCount":0,"newFreeSkillsCount":0,"newSkillsCount":[1,100],
                        "bonus_skills":{r:[None] for r in seat["secondary"]},"bonusSlotsLevels":[100],
                        "newBonusSkillsCountByRole":{r:1 for r in seat["secondary"]}}
            roster={str(i):member(i,seat,name) for i,seat,name in zip((101,102),cr.layout(58961),("Ada","Bea"))}
            payload["priority_configuration"]["58961"]["crew_slots"]=[{"slot":0,"crew_id":101},{"slot":1,"crew_id":102}]
            for k,v in {"priority_crew":{"members":roster,"roster_ids":[101,102]},"crew":{"members":roster},"other_resources":{"crew_books":{"15390":1,"1310":1,"286":2}}}.items():
                state["sections"][k]={"data":v,"synced_at":100};state["sections"]["sync_quality"]["data"]["sections"][k]={"status":"ok","sampled_at":100}
            plan=service.crew.plan(58961,state,DEFAULTS,target=58961,progression=True)
            self.assertEqual(plan["binding"],{"0":101,"1":102})
            self.assertEqual(plan["members"][0]["name"],"Ada")
            self.assertEqual(plan["members"][0]["perks"][0]["selected"][0]["status"],"Trained")
            self.assertFalse(any(x["kind"]=="perk" for x in plan["advice"]))
            self.assertNotIn("commander_eagleEye",[x["id"] for x in plan["members"][0]["perks"][0]["recommended"]])
            self.assertEqual(plan["books"],[])
            effects,unknown=crew_projection(cr,58961,AccountEvidence(state,m["game_version"]))
            projected,_=project({"view":400.,"traverse":40.},effects)
            self.assertAlmostEqual(projected["view"],408.,places=4)
            self.assertAlmostEqual(projected["traverse"],42.,places=4)
            # With exact public destination evidence, existing native choices
            # survive, and only one next available untrained choice is actionable.
            state["progression"]={"target":{"tank_id":58961},"route":[]}
            empirical_service=SetupService(cache,stats)
            ranked=empirical_service.crew.plan(58961,state,DEFAULTS,target=58961,progression=True)
            self.assertEqual([(x["crew_id"],x["perk"]) for x in ranked["advice"] if x["kind"]=="perk"],[(101,"brotherhood"),(102,"brotherhood")])
            self.assertEqual(ranked["members"][0]["perks"][0]["selected"][0]["id"],"commander_eagleEye")
            self.assertEqual(ranked["statistics_status"],"fresh")
            self.assertTrue(any(b["id"]==1310 and set(b["crew_ids"])=={101,102} for b in ranked["books"]))
            self.assertTrue(all(b["id"]!=286 for b in ranked["books"]))
            roster["101"]["skills"].append({"name":"brotherhood","level":100})
            updated=empirical_service.crew.plan(58961,state,DEFAULTS,target=58961,progression=True)
            self.assertEqual(next(x["perk"] for x in updated["advice"] if x["kind"]=="perk" and x["crew_id"]==101),"camouflage")
            # Missing data retains trained selections without inventing recommendations.
            self.assertEqual(plan["members"][0]["perks"][0]["recommendation_status"],"awaiting_destination_statistics")
            # Priority disappearance supersedes older roster; no cross-account reuse.
            state["sections"]["priority_crew"]["data"]={"members":{"101":None},"roster_ids":[102]}
            self.assertNotIn("101",merged_members(AccountEvidence(state,m["game_version"])))
            # Three-person intermediate -> two-person target; only matching
            # primary roles become designated and books never benefit transient gunner.
            src=59473;seats=cr.layout(src)
            roster2={str(201+i):{**member(201+i,seat,["Cam","Dee","Eve"][i]),"native_vehicle_id":src,"vehicleInvID":8}
                     for i,seat in enumerate(seats)}
            roster2["999"]={**roster2["201"],"invID":999,"fullUserName":"Foreign","nationID":0,"isInTank":False,"vehicleInvID":None}
            pconf={"58961":{"tank_id":58961,"inventory_id":None},str(src):{"tank_id":src,"inventory_id":8,
                    "crew_slots":[{"slot":i,"crew_id":201+i} for i in range(3)]}}
            state["sections"]["priority_configuration"]["data"]=pconf
            state["sections"]["crew"]["data"]={"members":roster2}
            state["sections"]["priority_crew"]["data"]={"members":roster2,"roster_ids":[201,202,203,999]}
            transfer=service.crew.plan(src,state,DEFAULTS,target=58961,progression=True)
            self.assertEqual(transfer["official_role"],"Scout")
            self.assertEqual(transfer["binding"],{"0":201,"1":202})
            self.assertTrue(all(r["retrain"] for r in transfer["members"]))
            self.assertEqual(transfer["books"],[])
            self.assertTrue(all(203 not in b["crew_ids"] for b in transfer["books"]))
            ranked_transfer=empirical_service.crew.plan(src,state,DEFAULTS,target=58961,progression=True)
            self.assertEqual(ranked_transfer["binding"],{"0":201,"1":202})
            self.assertEqual({x["crew_id"] for x in ranked_transfer["advice"] if x["kind"]=="perk"},{201,202})
            self.assertTrue(all(203 not in b["crew_ids"] for b in ranked_transfer["books"]))
            self.assertTrue(any(b["id"]==15390 for b in ranked_transfer["books"]))
            self.assertFalse(any(b["id"]==1310 for b in ranked_transfer["books"]))
            no_move=empirical_service.crew.plan(src,state,{**DEFAULTS,"crew_movement":False},target=58961,progression=True)
            self.assertFalse(any(x["kind"]=="perk" for x in no_move["advice"]))
            self.assertTrue(all(x["gold"]==0 for r in transfer["members"] for x in r["training_options"]))
            disabled=service.crew.plan(src,state,{**DEFAULTS,"crew_movement":False},target=58961,progression=True)
            self.assertEqual(disabled["binding"],{})
            low=service.crew.plan(7761,state,DEFAULTS,target=58961,progression=True)
            self.assertEqual(low["binding"],{})




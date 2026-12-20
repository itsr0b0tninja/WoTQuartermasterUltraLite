from contextlib import closing
import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from src.core.database import Database, REFERENCE_SCHEMA, SCHEMA
from src.core.playstyles import DEFAULT_PROFILES, Profiles, defaults, digest
from src.core.suitability import Suitability, rank, score, percentile, references, signature, MIN_COVERAGE
from src.core.compatibility import CompatibilityCache
from src.core.reference import ReferenceDatabase,read_json

ATTRS=("view","still","moving","firecamo","power","speed","terrain","traverse","reverse","dpm","pen","alpha","burst","accuracy","aim","bloomm","bloomh","bloomt","velocity","hp","hull","turret","side","depression","arc","guntraverse","explosion","stun","travel","range")
def vehicle(tier=6,kind="lightTank",name="Tank",nation="UK",eligible=True):
    return dict(level=tier,type=kind,userName=name,nation=nation,researchable=eligible)
def candidate(value,id=1,stock=True,**changes):
    return dict(attrs=dict.fromkeys(ATTRS,value),casemate=False,stock=stock,modules=dict(chassis=id,engine=id,radio=id,fuelTank=id,turrets=[[id,id]]),provisional=True,quality="native_component_checks_passed_load_unverified")|changes

class ProfileTests(unittest.TestCase):
    def test_all_exact_category_and_artillery_weights(self):
        expected=[(40,45,10,0,0,0,5),(30,30,30,0,0,5,5),(20,20,30,15,10,5,0),(5,5,35,30,20,5,0),(0,10,10,40,25,10,5),(0,30,5,30,35,0,0),(0,0,5,35,15,40,5),(0,0,5,25,10,45,15),(15,25,10,10,0,15,10,5,5,3,2),(15,5,0,20,25,5,10,5,5,5,5)]
        for p,weights in zip(DEFAULT_PROFILES.values(),expected):
            self.assertEqual(tuple(next(iter(p["groups"].values())).values()),weights)
            self.assertTrue(all(sum(g.values())==100 for g in p["groups"].values()))
        self.assertEqual(len(DEFAULT_PROFILES),10)
        self.assertEqual(tuple(defaults("defensive_fighter")["groups"]["Protection"].values()),(20,30,40,10))
        self.assertEqual(tuple(defaults("combat_scout")["groups"]["Firepower"].values()),(30,20,20,30))
    def test_shared_independent_edit_reset_and_cache(self):
        with tempfile.TemporaryDirectory() as root:
            db=Database(root);p=Profiles(db);old=p.get("active_scout");other=p.get("passive_scout")
            with db.transaction() as conn:
                for k in ("active_scout","passive_scout"):conn.execute("INSERT INTO suitability_scores VALUES (?,?,?,?)",(k,"Upgraded","x","[]"))
            g=old["groups"];g["Concealment"]["still"]=25;g["Concealment"]["moving"]=70
            self.assertTrue(p.save("active_scout",g));self.assertEqual(p.get("passive_scout"),other)
            self.assertEqual(Profiles(Database(root)).get("active_scout")["groups"],g)
            with db.transaction(write=False) as conn:self.assertEqual([r[0] for r in conn.execute("SELECT profile FROM suitability_scores")],["passive_scout"])
            g["Concealment"]["still"]=20
            with self.assertRaises(ValueError):p.save("active_scout",g)
            self.assertTrue(p.reset("active_scout"));self.assertEqual(p.get("active_scout"),defaults("active_scout"))
    def test_migrate_v2(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/"ultralite.sqlite3"
            with closing(sqlite3.connect(path)) as conn, conn:
                for statement in SCHEMA+REFERENCE_SCHEMA:conn.execute(statement)
                conn.execute("PRAGMA user_version=2")
                conn.execute("UPDATE app_state SET preferences=?",('{"wallet_base":123}',))
            db=Database(root);self.assertEqual(db.preferences()[0],{"wallet_base":123})
            self.assertEqual(Profiles(db).get("flanker"),defaults("flanker"))

class FormulaTests(unittest.TestCase):
    def test_percentile_and_missing_safeguard(self):
        self.assertAlmostEqual(percentile([1,2,3],2),50)
        v=vehicle();ref=references({1:v,2:v},{1:candidate(1),2:candidate(3)})
        c=candidate(2);p=defaults("passive_scout")
        self.assertAlmostEqual(score(v,c,ref,p)["score"],50)
        c["attrs"]["view"]=None
        self.assertLess(score(v,c,ref,p)["coverage"],MIN_COVERAGE)
        self.assertEqual(rank({1:v},{1:[c]},p),[])
    def test_domain_cross_tier_and_coherent_config(self):
        v={1:vehicle(6),2:vehicle(7),3:vehicle(7,"SPG"),4:vehicle(7,eligible=False)}
        cs={1:[candidate(9,1),candidate(10,2,False)],2:[candidate(1,3)],3:[candidate(100,4)],4:[candidate(10000,5)]}
        rows=rank(v,cs,defaults("active_scout"));a=next(r for r in rows if r["id"]==1);b=next(r for r in rows if r["id"]==2)
        self.assertGreater(a["score"],b["score"])
        self.assertEqual(signature(a["modules"]),signature(cs[1][1]["modules"]))
        self.assertNotIn(3,[r["id"] for r in rows])
        self.assertEqual([r["id"] for r in rank(v,cs,defaults("suppression"))],[3])
        self.assertEqual(a["score"],next(r for r in rank({i:r for i,r in v.items() if i!=4},cs,defaults("active_scout")) if r["id"]==1)["score"])
    def test_casemate_substitution(self):
        v=vehicle(kind="AT-SPG");c=candidate(1,casemate=True);c["attrs"]["turret"]=None
        p=defaults("brawler");ref=references({1:v},{1:c})
        self.assertEqual(score(v,c,ref,p)["coverage"],100)

@unittest.skipUnless(os.environ.get("ULTRALITE_TEST_MANIFEST"),"Official package fixture not supplied")
class ActualScoringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory();root=Path(cls.temp.name)
        manifest=Path(os.environ["ULTRALITE_TEST_MANIFEST"]);m=read_json(manifest)
        cls.ref=ReferenceDatabase(root);cls.ref.install_local(manifest.parent/m["name"],m)
        cls.cache=CompatibilityCache(Database(root),cls.ref);cls.cache.ensure();cls.service=Suitability(cls.cache)
    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()
    def test_actual_candidates_and_all_ten_rankings(self):
        v,cs=self.service.model();self.assertGreater(len(cs),1000);self.assertGreater(sum(map(len,cs.values())),9000)
        for pid,p in DEFAULT_PROFILES.items():
            rows=self.service.top(pid,"Upgraded",set(range(1,12)))
            self.assertEqual(len(rows),5,pid)
            self.assertTrue(all(r["coverage"]>=75 and r["provisional"] and r["researchable"] for r in rows))
            self.assertEqual([r["score"] for r in rows],sorted((r["score"] for r in rows),reverse=True))
            top=rows[0];filtered=self.service.top(pid,"Upgraded",{top["tier"]},top["nation"])
            self.assertEqual(top,filtered[0])
        for domain in ("SPG","lightTank"):
            tank=next(i for i,x in v.items() if x["type"]==domain and x["researchable"] and i in cs and self.service.optimal(i,"Upgraded"))
            optimal=self.service.optimal(tank,"Upgraded")
            self.assertEqual(optimal["role"]=="Artillery Support",domain=="SPG")
        with self.assertRaises(ValueError):self.service.top("passive_scout","Fully Configured",{10})
    def test_cache_reuse_and_changed_weights(self):
        s=self.service
        first=s.top("active_scout","Upgraded",{6,7,8,9,10,11})
        another=Suitability(self.cache)
        with patch("src.core.suitability.rank",side_effect=AssertionError("cache miss")):
            self.assertEqual(another.top("active_scout","Upgraded",{6,7,8,9,10,11}),first)
        p=s.profiles.get("active_scout");g=p["groups"];g["Categories"]["Reconnaissance"]=0;g["Categories"]["Firepower"]=30
        s.profiles.save("active_scout",g)
        self.assertNotEqual(s.top("active_scout","Upgraded",{6,7,8,9,10,11}),first)
        s.profiles.reset("active_scout")
        self.assertEqual(s.top("active_scout","Upgraded",{6,7,8,9,10,11}),first)

class GenerationTests(unittest.TestCase):
    def test_reference_generation_separates_candidates_and_scores(self):
        from contextlib import nullcontext
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as root:
            db=Database(root)
            class Cache:
                def __init__(self):
                    self.db=db;self.g="r1"
                    self.reference=SimpleNamespace(read=lambda:nullcontext(None))
                def identity(self):return self.g
                def _check(self,conn):return self.g
                def vehicles(self):
                    return [dict(id=i,name=f"Tank {i}",tier=6,**{"class":"lightTank"},nation="UK",researchable=True) for i in (1,2)]
            c=Cache();s=Suitability(c)
            with patch("src.core.suitability.load_candidates",side_effect=[{1:[candidate(1)],2:[candidate(2)]},{1:[candidate(4)],2:[candidate(2)]}]) as load:
                self.assertEqual(s.top("active_scout","Upgraded",{6})[0]["id"],2)
                c.g="r2"
                self.assertEqual(s.top("active_scout","Upgraded",{6})[0]["id"],1)
                self.assertEqual(load.call_count,2)
                with db.transaction(write=False) as conn:self.assertEqual(conn.execute("SELECT count(*) FROM suitability_candidates").fetchone()[0],1)
            # A provider cannot present a historical candidate as fully configured.
            s.configured_provider=SimpleNamespace(version=1,candidates=lambda *args:{1:[candidate(1)]})
            with self.assertRaisesRegex(ValueError,"Unverified Fully Configured"):s.top("active_scout","Fully Configured",{6})

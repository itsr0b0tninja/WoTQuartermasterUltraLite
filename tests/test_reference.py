from contextlib import closing
import glob
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from contextlib import contextmanager

from src.core.database import Database, SCHEMA
from src.core.compatibility import CompatibilityCache, eligible
from src.core.reference import ReferenceDatabase, manifest_entry, verify, RELEASE
from src.core.qmpack import FORMAT


def manifest_for(path, revision=1):
    h=hashlib.sha256(path.read_bytes()).hexdigest()
    name=f"WoTQuartermasterDB-2.4.2.2-r{revision}.qmpack"
    tag=f"wot-2.4.2.2-r{revision}-{h[:12]}"
    return dict(format=FORMAT,schema=1,game_version="2.4.2.2",revision=revision,sha256=h,
                bytes=path.stat().st_size,name=name,tag=tag,url=RELEASE+tag+"/"+name)


class ReferenceStub:
    def __init__(self):
        self.active=dict(game_version="2.4.2.2",revision=1,sha256="a"*64)
        self.active_stamp=1
    def stamp(self,m):return 1
    @contextmanager
    def read(self):yield object()


class ReferenceTests(unittest.TestCase):
    def test_schema_one_migration_preserves_accounts_preferences(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/"ultralite.sqlite3"
            with closing(sqlite3.connect(path)) as conn, conn:
                for statement in SCHEMA:conn.execute(statement)
                conn.execute("PRAGMA user_version=1")
                conn.execute("INSERT INTO accounts VALUES (?,?,?,?,?)",("eu-"+"a"*24,"eu","Alpha",100,101))
                conn.execute("UPDATE app_state SET active_account=?,preferences=?,geometry=? WHERE singleton=1",
                             ("eu-"+"a"*24,'{"wallet_base":123}',"geometry"))
            d=Database(root)
            self.assertEqual(d.preferences(),({"wallet_base":123},"geometry"))
            with d.transaction(write=False) as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0],3)
                self.assertEqual(conn.execute("SELECT username FROM accounts").fetchone()[0],"Alpha")
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM reference_cache").fetchone()[0],0)

    def test_manifest_and_bad_local_pack_rejection(self):
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)/"bogus.qmpack"
            p.write_bytes(b"not a QMPACK")
            m=manifest_for(p)
            self.assertEqual(manifest_entry(m),m)
            for key,val in (("schema",True),("bytes",False),("url","https://example.com"),("sha256","bad"),("name","../fake")):
                with self.assertRaises(ValueError):
                    manifest_entry(m|{key:val})
            ref=ReferenceDatabase(root)
            self.assertIsNone(ref.load())
            with self.assertRaises((ValueError,sqlite3.Error)):
                ref.install_local(p,m)
            self.assertFalse(ref.pointer.exists())

    def test_cache_generation_reuse_rollback_rebuild_and_read_fence(self):
        with tempfile.TemporaryDirectory() as root:
            db=Database(root)
            ref=ReferenceStub()
            cache=CompatibilityCache(db,ref)
            with patch("src.core.compatibility.projection",return_value=iter([("vehicle","1",{"x":1})])) as project:
                self.assertTrue(cache.ensure())
                self.assertEqual(project.call_count,1)
                self.assertFalse(cache.ensure())
                self.assertEqual(project.call_count,1)
            self.assertEqual(cache.get("vehicle",1),{"x":1})
            ref.active["revision"]=2
            ref.active["sha256"]="b"*64
            with self.assertRaises(ValueError):
                cache.get("vehicle",1)
            def failing(_):
                yield "vehicle","2",{"x":2}
                raise ValueError("injected failure")
            with patch("src.core.compatibility.projection",side_effect=failing):
                with self.assertRaises(ValueError):
                    cache.ensure()
            with db.transaction(write=False) as conn:
                self.assertEqual(conn.execute("SELECT item_key FROM reference_cache").fetchone()[0],"1")
            with patch("src.core.compatibility.projection",return_value=iter([("vehicle","2",{"x":2})])):
                self.assertTrue(cache.ensure())
            self.assertIsNone(cache.get("vehicle",1))
            self.assertEqual(cache.get("vehicle",2),{"x":2})
            ref.active_stamp=2
            with self.assertRaises(ValueError):
                cache.get("vehicle",2)

    def test_eligibility_no_premium_or_gold_or_unverified_link(self):
        v=dict(id=1,tier=5,**{"class":"mediumTank"},premium=False,secret=False,collectible=False,
               base_buy={"credits":10000,"gold":None})
        self.assertTrue(eligible(v,{1}))
        self.assertFalse(eligible(v,set()))
        self.assertFalse(eligible(v|{"premium":True},{1}))
        self.assertFalse(eligible(v|{"secret":None},{1}))
        self.assertFalse(eligible(v|{"base_buy":{"credits":100,"gold":1}},{1}))
        self.assertTrue(eligible(v|{"tier":1,"base_buy":{"credits":0}},set()))


@unittest.skipUnless(os.environ.get("ULTRALITE_TEST_MANIFEST"), "Official package fixture not supplied")
class ActualPackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        path=Path(os.environ["ULTRALITE_TEST_MANIFEST"])
        cls.manifest=json.loads(path.read_text())
        cls.source=path.parent/cls.manifest["name"]
        cls.db=Database(cls.temp.name)
        cls.ref=ReferenceDatabase(cls.temp.name)
        cls.ref.install_local(cls.source,cls.manifest)
        cls.cache=CompatibilityCache(cls.db,cls.ref)
        assert cls.cache.ensure()

    def test_01_actual_catalogue_and_fit_evidence(self):
        self.assertEqual(verify(self.source,self.manifest),{"sections":73,"rules":233})
        vehicles=self.cache.vehicles()
        candidates=self.cache.vehicles(researchable=True)
        self.assertEqual(len(vehicles),1363)
        self.assertEqual(len(candidates),429)
        self.assertEqual(self.cache.get("vehicle",1)["name"],"T-34")
        self.assertTrue(all(v["researchable"] and v["nation"]=="USSR" and v["tier"]==5
                            for v in self.cache.vehicles(researchable=True,nation="USSR",tiers={5})))
        c=self.cache.get("compatibility",1)
        self.assertTrue(c["modules"])
        self.assertTrue(c["configurations"])
        self.assertTrue(c["research_edges"])
        self.assertTrue(c["crew_evidence"])
        self.assertTrue(c["stock_context"]["stock_modules"])
        self.assertEqual(self.cache.get("fit_profile",c["fit_profile"])["quality"],"historical_stock_observation")
        self.assertTrue(any(d["field_tree_candidates"] for d in self.cache.list("compatibility")))
        self.assertTrue(any(d["area"]=="field_modifications" for d in self.cache.list("definition")))
        self.assertTrue(self.cache.native("vehicles",1))

    def test_02_shell_context_and_cache_reuse(self):
        result=self.cache.shell_contexts(1)
        self.assertEqual(result["quality"],"published_context_observation")
        self.assertTrue(any(x["gun"]==521732 and x["turret"]==3 and 556042 in x["shell_ids"] for x in result["contexts"]))
        with patch.object(self.cache,"native",side_effect=AssertionError("must reuse cached entry")):
            self.assertEqual(self.cache.shell_contexts(1),result)
        self.assertFalse(self.cache.ensure())
        reopened=ReferenceDatabase(self.temp.name)
        self.assertEqual(reopened.load(),self.manifest)
        self.assertFalse(CompatibilityCache(self.db,reopened).ensure())

    def test_03_actual_revision_change_invalidation_and_fallback(self):
        future=Path(self.temp.name)/"future.qmpack"
        shutil.copyfile(self.source,future)
        with closing(sqlite3.connect(future)) as conn, conn:
            ident=json.loads(conn.execute("SELECT value FROM manifest WHERE key='collector_identity'").fetchone()[0])
            ident["revision"]=2
            conn.execute("UPDATE manifest SET value=? WHERE key='collector_identity'",(json.dumps(ident),))
        m2=manifest_for(future,2)
        self.ref.install_local(future,m2)
        self.assertEqual(self.ref.state()["previous"],self.manifest)
        with self.assertRaises(ValueError):
            self.cache.get("vehicle",1)
        self.assertTrue(self.cache.ensure())
        self.assertIsNone(self.cache.get("shell_contexts",1))
        self.assertFalse(self.cache.ensure())
        with self.assertRaises(ValueError):
            self.ref.install_local(self.source,self.manifest)
        self.ref.path(m2).write_bytes(b"broken")
        self.assertEqual(self.ref.load(),self.manifest)
        with self.assertRaises(ValueError):
            self.cache.get("vehicle",1)
        self.assertTrue(self.cache.ensure())
        self.assertEqual(self.cache.get("vehicle",1)["name"],"T-34")

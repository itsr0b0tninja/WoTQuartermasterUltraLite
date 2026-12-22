from contextlib import closing
import hashlib,io,json,logging,os,sqlite3,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
from src.core import updater
from src.core.foundation import VERSION
from src.core.update_transport import Transport,RELEASE,EXE,asset,component_manifest,connector_name,version
from src.core.connector_install import AcceptanceTransport,ConnectorInstaller,MOD,INI,MEMBER,validate_mod
from src.core.database_updates import DatabaseUpdates
from src.core.reference import ReferenceDatabase
from src.core.database import Database
from src.core.accounts import Accounts
from test_accounts import A,report
from test_reference import manifest_for
from tools.component_manifest import build

def entry(v,raw,connector=False):
    filename=connector_name(v) if connector else EXE
    e={"version":v,"url":RELEASE+"v"+v+"/"+filename,"size":len(raw),"sha256":hashlib.sha256(raw).hexdigest()}
    if connector:e.update(min_app_version="1.0.0",protocol=1,game_versions=["2.4.2.2"])
    return e
def mod_bytes(v):
    f=io.BytesIO()
    with zipfile.ZipFile(f,"w") as z:z.writestr(MEMBER,b"\x03\xf3\r\n"+v.encode()+INI.encode())
    return f.getvalue()
class Fixture(Transport):
    def __init__(self,app=None,mod=None,db=None,payload=b""):
        self.app=app;self.mod=mod;self.db=db;self.payload=payload
    def manifest(self,database=False):
        return self.db if database else {"app":self.app,"connector":self.mod}
    def open(self,url):return io.BytesIO(self.payload)

class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.install=Path(self.temp.name);self.root=self.install/"UltraLiteData";self.root.mkdir()
        self.exe=self.install/EXE;self.exe.write_bytes(b"MZold portable")
        self.new=b"MZnew portable";self.app=entry("1.1.0",self.new)
    def test_manifest_versions_and_origin(self):
        self.assertEqual(component_manifest(b'{"schema":1,"app":null,"connector":null}'),{"app":None,"connector":None})
        self.assertGreater(version("1.0.0"),version("1.0.0-dev",True))
        self.assertIsNone(updater.available(Fixture(app=self.app),current="1.1.0"))
        for bad in (self.app|{"url":"https://example.com/"+EXE},self.app|{"size":True},self.app|{"version":"1.1.0-dev"},self.app|{"url":RELEASE+"v1.0.0/"+EXE}):
            with self.assertRaises(ValueError):asset(bad)
        with self.assertRaises(ValueError):component_manifest(b'{"schema":1,"schema":1,"app":null,"connector":null}')
        with self.assertRaises(ValueError):Transport().open("http://example.com")
    def test_download_integrity_and_existing_path(self):
        target=self.root/"download"
        for data in (b"truncated",self.new+b"x",b"x"*len(self.new)):
            with self.assertRaises(ValueError):Fixture(payload=data).download(self.app,target)
            self.assertFalse(target.exists())
        target.write_bytes(b"keep")
        with self.assertRaises(ValueError):Fixture(payload=self.new).download(self.app,target)
        self.assertEqual(target.read_bytes(),b"keep")
    def test_app_transaction_rollback_preserves_account(self):
        db=Database(self.root);a=Accounts(db,logging.getLogger("update"))
        a.apply_report(report(A));a.save_progression(A,{"tank_id":4},[{"step":"research"}],[])
        token=updater.stage(self.root,self.app,Fixture(payload=self.new),current="1.0.0")
        self.assertEqual(self.exe.read_bytes(),b"MZold portable")
        plan=updater.read_plan(self.root,token)
        updater.apply(self.root,plan);self.assertEqual(self.exe.read_bytes(),self.new)
        # Simulate a new release migration changing persistent data before failing health.
        a.clear_progression(A)
        updater.restore(self.root,plan)
        self.assertEqual(self.exe.read_bytes(),b"MZold portable")
        self.assertEqual(a.view()["progression"]["target"],{"tank_id":4})
        self.assertEqual(updater.phase(updater.txpath(self.root,token)),"rolled-back")
        updater.finish(self.root,plan,"failed","test")
        self.assertIsNone(updater.pending(self.root))
    def test_tampered_stage_does_not_replace(self):
        token=updater.stage(self.root,self.app,Fixture(payload=self.new),current="1.0.0")
        plan=updater.read_plan(self.root,token)
        (updater.txpath(self.root,token)/"new.exe").write_bytes(b"tampered")
        with self.assertRaises(ValueError):updater.apply(self.root,plan)
        self.assertEqual(self.exe.read_bytes(),b"MZold portable")
    def test_health_gate_and_acknowledgement(self):
        token=updater.stage(self.root,self.app,Fixture(payload=self.new),current="1.0.0")
        with patch("src.core.updater.start_helper") as start:
            self.assertFalse(updater.startup_gate(self.root));start.assert_called_once_with(self.root,token)
        plan=updater.read_plan(self.root,token);updater.apply(self.root,plan)
        with patch("src.core.updater.can_install",return_value=True),patch("src.core.updater.VERSION","1.1.0"):
            with self.assertRaises(ValueError):updater.startup_gate(self.root,"f"*32)
            self.assertTrue(updater.startup_gate(self.root,token))
            updater.confirm_health(self.root,token)
            self.assertEqual(updater.load(updater.txpath(self.root,token)/"healthy.json"),{"token":token,"version":"1.1.0"})
        updater.phase(updater.txpath(self.root,token),"committed")
        updater.finish(self.root,plan,"success","healthy")
        self.assertTrue(updater.startup_gate(self.root))
        self.assertEqual(self.exe.read_bytes(),self.new)
    def test_manifest_builder_is_local_and_patch_explicit(self):
        self.exe.write_bytes(self.new);raw=mod_bytes("1.0.0");(self.install/connector_name("1.0.0")).write_bytes(raw)
        m=build(self.install,"1.1.0","1.0.0",["2.4.2.2"])
        self.assertEqual(m["connector"]["min_app_version"],"1.1.0")
        self.assertEqual(component_manifest(json.dumps(m).encode())["app"],m["app"])
        with self.assertRaises(ValueError):build(self.install,"1.1.0","1.0.0",[])
    def game(self):
        game=self.install/"WoT";game.mkdir();(game/"WorldOfTanks.exe").write_bytes(b"fake")
        (game/"version.xml").write_text("<root><version>2.4.2.2</version></root>")
        mods=game/"mods"/"2.4.2.2";mods.mkdir(parents=True);return game,mods
    def test_connector_install_update_rollback_ownership_and_close(self):
        game,mods=self.game();raw=mod_bytes("1.0.0");e=entry("1.0.0",raw,True)
        t=Fixture(mod=e,payload=raw);installer=ConnectorInstaller(self.root,"a"*32,t,closed=lambda:True,current="1.0.0")
        # No other Quartermaster files touched.
        foreign=mods/"quartermaster_lite.ini";foreign.write_bytes(b"keep")
        self.assertEqual(installer.check(game)[0],e)
        installer.install(game,"eu",e);self.assertEqual((mods/MOD).read_bytes(),raw);self.assertIn(b"a"*32,(mods/INI).read_bytes())
        (self.install/"other").mkdir()
        other=ConnectorInstaller(self.install/"other","b"*32,t,closed=lambda:True,current="1.0.0")
        with self.assertRaises(ValueError):other.install(game,"eu",e)
        installer.closed=lambda:False
        with self.assertRaises(ValueError):installer.install(game,"eu",e)
        installer.closed=lambda:True
        raw2=mod_bytes("1.1.0");e2=entry("1.1.0",raw2,True);t.mod=e2;t.payload=raw2
        installer.install(game,"eu",e2);self.assertEqual(installer.state()["previous"],e)
        installer.rollback();self.assertEqual((mods/MOD).read_bytes(),raw)
        installer.remove();self.assertFalse((mods/MOD).exists());self.assertEqual(foreign.read_bytes(),b"keep")
    def test_unpublished_acceptance_bundle(self):
        from tools.acceptance_bundle import create
        game,mods=self.game();raw=mod_bytes(VERSION)
        (self.install/connector_name(VERSION)).write_bytes(raw)
        m=create(self.install,"2.4.2.2")
        # Existing public v1.0.0 must not mask the newer local acceptance artifact.
        official=Fixture(app=entry("1.0.0",b"MZold"),mod=entry("1.0.0",mod_bytes("1.0.0"),True))
        t=AcceptanceTransport(official,self.install)
        self.assertEqual(t.manifest()["app"],official.app)
        self.assertEqual(t.manifest()["connector"],m["connector"])
        installer=ConnectorInstaller(self.root,"a"*32,t,closed=lambda:True)
        e,note=installer.check(game)
        self.assertEqual(e,m["connector"]);self.assertIn("Unpublished",note)
        installer.install(game,"eu",e);self.assertEqual((mods/MOD).read_bytes(),raw)
        installer.remove()
        self.exe.write_bytes(b"MZtampered")
        with self.assertRaises(ValueError):t.local()
        self.assertEqual(t.manifest()["connector"],official.mod)
        published=Fixture(mod=entry(VERSION,mod_bytes(VERSION),True))
        self.assertEqual(AcceptanceTransport(published,self.install).manifest()["connector"],published.mod)
    def test_managed_connector_version_mismatch_rejected(self):
        from src.core.connector import ConnectorClient,atomic_json
        from src.core.accounts import RESOURCE_FIELDS
        a=Accounts(Database(self.root),logging.getLogger("update"))
        c=ConnectorClient(self.root,a,logging.getLogger("update"),clock=lambda:1000.)
        c.configure_region("eu")
        e=entry("1.0.1",mod_bytes("1.0.1"),True)|{"min_app_version":"0.9.0"}
        atomic_json(c.folder/"installed.json",{"current":e})
        s=dict(schema=1,connector_version="1.0.0",installation=c.token,region="eu",
            game_version="2.4.2.2",session="a"*32,revision=1,heartbeat_at=1000.,status="garage",
            account="a"*24,username="Pilot",resources=dict.fromkeys(RESOURCE_FIELDS)|{"credits":100},
            resource_at=1000.,selected_tank=None,sections={},manual_ack=None,manual_complete=None,error=None)
        atomic_json(c.folder/"connector.json",s);c.poll()
        self.assertFalse(c.ready());self.assertIsNone(a.view())
        s["connector_version"]="1.0.1";atomic_json(c.folder/"connector.json",s)
        self.assertTrue(c.poll());self.assertTrue(c.ready())
    def test_connector_bad_patch_bad_archive_and_atomic_failure(self):
        game,mods=self.game();raw=mod_bytes("1.0.0");e=entry("1.0.0",raw,True)
        t=Fixture(mod=e,payload=raw);i=ConnectorInstaller(self.root,"a"*32,t,closed=lambda:True,current="1.0.0")
        with self.assertRaises(ValueError):i.install(game,"eu",e|{"game_versions":["2.4.2.3"]})
        b=io.BytesIO()
        with zipfile.ZipFile(b,"w") as z:z.writestr("../wrong.pyc",b"no")
        with self.assertRaises(ValueError):validate_mod(b.getvalue(),entry("1.0.0",b.getvalue(),True))
        from src.core.connector_install import atomic_bytes
        def fail_mod(p,raw):
            if p.name==MOD:raise OSError("injected replace failure")
            return atomic_bytes(p,raw)
        with patch("src.core.connector_install.atomic_bytes",side_effect=fail_mod):
            with self.assertRaises(OSError):i.install(game,"eu",e)
        self.assertFalse((mods/INI).exists());self.assertFalse((mods/MOD).exists());self.assertIsNone(i.state()["current"])

@unittest.skipUnless(os.environ.get("ULTRALITE_TEST_MANIFEST"),"Official fixture not supplied")
class OfficialUpdateTests(unittest.TestCase):
    def test_install_actual_database_update_repair_rollback(self):
        manifest=Path(os.environ["ULTRALITE_TEST_MANIFEST"]);m=json.loads(manifest.read_text());source=manifest.parent/m["name"];raw=source.read_bytes()
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);t=Fixture(db=m,payload=raw);u=DatabaseUpdates(root,t)
            self.assertEqual(u.check()[0],m);u.install(m);self.assertEqual(u.check()[0],None)
            old=ReferenceDatabase(root);self.assertEqual(old.load(),m)
            # Synthetic revision identity made from the verified native package.
            future=root/"future.qmpack";future.write_bytes(raw)
            with closing(sqlite3.connect(future)) as conn, conn:
                ident=json.loads(conn.execute("SELECT value FROM manifest WHERE key='collector_identity'").fetchone()[0]);ident["revision"]=2
                conn.execute("UPDATE manifest SET value=? WHERE key='collector_identity'",(json.dumps(ident),))
            m2=manifest_for(future,2);t.db=m2;t.payload=future.read_bytes()
            self.assertEqual(u.check()[0],m2)
            t.payload=b"bad"
            with self.assertRaises(ValueError):u.install(m2)
            self.assertEqual(ReferenceDatabase(root).load(),m)
            t.payload=future.read_bytes();u.install(m2)
            self.assertEqual(old.active,m) # existing reference reader unchanged until restart
            self.assertEqual(ReferenceDatabase(root).load(),m2)
            self.assertEqual(u.rollback(),m)
            # Explicit official repair preserves the malformed pointer.
            u.reference.pointer.write_text("invalid")
            self.assertEqual(u.check()[0],m2);u.install(m2)
            self.assertEqual((u.reference.folder/"installed.invalid.json").read_text(),"invalid")

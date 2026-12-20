"""Portable Windows EXE updater, adapted from Lite updater.py's staged runner,
instance lock, health acknowledgement and rollback. No feature modules.
"""
import hashlib,json,os,re,shutil,sqlite3,subprocess,sys,tempfile,time,uuid
from pathlib import Path
from contextlib import closing
from .foundation import VERSION
from .update_transport import (EXE,MAX_EXE,MAX_MANIFEST,Transport,asset,version,need,
                               path_at,read_limited,parse_json,save_json,fingerprint,unsafe)

TOKEN=re.compile(r"[a-f0-9]{32}\Z")
DATABASE="ultralite.sqlite3"
INTERVAL=86400

def digest(plan):
    return hashlib.sha256(json.dumps(plan,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def update_dir(root):
    folder=path_at(root,"updates");folder.mkdir(exist_ok=True);return folder

def txpath(root,token):
    need(isinstance(token,str) and TOKEN.fullmatch(token),"Invalid update token")
    return path_at(update_dir(root),"tx-"+token)

def load(path):return parse_json(read_limited(path,MAX_MANIFEST))
def pending(root):
    p=path_at(update_dir(root),"pending.json")
    if not p.exists():return None
    obj=load(p)
    need(isinstance(obj,dict) and set(obj)=={"token","digest"} and TOKEN.fullmatch(obj.get("token","")) and re.fullmatch(r"[a-f0-9]{64}",obj.get("digest","")),"Invalid update pointer")
    return obj

def phase(tx,value=None):
    p=path_at(tx,"state.json")
    if value is not None:save_json(p,{"phase":value});return value
    state=load(p).get("phase")
    need(state in ("prepared","applying","health","committed","rolled-back","abandoned"),"Invalid update state")
    return state

def read_plan(root,token):
    pointer=pending(root);need(pointer and pointer["token"]==token,"No matching approved update")
    plan=load(path_at(txpath(root,token),"plan.json"))
    need(set(plan)=={"token","app","old_version","runner"} and plan["token"]==token and digest(plan)==pointer["digest"],"Staged plan changed")
    app=asset(plan["app"]);need(app==plan["app"] and version(app["version"])>version(plan["old_version"],True),"Invalid update version")
    f=plan["runner"]
    need(isinstance(f,dict) and set(f)=={"size","sha256"} and type(f["size"]) is int and 0<f["size"]<=MAX_EXE and isinstance(f["sha256"],str) and re.fullmatch(r"[a-f0-9]{64}",f["sha256"]),"Invalid runner fingerprint")
    return plan

def exe_path(root):return path_at(Path(root).parent,EXE)
def can_install(root):
    try:return os.name=="nt" and getattr(sys,"frozen",False) and Path(root).name=="UltraLiteData" and Path(sys.executable).resolve()==exe_path(root).resolve()
    except (ValueError,OSError):return False

def file_matches(path,e):
    try:return fingerprint(path,MAX_EXE)=={"size":e["size"],"sha256":e["sha256"]}
    except (ValueError,OSError):return False

def copy_atomic(source,dest):
    """Lite's atomic replace with bounded Windows sharing-violation retry."""
    need(not unsafe(source) and not unsafe(dest),"Unsafe update path")
    fd,n=tempfile.mkstemp(prefix=".ultra-copy-",dir=dest.parent);temp=Path(n)
    try:
        with os.fdopen(fd,"wb") as out,source.open("rb") as inp:
            shutil.copyfileobj(inp,out,1024*1024);out.flush();os.fsync(out.fileno())
        deadline=time.monotonic()+15
        while True:
            need(not unsafe(dest),"Unsafe update destination")
            try:os.replace(temp,dest);break
            except PermissionError:
                if time.monotonic()>=deadline:raise
                time.sleep(.25)
    finally:temp.unlink(missing_ok=True)

def stage(root,entry,transport=None,current=VERSION):
    """Called only after user confirms installation on restart; live files unchanged."""
    root=Path(root);app=asset(entry)
    need(version(app["version"])>version(current,True),"No newer release")
    need(pending(root) is None,"An approved update is already pending")
    exe=exe_path(root);runner_fp=fingerprint(exe,MAX_EXE)
    token=uuid.uuid4().hex;tx=txpath(root,token);tx.mkdir()
    try:
        new=path_at(tx,"new.exe");runner=path_at(tx,"runner.exe")
        (transport or Transport()).download(app,new)
        need(file_matches(new,app),"Staged executable checksum mismatch")
        with new.open("rb") as f:need(f.read(2)==b"MZ","Invalid Windows executable")
        copy_atomic(exe,runner);need(file_matches(runner,runner_fp),"Recovery copy failed")
        plan={"token":token,"app":app,"old_version":current,"runner":runner_fp}
        save_json(path_at(tx,"plan.json"),plan);phase(tx,"prepared")
        save_json(path_at(update_dir(root),"pending.json"),{"token":token,"digest":digest(plan)})
        return token
    except BaseException:
        shutil.rmtree(tx,ignore_errors=True);raise

def verify_prepared(root,plan):
    tx=txpath(root,plan["token"])
    need(file_matches(path_at(tx,"runner.exe"),plan["runner"]) and file_matches(exe_path(root),plan["runner"]),"Current executable or recovery copy changed")
    need(file_matches(path_at(tx,"new.exe"),plan["app"]),"Staged executable changed")

def sqlite_backup(source,dest):
    need(not unsafe(source) and not unsafe(dest),"Unsafe local database path")
    # SQLite backup API includes committed pages even when a previous release
    # uses WAL. Both processes hold the same portable instance lock.
    with closing(sqlite3.connect(str(source),timeout=10)) as src,closing(sqlite3.connect(str(dest),timeout=10)) as out:
        src.backup(out);out.commit()
        need(out.execute("PRAGMA quick_check").fetchone()==("ok",),"Local database backup failed integrity check")

def apply(root,plan):
    tx=txpath(root,plan["token"]);verify_prepared(root,plan)
    db=path_at(root,DATABASE)
    if db.exists():
        backup=path_at(tx,"local.sqlite3");sqlite_backup(db,backup)
        save_json(path_at(tx,"backup.json"),fingerprint(backup,1024**3))
    # Persist phase before replacing the binary, so a power interruption is
    # recoverable. Local SQLite remains untouched during the normal update.
    phase(tx,"applying")
    copy_atomic(path_at(tx,"new.exe"),exe_path(root))
    need(file_matches(exe_path(root),plan["app"]),"Installed executable verification failed")
    phase(tx,"health")

def restore(root,plan):
    tx=txpath(root,plan["token"]);runner=path_at(tx,"runner.exe")
    need(file_matches(runner,plan["runner"]),"Recovery executable damaged")
    db=path_at(root,DATABASE);backup=path_at(tx,"local.sqlite3");marker=path_at(tx,"backup.json")
    if marker.exists():
        need(fingerprint(backup,1024**3)==load(marker),"Recovery database damaged")
        sqlite_backup(backup,db)
    if not file_matches(exe_path(root),plan["runner"]):copy_atomic(runner,exe_path(root))
    need(file_matches(exe_path(root),plan["runner"]),"Previous executable restore failed")
    phase(tx,"rolled-back")

def finish(root,plan,status,message):
    save_json(path_at(update_dir(root),"result.json"),{"status":status,"version":plan["app"]["version"] if status=="success" else plan["old_version"],"message":str(message)[:500]})
    path_at(update_dir(root),"pending.json").unlink(missing_ok=True)

def launch(exe,*args):
    env=os.environ.copy();env["PYINSTALLER_RESET_ENVIRONMENT"]="1"
    return subprocess.Popen([str(exe),*args],cwd=str(exe.parent),env=env,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))

def start_helper(root,token):
    need(can_install(root),"Run the original portable Windows EXE")
    plan=read_plan(root,token);runner=path_at(txpath(root,token),"runner.exe")
    need(file_matches(runner,plan["runner"]),"Recovery executable verification failed")
    return launch(runner,"--root",str(root),"--update-helper",token)

def confirm_health(root,token):
    plan=read_plan(root,token);tx=txpath(root,token)
    need(phase(tx)=="health" and VERSION==plan["app"]["version"] and can_install(root),"Invalid update health request")
    save_json(path_at(tx,"healthy.json"),{"token":token,"version":VERSION})

def startup_gate(root,health_token=None):
    p=pending(root)
    if not p:
        need(not health_token,"No pending health transaction");return True
    plan=read_plan(root,p["token"]);state=phase(txpath(root,p["token"]))
    if health_token:
        need(health_token==p["token"] and state=="health" and VERSION==plan["app"]["version"] and can_install(root),"Unexpected health startup")
        return True
    if state in ("committed","rolled-back","abandoned"):
        path_at(update_dir(root),"pending.json").unlink(missing_ok=True);return True
    start_helper(root,p["token"]);return False

def helper(root,token):
    from PySide6.QtCore import QLockFile
    root=Path(root);tx=txpath(root,token)
    need(os.name=="nt" and getattr(sys,"frozen",False) and root.name=="UltraLiteData" and Path(sys.executable).resolve()==path_at(tx,"runner.exe").resolve(),"Unexpected update helper")
    guard=QLockFile(str(path_at(update_dir(root),"update.lock")))
    if not guard.tryLock(0):return 3
    lock=QLockFile(str(path_at(root,"ultralite.lock")));locked=False;proc=None;plan=None
    try:
        plan=read_plan(root,token)
        need(file_matches(path_at(tx,"runner.exe"),plan["runner"]),"Recovery runner damaged")
        if not lock.tryLock(45000):return 3
        locked=True
        if phase(tx) in ("applying","health"):raise ValueError("Interrupted update; restoring previous application")
        need(phase(tx)=="prepared","Unexpected update phase")
        apply(root,plan)
        lock.unlock();locked=False
        proc=launch(exe_path(root),"--root",str(root),"--update-health",token)
        deadline=time.monotonic()+150
        while time.monotonic()<deadline and proc.poll() is None:
            ack=path_at(tx,"healthy.json")
            if ack.exists() and load(ack)=={"token":token,"version":plan["app"]["version"]}:
                phase(tx,"committed");finish(root,plan,"success","Updated application confirmed healthy startup")
                # Keep the verified previous EXE for diagnosis/recovery; the
                # pre-health SQLite backup is not needed after acceptance.
                for n in ("new.exe","local.sqlite3","backup.json"):
                    try:path_at(tx,n).unlink(missing_ok=True)
                    except OSError:pass
                return 0
            time.sleep(.25)
        raise ValueError("Updated application did not confirm healthy startup")
    except Exception as exc:
        if plan is None:return 4
        # Once the new process acknowledged health and committed, ancillary
        # result/cleanup failures must never kill that healthy application.
        if phase(tx)=="committed":return 0
        try:
            if proc and proc.poll() is None:
                subprocess.run(["taskkill","/PID",str(proc.pid),"/T","/F"],capture_output=True,timeout=20,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                proc.wait(timeout=20)
            if not locked:
                need(lock.tryLock(45000),"Application did not release rollback lock");locked=True
            if phase(tx) in ("applying","health"):restore(root,plan)
            else:phase(tx,"abandoned")
            finish(root,plan,"failed",exc)
            lock.unlock();locked=False
            if file_matches(exe_path(root),plan["runner"]):launch(exe_path(root),"--root",str(root))
            return 1
        except Exception as recovery:
            save_json(path_at(update_dir(root),"result.json"),{"status":"recovery-blocked","message":str(recovery)[:500]})
            return 4
    finally:
        if locked:lock.unlock()
        guard.unlock()

def available(transport=None,current=VERSION):
    app=(transport or Transport()).manifest()["app"]
    return app if app and version(app["version"])>version(current,True) else None

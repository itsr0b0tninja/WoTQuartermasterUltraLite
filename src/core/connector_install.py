"""Independent connector install/repair/rollback, adapted from Lite connector.py.
Only the exact UltraLite mod and its own token-bound INI are ever changed.
"""
import configparser,csv,hashlib,io,os,re,subprocess,uuid,zipfile
from pathlib import Path
import xml.etree.ElementTree as ET
from .foundation import VERSION
from .update_transport import (MAX_MOD,MAX_MANIFEST,Transport,asset,version,need,
    connector_name,path_at,read_limited,parse_json,save_json,atomic_bytes,unsafe,EXE,MAX_EXE,fingerprint)

MOD="wot_quartermaster_ultralite_connector.wotmod"
INI="quartermaster_ultralite.ini"
MEMBER="res/scripts/client/gui/mods/mod_wot_quartermaster_ultralite_connector.pyc"
REGIONS=("eu","na","asia")

def game_candidate(path):
    try:
        p=Path(path).expanduser()
        need(not unsafe(p),"Unsafe game directory")
        p=p.resolve(strict=True)
        if path_at(p,"version.xml").is_file() and any(path_at(p,*parts).is_file() for parts in (("WorldOfTanks.exe",),("win64","WorldOfTanks.exe"),("win32","WorldOfTanks.exe"))):return p
    except (OSError,ValueError,TypeError):pass
    return None

def detect_game():
    paths=[Path(r"C:\Games")/n for n in ("World_of_Tanks_EU","World_of_Tanks","World_of_Tanks_NA","World_of_Tanks_ASIA")]
    paths.extend(Path(os.environ[x])/"World_of_Tanks" for x in ("ProgramFiles","ProgramFiles(x86)") if os.environ.get(x))
    return next((p for c in paths if (p:=game_candidate(c))),None)

def game_patch(game):
    xml=ET.fromstring(read_limited(path_at(game,"version.xml"),65536))
    for el in xml.iter():
        if el.tag.lower() in ("version","versionname","clientversion") and el.text:
            m=re.search(r"\d+\.\d+\.\d+\.\d+",el.text)
            if m:return m.group(0)
    raise ValueError("Game version not found")

def game_closed():
    if os.name!="nt":return False
    p=subprocess.run(["tasklist","/FO","CSV","/NH"],capture_output=True,text=True,errors="replace",timeout=8,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    need(p.returncode==0 and p.stdout.strip(),"Could not verify game process state")
    rows=list(csv.reader(p.stdout.splitlines()))
    need(rows and all(len(r)>=2 for r in rows),"Unexpected game process listing")
    return not any(r[0].casefold() in ("worldoftanks.exe","worldoftanks64.exe","worldoftanks32.exe") for r in rows)

def compatible(e,patch,current=VERSION):
    # A dev checkout is not a certified released application.
    return version(e["min_app_version"])<=version(current,True) and patch in e["game_versions"]

def validate_mod(raw,e):
    e=asset(e,True)
    need(len(raw)==e["size"] and hashlib.sha256(raw).hexdigest()==e["sha256"],"Connector checksum mismatch")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        need(z.namelist()==[MEMBER] and 0<z.getinfo(MEMBER).file_size<=MAX_MOD,"Unexpected connector package members")
        need(z.testzip() is None,"Corrupt connector archive")
        b=z.read(MEMBER)
        need(b[:4]==b"\x03\xf3\r\n" and e["version"].encode("ascii") in b and INI.encode() in b,"Unexpected Python 2.7 connector bytecode")
    return raw

class AcceptanceTransport(Transport):
    """Local unpublished build bundle; never changes public update manifest."""
    def __init__(self,official,folder,current=VERSION):
        self.official=official;self.folder=Path(folder);self.current=current
    def local(self):
        p=path_at(self.folder,"acceptance-connector.json")
        if not p.exists():return None
        d=parse_json(read_limited(p,MAX_MANIFEST))
        need(isinstance(d,dict) and set(d)=={"purpose","app","connector"} and d["purpose"]=="acceptance","Invalid acceptance bundle")
        a=asset(d["app"]);e=asset(d["connector"],True)
        need(a["version"]==self.current and e["min_app_version"]==self.current and e["version"]==self.current,"Acceptance bundle version mismatch")
        need(fingerprint(path_at(self.folder,EXE),MAX_EXE)=={"size":a["size"],"sha256":a["sha256"]},"Acceptance EXE checksum mismatch")
        validate_mod(read_limited(path_at(self.folder,connector_name(e["version"])),MAX_MOD),e)
        return e
    def manifest(self,database=False):
        if database:return self.official.manifest(True)
        try:m=self.official.manifest()
        except OSError:
            e=self.local()
            if e is None:raise
            return {"app":None,"connector":e}
        published=m["connector"]
        # A verified local acceptance build must win over an older public
        # connector, but an equal/newer official connector remains authoritative.
        # If the bundle is corrupt or absent, do not hide the published entry.
        if published is None or version(published["version"])<version(self.current):
            try:local=self.local()
            except (OSError,ValueError,zipfile.BadZipFile):
                if published is None:raise
                local=None
            if local is not None and (published is None or version(local["version"])>version(published["version"])):
                return {**m,"connector":local}
        return m
    def is_acceptance(self,e):
        try:return e is not None and self.local()==e
        except (OSError,ValueError,zipfile.BadZipFile):return False
    def download(self,e,dest,progress=lambda *a:None):
        if self.is_acceptance(e):
            raw=validate_mod(read_limited(path_at(self.folder,connector_name(e["version"])),MAX_MOD),e)
            need(not dest.exists(),"Download destination already exists")
            atomic_bytes(dest,raw);progress(len(raw),len(raw))
        else:self.official.download(e,dest,progress)

def read_config(path):
    c=configparser.ConfigParser(interpolation=None);c.read_string(read_limited(path,16384).decode("utf-8-sig"))
    need(c.sections()==["Connector"] and set(c["Connector"])=={"ultralite_path","region","installation"},"Invalid UltraLite INI")
    d=dict(c["Connector"])
    need(re.fullmatch(r"[a-f0-9]{32}",d["installation"]) and d["region"] in REGIONS and Path(d["ultralite_path"]).is_absolute(),"Invalid UltraLite INI identity")
    return d

class ConnectorInstaller:
    def __init__(self,root,token,transport=None,closed=game_closed,current=VERSION):
        self.root=Path(root).resolve();self.token=token;self.transport=transport or Transport();self.closed=closed;self.current=current
        need(isinstance(token,str) and re.fullmatch(r"[a-f0-9]{32}",token),"Invalid connector owner")
        self.folder=path_at(self.root,"connector")
        self.folder.mkdir(exist_ok=True);self.meta=path_at(self.folder,"installed.json")
        self.payloads=path_at(self.folder,"payloads");self.payloads.mkdir(exist_ok=True)
    def state(self):
        if not self.meta.exists():return {"game":None,"patch":None,"region":None,"current":None,"previous":None}
        m=parse_json(read_limited(self.meta,MAX_MANIFEST))
        need(isinstance(m,dict) and set(m)=={"game","patch","region","current","previous"} and m["region"] in (None,*REGIONS),"Invalid connector registry")
        if m["current"]:
            need(isinstance(m["game"],str) and Path(m["game"]).is_absolute() and isinstance(m["patch"],str) and re.fullmatch(r"\d+\.\d+\.\d+\.\d+",m["patch"]) and m["region"] in REGIONS,"Invalid installed connector location")
        for k in ("current","previous"):
            if m[k] is not None:m[k]=asset(m[k],True)
        return m
    def check(self,game):
        game=game_candidate(game);need(game is not None,"Select a valid World of Tanks installation")
        patch=game_patch(game);e=self.transport.manifest()["connector"]
        if e is None:return None,"No published UltraLiteConnector"
        if not compatible(e,patch,self.current):return None,"No certified connector for this game/app version"
        m=self.state()
        if m["current"]:
            need(version(e["version"])>=version(m["current"]["version"]),"Refusing connector downgrade")
            if e["version"]==m["current"]["version"]:need(e==m["current"],"Conflicting connector version")
        return e,("Unpublished acceptance connector (live game test pending): " if getattr(self.transport,"is_acceptance",lambda _:False)(e) else "Compatible connector ")+e["version"]+" for game "+patch
    def paths(self,game,patch):
        p=path_at(game,"mods",patch);need(p.is_dir(),"Active game mods folder missing")
        return path_at(p,MOD),path_at(p,INI)
    def owned(self,m,mod,ini):
        known=m["current"] is not None and m["game"]==str(mod.parent.parent.parent) and m["patch"]==mod.parent.name
        if ini.exists():
            d=read_config(ini)
            need(d["installation"]==self.token and Path(d["ultralite_path"]).resolve()==self.folder.resolve(),"Another installation owns this connector")
        elif mod.exists():
            need(known,"Unowned UltraLite mod; leave untouched")
            # Missing INI: only a verified previously installed payload can
            # establish ownership; never repair a foreign unsigned file.
            validate_mod(read_limited(mod,MAX_MOD),m["current"])
    def verify(self):
        m=self.state();need(m["current"],"Connector not installed")
        game=game_candidate(m["game"]);need(game is not None,"Game location unavailable")
        patch=game_patch(game);need(patch==m["patch"] and compatible(m["current"],patch,self.current),"Game/app changed; install a compatible connector")
        mod,ini=self.paths(game,patch);self.owned(m,mod,ini)
        validate_mod(read_limited(mod,MAX_MOD),m["current"])
        need(read_config(ini)=={"ultralite_path":str(self.folder),"region":m["region"],"installation":self.token},"Connector configuration changed")
        return m
    def obtain(self,e):
        p=path_at(self.payloads,connector_name(e["version"]))
        try:return validate_mod(read_limited(p,MAX_MOD),e)
        except (ValueError,OSError,zipfile.BadZipFile):pass
        temp=path_at(self.payloads,".download-"+uuid.uuid4().hex)
        try:
            self.transport.download(e,temp);raw=validate_mod(read_limited(temp,MAX_MOD),e)
            atomic_bytes(p,raw);return raw
        finally:temp.unlink(missing_ok=True)
    def install(self,game,region,e,rollback=False):
        game=game_candidate(game);need(game is not None,"Select the World of Tanks folder")
        need(region in REGIONS,"Choose the actual game account region")
        patch=game_patch(game);e=asset(e,True);m=self.state()
        need(compatible(e,patch,self.current),"Connector does not match the game/app version")
        if m["current"]:
            need(m["game"]==str(game),"Remove the existing UltraLite connector before moving game folders")
            if not rollback:
                need(version(e["version"])>=version(m["current"]["version"]),"Refusing connector downgrade")
                if e["version"]==m["current"]["version"]:need(e==m["current"],"Conflicting connector version")
        need(self.closed(),"Close World of Tanks before connector installation")
        mod,ini=self.paths(game,patch);self.owned(m,mod,ini)
        for other in mod.parent.glob("*.wotmod"):
            if other==mod:continue
            need(not unsafe(other),"Unsafe mod path; cannot verify duplicate connector")
            try:
                with zipfile.ZipFile(other) as z:need(MEMBER not in z.namelist(),"Duplicate UltraLite connector: "+other.name)
            except zipfile.BadZipFile:pass
        raw=self.obtain(e)
        previous=m["previous"]
        if m["current"] and m["current"]!=e:
            try:validate_mod(read_limited(path_at(self.payloads,connector_name(m["current"]["version"])),MAX_MOD),m["current"]);previous=m["current"]
            except (ValueError,OSError,zipfile.BadZipFile):previous=None
        if previous==e:previous=None
        folder=str(self.folder)
        need(not any(c in folder for c in "\r\n"),"Invalid connector path")
        config=("[Connector]\nultralite_path="+folder+"\nregion="+region+"\ninstallation="+self.token+"\n").encode("utf-8")
        need(self.closed() and game_patch(game)==patch,"Game opened or version changed during download")
        self.owned(m,mod,ini)
        old={p:read_limited(p,MAX_MOD) if p.exists() else None for p in (ini,mod,self.meta)}
        changed=[]
        try:
            atomic_bytes(ini,config);changed.append(ini)
            atomic_bytes(mod,raw);changed.append(mod)
            validate_mod(read_limited(mod,MAX_MOD),e)
            need(read_limited(ini,16384)==config,"INI readback failed")
            save_json(self.meta,{"game":str(game),"patch":patch,"region":region,"current":e,"previous":previous});changed.append(self.meta)
        except BaseException:
            for p in reversed(changed):
                if old[p] is None:p.unlink(missing_ok=True)
                else:atomic_bytes(p,old[p])
            raise
        return self.verify()
    def rollback(self):
        m=self.state();need(m["previous"],"No previous verified connector")
        return self.install(m["game"],m["region"],m["previous"],True)
    def remove(self):
        m=self.state();need(m["current"],"Connector not installed");need(self.closed(),"Close World of Tanks first")
        game=game_candidate(m["game"]);need(game is not None,"Game location unavailable")
        mod,ini=self.paths(game,m["patch"]);self.owned(m,mod,ini)
        old={p:read_limited(p,MAX_MOD) if p.exists() else None for p in (mod,ini,self.meta)}
        changed=[]
        try:
            for p in (mod,ini):
                if p.exists():p.unlink();changed.append(p)
            save_json(self.meta,{"game":None,"patch":None,"region":None,"current":None,"previous":None})
        except BaseException:
            for p in changed:
                if old[p] is not None:atomic_bytes(p,old[p])
            raise
        return self.state()

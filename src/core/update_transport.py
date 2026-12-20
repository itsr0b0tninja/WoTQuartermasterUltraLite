"""Fixed-origin manifest and bounded downloads, adapted from Lite modules.py/database.py.
No dependency/module loader; the desktop and connector are independent assets.
"""
import hashlib,json,os,re,tempfile
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request,build_opener,HTTPRedirectHandler
from .foundation import VERSION
from .reference import MANIFEST as DB_MANIFEST, RELEASE as DB_RELEASE, manifest_entry, unsafe

REPO="itsr0b0tninja/WoTQuartermasterUltraLite"
MANIFEST="https://raw.githubusercontent.com/"+REPO+"/main/components.json"
RELEASE="https://github.com/"+REPO+"/releases/download/"
EXE="WoTQuartermasterUltraLite.exe"
MAX_EXE=200*1024**2
MAX_MOD=1024**2
MAX_MANIFEST=65536
DIGEST=re.compile(r"[a-f0-9]{64}\Z")
PATCH=re.compile(r"\d+\.\d+\.\d+\.\d+\Z")
SEMVER=re.compile(r"(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\Z")

def need(ok,msg):
    if not ok:raise ValueError(msg)

def version(v,development=False):
    dev=development and isinstance(v,str) and v.endswith("-dev")
    if dev:v=v[:-4]
    need(isinstance(v,str) and SEMVER.fullmatch(v),"Invalid software version")
    return (*map(int,v.split(".")),0 if dev else 1)

def parse_json(raw):
    def unique(pairs):
        d={}
        for k,v in pairs:
            need(k not in d,"Duplicate manifest field");d[k]=v
        return d
    def invalid(_):raise ValueError("Invalid JSON constant")
    need(len(raw)<=MAX_MANIFEST,"Manifest too large")
    return json.loads(raw,object_pairs_hook=unique,parse_constant=invalid)

def path_at(root,*parts):
    p=Path(root)
    need(not unsafe(p),"Unsafe root")
    for part in parts:
        need(isinstance(part,str) and part not in ("",".","..") and "/" not in part and "\\" not in part and ":" not in part,"Unsafe path component")
        p=p/part;need(not unsafe(p),"Unsafe path")
    return p

def read_limited(path,limit):
    need(not unsafe(path) and path.is_file() and path.stat().st_size<=limit,"Invalid or oversized file")
    with path.open("rb") as f:raw=f.read(limit+1)
    need(len(raw)<=limit,"File exceeds limit")
    return raw

def fingerprint(path,limit):
    need(not unsafe(path) and path.is_file(),"Unsafe or missing file")
    size=0;h=hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda:f.read(128*1024),b""):
            size+=len(b);need(size<=limit,"Oversized file");h.update(b)
    need(size>0,"Empty file")
    return {"size":size,"sha256":h.hexdigest()}

def atomic_bytes(path,raw):
    need(not unsafe(path),"Unsafe destination")
    fd,temp=tempfile.mkstemp(prefix=".ultra-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f:f.write(raw);f.flush();os.fsync(f.fileno())
        need(not unsafe(path),"Unsafe destination")
        os.replace(temp,path)
    finally:Path(temp).unlink(missing_ok=True)

def save_json(path,value):
    atomic_bytes(path,json.dumps(value,sort_keys=True,indent=2,allow_nan=False).encode())

def connector_name(v):return "wot_quartermaster_ultralite_connector-"+v+".wotmod"

def asset(e,connector=False):
    need(isinstance(e,dict),"Invalid component")
    v=e.get("version");version(v)
    name=connector_name(v) if connector else EXE
    # One public application release tag; connector can share it, or be
    # updated later under its own official connector version tag.
    url=e.get("url");allowed={RELEASE+"v"+v+"/"+name}
    if connector:
        allowed.add(RELEASE+"connector-ultralite-v"+v+"/"+name)
        if isinstance(url,str) and url.startswith(RELEASE):
            tail=url[len(RELEASE):];tag=tail.split("/")[0]
            if tag.startswith("v") and SEMVER.fullmatch(tag[1:]):allowed.add(RELEASE+tag+"/"+name)
    need(isinstance(url,str) and url in allowed,"Unofficial component asset")
    need(type(e.get("size")) is int and 0<e["size"]<=(MAX_MOD if connector else MAX_EXE)
         and isinstance(e.get("sha256"),str) and DIGEST.fullmatch(e["sha256"]),"Invalid component integrity")
    out={k:e[k] for k in ("version","url","size","sha256")}
    if connector:
        version(e.get("min_app_version"))
        patches=e.get("game_versions")
        need(type(e.get("protocol")) is int and e["protocol"]==1 and isinstance(patches,list) and 0<len(patches)<=64
             and all(isinstance(p,str) and len(p)<=40 and PATCH.fullmatch(p) for p in patches)
             and len(set(patches))==len(patches),"Incompatible connector metadata")
        out.update(min_app_version=e["min_app_version"],protocol=1,game_versions=patches)
    return out

def component_manifest(raw):
    obj=parse_json(raw)
    need(isinstance(obj,dict) and set(obj)=={"schema","app","connector"} and type(obj["schema"]) is int and obj["schema"]==1,"Unsupported component manifest")
    return {"app":asset(obj["app"]) if obj["app"] is not None else None,
            "connector":asset(obj["connector"],True) if obj["connector"] is not None else None}

def allowed_origin(url):
    return url in (MANIFEST,DB_MANIFEST) or url.startswith((RELEASE,DB_RELEASE))

class Redirects(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        u=urlsplit(newurl)
        need(u.scheme=="https" and not u.username and not u.password and u.port in (None,443)
             and u.hostname in ("github.com","raw.githubusercontent.com","release-assets.githubusercontent.com","objects.githubusercontent.com","github-releases.githubusercontent.com")
             and (u.hostname not in ("github.com","raw.githubusercontent.com") or allowed_origin(newurl)),
             "Unofficial download redirect")
        # Manifests must not be replaced by assets or a different repository.
        if req.full_url in (MANIFEST,DB_MANIFEST):need(newurl==req.full_url,"Unexpected manifest redirect")
        return super().redirect_request(req,fp,code,msg,headers,newurl)

class Transport:
    def open(self,url):
        need(allowed_origin(url),"Unofficial download origin")
        return build_opener(Redirects()).open(Request(url,headers={"User-Agent":"WoTQuartermasterUltraLite/"+VERSION,
            "Accept-Encoding":"identity","Cache-Control":"no-cache"}),timeout=15)
    def manifest(self,database=False):
        with self.open(DB_MANIFEST if database else MANIFEST) as f:raw=f.read(MAX_MANIFEST+1)
        return manifest_entry(parse_json(raw)) if database else component_manifest(raw)
    def download(self,e,dest,progress=lambda *a:None):
        size=e.get("size",e.get("bytes"));h=hashlib.sha256();n=0
        need(type(size) is int and size>0 and not unsafe(dest),"Invalid download target")
        need(not dest.exists(),"Download destination already exists")
        created=False
        try:
            with self.open(e["url"]) as src,dest.open("xb") as out:
                created=True
                for block in iter(lambda:src.read(128*1024),b""):
                    n+=len(block);need(n<=size,"Download exceeds declared size")
                    out.write(block);h.update(block);progress(n,size)
                out.flush();os.fsync(out.fileno())
            need(n==size and h.hexdigest()==e["sha256"],"Download checksum or size mismatch")
        except BaseException:
            if created:dest.unlink(missing_ok=True)
            raise

"""Ultra Lite local JSON/INI transport. No game writes or network.

Only the independent connector's own snapshots and data-refresh requests are read
or written. The installer/updater is Section 10; the game mod build is Section 12.
"""
from __future__ import annotations
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
import uuid

from .accounts import DOMAINS, account_key, validate_resources, valid_timestamp

VERSION = "1.1.0"
PROTOCOL = 1
REGIONS = ("eu", "na", "asia")
INI = "quartermaster_ultralite.ini"
MOD = "wot_quartermaster_ultralite_connector.wotmod"
HEX32 = re.compile(r"[a-f0-9]{32}\Z")
HEX24 = re.compile(r"[a-f0-9]{24}\Z")
PATCH = re.compile(r"\d{1,5}\.\d{1,5}\.\d{1,5}\.\d{1,5}\Z")
ERROR = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,79}\Z")
MAX_BYTES = 16 * 1024 * 1024
MAX_AGE = 25
MAX_SAMPLE_AGE = 900
STATUSES = {"starting":"Starting","stopped":"Game not running","outside_garage":"Outside garage — cached",
            "waiting_for_sync":"Waiting for garage sync","error":"Game collection failed","garage":"Connected"}
ALLOWED_DOMAINS = DOMAINS & {"garage","configuration","crew","barracks","depot","research","combat_xp",
                            "other_resources","discounts","ownership","priority_configuration","priority_crew","priority_prices"}


def need(ok, message="Invalid connector snapshot"):
    if not ok:
        raise ValueError(message)


def uint(x, lo=0, hi=9007199254740991):
    return type(x) is int and lo <= x <= hi


def valid_id(x):
    return uint(x,1,0xffffffff)


def text_ok(x, limit=128):
    return isinstance(x,str) and 0<len(x)<=limit and x.replace("\u00a0"," ").replace("\u202f"," ").isprintable() and bool(x.strip())


def id_string(x):
    return isinstance(x,str) and x.isascii() and x.isdecimal() and valid_id(int(x)) and str(int(x))==x


def unsafe(path):
    return path.is_symlink() or getattr(path,"is_junction",lambda:False)()


def strict_json(raw):
    def keys(pairs):
        d={}
        for key,value in pairs:
            need(key not in d,"Duplicate JSON key")
            d[key]=value
        return d
    def bad(_):
        raise ValueError("Invalid numeric constant")
    return json.loads(raw,object_pairs_hook=keys,parse_constant=bad)


def bounded_read(path,limit):
    need(path.is_file() and not unsafe(path) and path.stat().st_size<=limit,"Missing or unsafe connector file")
    with path.open("rb") as f:
        raw=f.read(limit+1)
    need(len(raw)<=limit,"Connector file too large")
    return raw


def atomic_json(path,value):
    need(not unsafe(path),"Unsafe connector file")
    fd,temp=tempfile.mkstemp(prefix=".ultralite-",dir=path.parent)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as f:
            json.dump(value,f,ensure_ascii=True,separators=(",",":"),allow_nan=False)
            f.flush();os.fsync(f.fileno())
        need(not unsafe(path),"Unsafe connector file")
        os.replace(temp,path)
    finally:
        Path(temp).unlink(missing_ok=True)


def safe_value(x,depth=0):
    need(depth<=20,"Excessive connector nesting")
    if x is None or type(x) is bool:return
    if type(x) is int:
        need(-9007199254740991<=x<=9007199254740991,"Integer out of range");return
    if type(x) is float:
        need(math.isfinite(x),"Nonfinite number");return
    if isinstance(x,str):
        need(len(x)<=4096,"String too large");return
    if isinstance(x,list):
        need(len(x)<=20000,"Sequence too large")
        for value in x:safe_value(value,depth+1)
        return
    need(isinstance(x,dict) and len(x)<=20000,"Invalid mapping")
    for key,val in x.items():
        need(isinstance(key,str) and len(key)<=256,"Invalid mapping key")
        safe_value(val,depth+1)


def id_list(rows, limit=20000):
    need(isinstance(rows,list) and len(rows)<=limit and all(valid_id(x) for x in rows)
         and len(set(rows))==len(rows),"Invalid identifier list")


def validate_research_quotes(row):
    quotes=row.get("research_quotes")
    if quotes is not None:
        need(isinstance(quotes,list) and len(quotes)<=64,"Invalid research quotes")
        for q in quotes:
            need(isinstance(q,dict) and {"target_id","xp_raw","prerequisite_ids","blueprint_adjusted_xp"}<=set(q)<={"target_id","xp_raw","prerequisite_ids","blueprint_adjusted_xp","creation"} and valid_id(q["target_id"]) and uint(q["xp_raw"]),"Invalid research quote")
            id_list(q["prerequisite_ids"])
            need(q["blueprint_adjusted_xp"] is None or uint(q["blueprint_adjusted_xp"],0,q["xp_raw"]),"Invalid adjusted research cost")
            creation=q.get("creation")
            if creation is not None:
                need(isinstance(creation,list) and len(creation)<=64 and q["blueprint_adjusted_xp"] is not None,"Invalid blueprint creation quotes")
                old_xp=q["blueprint_adjusted_xp"];old_uni=0;old_nat={}
                for i,c in enumerate(creation,1):
                    need(isinstance(c,dict) and set(c)=={"fragments","universal","national","xp"} and c["fragments"]==i and uint(c["universal"],old_uni+1) and uint(c["xp"],0,old_xp),"Invalid creation alternative")
                    national=c["national"]
                    need(isinstance(national,dict) and national and all(k.isdigit() and 0<=int(k)<=31 and uint(v,1) for k,v in national.items()),"Invalid national fragment cost")
                    need(all(national.get(k,0)>=v for k,v in old_nat.items()) and sum(national.values())>sum(old_nat.values()),"Noncumulative fragment quote")
                    old_xp=c["xp"];old_uni=c["universal"];old_nat=national


def validate_vehicle(row):
    need(isinstance(row,dict) and valid_id(row.get("inventory_id")) and valid_id(row.get("tank_id")),"Invalid vehicle identity")
    for field in ("name","vehicle_class"):
        need(row.get(field) is None or text_ok(row[field]),"Invalid vehicle text")
    for field,lo,hi in (("tier",1,20),("nation_id",0,31),("xp",0,9007199254740991)):
        need(row.get(field) is None or uint(row[field],lo,hi),"Invalid vehicle number")
    for field in ("elite","premium","collector","rental"):
        need(row.get(field) is None or type(row[field]) is bool,"Invalid vehicle flag")
    validate_research_quotes(row)
    # Optional native slot/field evidence must not be interpreted as paid or
    # unlocked state unless structurally sound; unknown remains explicit.
    slots=row.get("equipment_slots")
    if slots is not None:
        need(isinstance(slots,list) and len(slots)<=32,"Invalid equipment slots")
        need(all(isinstance(x,dict) and uint(x.get("index"),0,31) and x.get("index")==i and
                 (x.get("dynamic") is None or type(x["dynamic"]) is bool) and
                 (x.get("slot") is None or isinstance(x["slot"],dict) and
                  (x["slot"].get("categories") is None or isinstance(x["slot"]["categories"],list) and
                   len(x["slot"]["categories"])<=8 and all(text_ok(c,32) for c in x["slot"]["categories"])))
                 for i,x in enumerate(slots)),"Invalid equipment slot evidence")
    f=row.get("field_modification_status")
    if f is not None:
        need(isinstance(f,dict) and isinstance(f.get("unlocked_steps"),list) and len(f["unlocked_steps"])<=128 and
             all(uint(i,1,65535) for i in f["unlocked_steps"]) and len(set(f["unlocked_steps"]))==len(f["unlocked_steps"]) and
             isinstance(f.get("choices"),dict) and len(f["choices"])<=128 and
             all(k not in f or type(f[k]) is bool for k in ("active","role_slot_active")) and
             all(isinstance(k,str) and k.isdecimal() and len(k)<=5 and int(k) in f["unlocked_steps"] and text_ok(v,128) for k,v in f["choices"].items()),
             "Invalid field modification evidence")
    removals=row.get("equipment_removals")
    if removals is not None:
        need(isinstance(removals,list) and len(removals)<=32,"Invalid removal quotes")
        for i,q in enumerate(removals):
            if q is None:continue
            need(isinstance(q,dict) and set(q)=={"id","free","kit","cost"} and valid_id(q["id"]) and type(q["free"]) is bool and type(q["kit"]) is bool,"Invalid equipment removal quote")
            mount=row.get("equipment")
            need(isinstance(mount,list) and i<len(mount) and isinstance(mount[i],dict) and mount[i].get("id")==q["id"],"Removal quote not tied to mounted slot")
            cost=q["cost"]
            need(cost is None or isinstance(cost,dict) and set(cost)<={"credits","gold","crystal","eventCoin","bpcoin","equipCoin"} and all(v is None or uint(v) for v in cost.values()),"Invalid removal cost")
    modules=row.get("modules")
    if modules is not None:
        need(isinstance(modules,dict) and set(modules)=={"gun","turret","engine","chassis","radio","fuelTank"},"Invalid module set")
        for item in modules.values():validate_item(item)
    for field in ("equipment","ammunition","consumables"):
        items=row.get(field)
        if items is not None:
            need(isinstance(items,list) and len(items)<=32,"Invalid mounted item list")
            for item in items:validate_item(item,shell=field=="ammunition")


def validate_item(item,shell=False):
    if item is None:return
    need(isinstance(item,dict) and set(item)==({"id","name","count"} if shell else {"id","name"}),"Invalid mounted item")
    need(valid_id(item["id"]) and (item["name"] is None or text_ok(item["name"])),"Invalid item identity")
    if shell:need(item["count"] is None or uint(item["count"],0,1000000),"Invalid shell quantity")


def validate_domain(name,data,patch,hb):
    # Exact domain semantics where known from Lite/Full, no arbitrary JSON adoption.
    need(isinstance(data,dict),"Invalid domain shape")
    safe_value(data)
    if name in ("garage","configuration"):
        rows=data.get("rows")
        need(isinstance(rows,list) and len(rows)<=5000,"Invalid garage membership")
        for row in rows:validate_vehicle(row)
        ids=[r["inventory_id"] for r in rows]
        need(len(set(ids))==len(ids),"Duplicate inventory identity")
        if name=="garage":
            need(set(data)=={"patch","observed_at","rows","slots","free","selected"} and data["patch"]==patch
                 and valid_timestamp(data["observed_at"]) and -5<=hb-data["observed_at"]<=MAX_SAMPLE_AGE,"Invalid garage snapshot")
            need(data["selected"] is None or data["selected"] in ids,"Invalid selected inventory")
            need(data["slots"] is None or uint(data["slots"],0,100000),"Invalid slot count")
            need(data["free"] is None or data["slots"] is not None and uint(data["free"],0,data["slots"]),"Invalid free slot count")
    elif name=="ownership":
        need(set(data)=={"inventory_ids"});id_list(data["inventory_ids"],5000)
    elif name=="research":
        need(set(data)=={"unlocked_item_ids","initial_unlocks","unlocked_vehicle_ids","unlocked_module_ids"})
        for value in data.values():
            if value is not None:id_list(value)
    elif name=="combat_xp":
        need(all(id_string(k) and uint(v) for k,v in data.items()),"Invalid combat XP map")
    elif name in ("crew","barracks","priority_crew"):
        need(set(data)==({"members","roster_ids"} if name=="priority_crew" else {"members"}))
        members=data["members"]
        need(isinstance(members,dict) and len(members)<=(32 if name=="priority_crew" else 10000))
        for key,row in members.items():
            need(id_string(key),"Invalid crew identity")
            if row is None:
                need(name=="priority_crew","Unavailable member in complete roster")
            else:
                need(isinstance(row,dict) and row.get("invID")==int(key),"Crew identity mismatch")
                need(row.get("fullUserName") is None or text_ok(row["fullUserName"],256),"Invalid crew name")
                if name=="barracks":need(row.get("isInTank") is False,"Unverified barracks membership")
        if name=="priority_crew" and data["roster_ids"] is not None:id_list(data["roster_ids"],10000)
    elif name=="priority_configuration":
        need(len(data)<=9)
        for key,row in data.items():
            need(id_string(key) and isinstance(row,dict) and int(key)==row.get("tank_id"),"Vehicle identity mismatch")
            if row.get("inventory_id") is not None:validate_vehicle(row)
            else:
                need(set(row)<={"tank_id","inventory_id","research_quotes"} and {"tank_id","inventory_id"}<=set(row),"Invalid unowned vehicle observation")
                validate_research_quotes(row)
    elif name=="priority_prices":
        need(len(data)<=64)
        for key,row in data.items():
            need(id_string(key) and (row is None or isinstance(row,dict) and row.get("intCD")==int(key)),"Price identity mismatch")
            if row:
                need(row.get("inventoryCount") is None or uint(row["inventoryCount"]),"Invalid priority inventory count")
                for field in ("buy","default_buy","personal_discount_price"):
                    price=row.get(field)
                    need(price is None or isinstance(price,dict) and all(v is None or uint(v) for v in price.values()),"Invalid price")
    elif name=="depot":
        expected={"CHASSIS","TURRET","GUN","ENGINE","FUEL_TANK","RADIO","OPTIONALDEVICE","SHELL","EQUIPMENT","CREW_BOOKS","DEMOUNT_KIT"}
        need(set(data)==expected,"Invalid depot categories")
        for value in data.values():
            need(value is None or isinstance(value,dict) and all(id_string(k) and uint(v) for k,v in value.items()),"Invalid depot stock")
    elif name=="discounts":
        need(set(data)=={"vehicle_discount_ids","personal_vehicle_discounts"})
        if data["vehicle_discount_ids"] is not None:id_list(data["vehicle_discount_ids"])
        need(data["personal_vehicle_discounts"] is None or isinstance(data["personal_vehicle_discounts"],dict))
    elif name=="other_resources":
        need(set(data)=={"eventCoin","bpcoin","equipCoin","postProgressionXP","vehicleSlots","tankmenBerthsCount",
                         "freeTankmenLeft","blueprints","crew_books","demount_kits","training_costs"})
        for field in ("eventCoin","bpcoin","equipCoin","postProgressionXP","vehicleSlots","tankmenBerthsCount","freeTankmenLeft"):
            need(data[field] is None or uint(data[field]),"Invalid resource")
        for field in ("crew_books","demount_kits"):
            need(data[field] is None or isinstance(data[field],dict) and all(id_string(k) and uint(v) for k,v in data[field].items()),"Invalid specialist stock")


def validate_snapshot(s,token,region,now,expected_version=None):
    fields={"schema","connector_version","installation","region","game_version","session","revision","heartbeat_at",
            "status","account","username","resources","resource_at","selected_tank","sections","manual_ack","manual_complete","error"}
    need(isinstance(s,dict) and set(s)==fields,"Invalid snapshot envelope")
    need(type(s["schema"]) is int and s["schema"]==PROTOCOL and s["connector_version"]==(expected_version or VERSION),
         "Incompatible connector protocol/version")
    need(s["installation"]==token and s["region"]==region and region in REGIONS,"Wrong connector installation or region")
    need(isinstance(s["game_version"],str) and PATCH.fullmatch(s["game_version"]),"Invalid game version")
    need(isinstance(s["session"],str) and HEX32.fullmatch(s["session"]) and uint(s["revision"],1),"Invalid session/revision")
    hb=s["heartbeat_at"]
    need(valid_timestamp(hb) and -5<=now-hb<=MAX_AGE,"Stale connector heartbeat")
    need(s["status"] in STATUSES and (s["error"] is None or isinstance(s["error"],str) and ERROR.fullmatch(s["error"])))
    need(isinstance(s["sections"],dict) and set(s["sections"])<=ALLOWED_DOMAINS,"Invalid section names")
    if s["status"]!="garage":
        need(all(s[k] is None for k in ("account","username","resources","resource_at","selected_tank","manual_ack","manual_complete"))
             and not s["sections"],"Unexpected non-garage account data")
        return s
    account_key(region,s["account"])
    need(s["username"] is None or text_ok(s["username"],64),"Invalid username")
    validate_resources(s["resources"])
    need(valid_timestamp(s["resource_at"]) and -5<=hb-s["resource_at"]<=MAX_SAMPLE_AGE,"Invalid resource timestamp")
    tank=s["selected_tank"]
    if tank is not None:
        need(isinstance(tank,dict) and set(tank)=={"tank_id","name"} and valid_id(tank["tank_id"]) and text_ok(tank["name"],256),"Invalid selected tank")
    for key in ("manual_ack","manual_complete"):
        need(s[key] is None or isinstance(s[key],str) and HEX32.fullmatch(s[key]))
    need(s["manual_complete"] is None or s["manual_complete"]==s["manual_ack"],"Invalid manual acknowledgement")
    for name,section in s["sections"].items():
        need(isinstance(section,dict) and set(section)=={"sampled_at","status","data","errors"})
        need(valid_timestamp(section["sampled_at"]) and -5<=hb-section["sampled_at"]<=MAX_SAMPLE_AGE,"Invalid section timestamp")
        need(section["status"] in ("ok","partial","unavailable") and isinstance(section["errors"],dict) and len(section["errors"])<=256)
        need(all(isinstance(k,str) and len(k)<=256 and isinstance(v,str) and ERROR.fullmatch(v) for k,v in section["errors"].items()))
        if section["status"]=="unavailable":
            need(section["data"] is None,"Unavailable section contains data")
        else:
            validate_domain(name,section["data"],s["game_version"],hb)
    return s


class ConnectorClient:
    def __init__(self,root,accounts,logger,clock=time.time):
        self.folder=Path(root)/"connector"
        need(not unsafe(self.folder),"Unsafe connector directory")
        self.folder.mkdir(parents=True,exist_ok=True)
        self.owner_file=self.folder/"installation.json"
        if self.owner_file.exists() or unsafe(self.owner_file):
            cfg=strict_json(bounded_read(self.owner_file,16384))
            need(isinstance(cfg,dict) and set(cfg)=={"installation","region"} and isinstance(cfg["installation"],str)
                 and HEX32.fullmatch(cfg["installation"]) and cfg["region"] in (None,*REGIONS),"Invalid connector installation")
        else:
            cfg={"installation":uuid.uuid4().hex,"region":None}
            atomic_json(self.owner_file,cfg)
        self.token=cfg["installation"];self.region=cfg["region"]
        self.accounts=accounts;self.logger=logger;self.clock=clock
        self.status="Connector not configured" if self.region is None else "Waiting for connection"
        self.snapshot=None;self.last=None;self.retired=set();self.note=""
        self._stamp=None;self.samples={};self.resource_stamp=None;self.sample_account=None;self.read_epoch=0
        self.priority={"tank_ids":[],"crew_ids":[],"item_ids":[],"watch_roster":False}
        self.request_at=0;self.manual=None
        self.expected_patch=None

    def configure_region(self,region):
        need(region in REGIONS,"Select actual game region")
        need(not self.accounts.connected,"Disconnect before changing connector region")
        atomic_json(self.owner_file,{"installation":self.token,"region":region})
        self.region=region;self.snapshot=None;self.status="Waiting for connection";self._stamp=None;self.read_epoch+=1
        self.last=None;self.retired.clear();self.samples.clear();self.resource_stamp=None;self.sample_account=None

    def config_bytes(self):
        need(self.region in REGIONS,"Choose connector region")
        path=str(self.folder.resolve())
        need(not any(c in path for c in "\r\n"),"Invalid connector folder")
        return ("[Connector]\nultralite_path="+path+"\nregion="+self.region+"\ninstallation="+self.token+"\n").encode("utf-8")

    def set_priority(self,*,tank_ids=(),crew_ids=(),item_ids=(),watch_roster=False):
        data={"tank_ids":list(dict.fromkeys(tank_ids)),"crew_ids":list(dict.fromkeys(crew_ids)),
              "item_ids":list(dict.fromkeys(item_ids)),"watch_roster":watch_roster}
        for key,max_count in (("tank_ids",8),("crew_ids",32),("item_ids",64)):
            id_list(data[key],max_count)
        need(type(watch_roster) is bool,"Invalid crew watch")
        if data!=self.priority:
            self.priority=data;self.request_at=0

    def ready(self):
        s=self.snapshot
        return bool(s and s["status"]=="garage" and -5<=self.clock()-s["heartbeat_at"]<=MAX_AGE and self.accounts.live)

    def send_request(self):
        need(self.ready(),"Manual/priority refresh available only in a synchronised garage")
        s=self.snapshot
        atomic_json(self.folder/"priority.json",self.priority|{"installation":self.token,"region":self.region,
            "account":s["account"],"session":s["session"],"issued_at":self.clock(),"manual":self.manual})
        self.request_at=self.clock()

    def manual_sync(self):
        need(self.ready(),"Manual sync available only in a synchronised garage")
        self.manual=uuid.uuid4().hex
        try:self.send_request()
        except (OSError,ValueError):
            self.manual=None
            raise
        self.note="Manual refresh requested"

    def _offline(self,status,connected=False):
        changed=self.status!=status or self.accounts.live or self.accounts.connected!=connected
        self.status=status;self.snapshot=None;self.accounts.disconnect(connected=connected)
        self.manual=None;self.note="";self.request_at=0
        return changed

    def read_context(self):
        # Region changes/reset invalidate any in-flight disk read. Only the
        # owner thread adopts snapshots or changes account/priority state.
        registry=self.folder/"installed.json"
        try:
            st=registry.stat();registry_stamp=(st.st_size,st.st_mtime_ns,st.st_ctime_ns,st.st_ino)
        except OSError:registry_stamp=None
        return (self.token,self.region,self._stamp,self.read_epoch,registry_stamp)

    def prepare(self,context):
        """Read and validate a snapshot without mutating connector/account state."""
        token,region,prior_stamp,_,_=context
        if region is None:return ("offline","Connector not configured")
        path=self.folder/"connector.json"
        try:
            if not path.exists():return ("offline","Waiting for connection")
            need(not unsafe(path),"Unsafe snapshot")
            st=path.stat();stamp=(st.st_size,st.st_mtime_ns,st.st_ctime_ns,st.st_ino)
            if stamp==prior_stamp:return ("unchanged",)
            raw=bounded_read(path,MAX_BYTES);digest=hashlib.sha256(raw).hexdigest()
            payload=strict_json(raw)
            registry=self.folder/"installed.json";expected=VERSION;patches=None
            if registry.exists() or unsafe(registry):
                from .update_transport import asset,version
                meta=strict_json(bounded_read(registry,65536))
                need(isinstance(meta,dict) and "current" in meta,"Invalid connector registry")
                entry=meta["current"]
                if entry is not None:
                    entry=asset(entry,True)
                    need(version(entry["min_app_version"])<=version(VERSION,True),"Connector requires a newer application")
                    expected=entry["version"];patches=entry["game_versions"]
                else:need(isinstance(payload,dict) and payload.get("status")!="garage","Connector was removed")
            s=validate_snapshot(payload,token,region,self.clock(),expected)
            need(patches is None or s["game_version"] in patches,"Running connector patch differs from verified installation")
            return ("snapshot",stamp,digest,s)
        except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError,sqlite3.Error):
            return ("invalid",)

    def poll(self,prepared=None,context=None):
        """Adopt a validated snapshot on the owner thread; synchronous callers
        can still poll directly. No game state is read or modified."""
        now=self.clock()
        if context is None:context=self.read_context()
        if context!=self.read_context():return False
        if prepared is None:prepared=self.prepare(context)
        try:
            if prepared[0]=="offline":return self._offline(prepared[1])
            if prepared[0]=="unchanged":
                if self.snapshot and now-self.snapshot["heartbeat_at"]>MAX_AGE:return self._offline("Stale — cached")
                if self.ready() and now-self.request_at>=10:self.send_request()
                return False
            need(prepared[0]=="snapshot","Invalid connector snapshot")
            _,stamp,digest,s=prepared
            need(-5<=now-s["heartbeat_at"]<=MAX_AGE,"Stale connector heartbeat")
            sid,rev=s["session"],s["revision"]
            if self.last:
                old_sid,old_rev,old_digest=self.last
                if sid==old_sid:
                    need(rev>old_rev or rev==old_rev and digest==old_digest,"Out-of-order snapshot")
                    if rev==old_rev:
                        self._stamp=stamp
                        if self.ready() and now-self.request_at>=10:self.send_request()
                        return False
                else:
                    need(sid not in self.retired and len(self.retired)<4096,"Retired connector session")
                    self.retired.add(old_sid)
            if s["status"]!="garage":
                changed=self._offline(STATUSES[s["status"]],connected=s["status"] in ("starting","outside_garage","waiting_for_sync"))
                self.last=(sid,rev,digest);self._stamp=stamp
                return changed
            key=account_key(s["region"],s["account"])
            identity=(sid,key)
            different=identity!=self.sample_account
            if different:
                # No account-specific priority intentions may cross accounts.
                self.samples={};self.resource_stamp=None;self.sample_account=identity
                self.priority={"tank_ids":[],"crew_ids":[],"item_ids":[],"watch_roster":False}
                self.request_at=0;self.manual=None
            changed_sections={};times={}
            for name,section in s["sections"].items():
                previous=self.samples.get(name)
                stamp_sec=section["sampled_at"]
                if previous is not None and stamp_sec<=previous:continue
                if section["data"] is not None:
                    changed_sections[name]=section["data"];times[name]=stamp_sec
            # Store quality independently: unavailable domains retain their last data,
            # and partial observations must never be mistaken for complete snapshots.
            changed_sections["sync_quality"]={
                "session":sid,"game_version":s["game_version"],"heartbeat_at":s["heartbeat_at"],"resource_at":s["resource_at"],
                "resource_fields":[k for k,v in s["resources"].items() if v is not None],
                "sections":{n:{"status":v["status"],"sampled_at":v["sampled_at"]} for n,v in s["sections"].items()}}
            resource_new=self.resource_stamp is None or s["resource_at"]>self.resource_stamp
            report={"state":"Connected","region":self.region,"account":s["account"],"username":s["username"],
                    "heartbeat":s["heartbeat_at"],"resources":s["resources"] if resource_new else None}
            need(self.accounts.apply_report(report,sections=changed_sections,section_times=times,
                                           resource_at=s["resource_at"] if resource_new else None),"Account report rejected")
            for name,section in s["sections"].items():
                if section["status"]!="ok":self.accounts.fresh.discard(name)
                self.samples[name]=max(section["sampled_at"],self.samples.get(name,0))
            if resource_new:self.resource_stamp=s["resource_at"]
            self.snapshot=s;self.last=(sid,rev,digest);self._stamp=stamp
            self.status="Connected" if self.expected_patch in (None,s["game_version"]) else "Connected — catalogue version differs"
            if self.manual and s["manual_complete"]==self.manual:
                self.note="Manual pass finished; unavailable sections remain cached";self.manual=None
            elif self.manual and s["manual_ack"]==self.manual:self.note="Manual refresh in progress"
            if self.ready() and (different or now-self.request_at>=10 or self.request_at==0):self.send_request()
            return True
        except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError,sqlite3.Error):
            if self.status!="Invalid or stale connector — cached":self.logger.warning("CONNECTOR_SNAPSHOT_REJECTED")
            self._stamp=None
            return self._offline("Invalid or stale connector — cached")

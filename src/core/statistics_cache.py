"""Separate, on-demand, account-independent local evidence cache."""
from dataclasses import dataclass
from pathlib import Path
from contextlib import closing
import json,sqlite3,time,math
from .tomato_dom import EvidenceUnavailable

TTL=86400
KINDS={"stats","loadouts","pro-loadouts"}
@dataclass(frozen=True)
class Evidence:
    data:dict|None
    retrieved_at:float|None
    status:str
    error:str|None=None

class StatisticsCache:
    def __init__(self,root,clock=time.time):
        self.path=Path(root)/"statistics.sqlite3"
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self.clock=clock
        with closing(sqlite3.connect(self.path)) as c,c:
            c.execute("""CREATE TABLE IF NOT EXISTS public_evidence(
                tank_id INTEGER NOT NULL,kind TEXT NOT NULL,source TEXT NOT NULL,
                region TEXT NOT NULL, mode TEXT NOT NULL, cohort TEXT NOT NULL,
                retrieved REAL NOT NULL,payload TEXT NOT NULL,PRIMARY KEY(tank_id,kind,source,region,mode,cohort))""")
    def _key(self,tank_id,kind):
        if type(tank_id) is not int or tank_id<=0 or kind not in KINDS:raise ValueError("Invalid statistics cache key")
        return (tank_id,kind,"tomato.gg","EU","recent-30-days" if kind=="stats" else "public-loadouts","52-56" if kind=="stats" else "")
    def _validate(self,tank_id,kind,data):
        if not isinstance(data,dict) or data.get("tank_id")!=tank_id or data.get("region")!="EU":
            raise EvidenceUnavailable("Wrong tank or region")
        if kind=="stats":
            n=data.get("differential_pp")
            if type(n) not in (int,float) or not math.isfinite(n) or not -100<=n<=100 or data.get("period_days")!=30 or data.get("cohort")!="52–56%":
                raise EvidenceUnavailable("Invalid ranking evidence")
        elif kind=="loadouts":
            if not data.get("tables") and not data.get("crew"):raise EvidenceUnavailable("Missing setup evidence")
        elif not data.get("ammo"):raise EvidenceUnavailable("Missing public pro build")
        json.dumps(data,allow_nan=False)
    def get(self,tank_id,kind):
        key=self._key(tank_id,kind)
        with closing(sqlite3.connect(self.path)) as c:
            r=c.execute("SELECT retrieved,payload FROM public_evidence WHERE tank_id=? AND kind=? AND source=? AND region=? AND mode=? AND cohort=?",key).fetchone()
        if not r:return Evidence(None,None,"missing")
        try:
            data=json.loads(r[1]);self._validate(tank_id,kind,data)
            stamp=float(r[0]);age=self.clock()-stamp
            if not math.isfinite(age):raise ValueError("Invalid timestamp")
        except (TypeError,ValueError):return Evidence(None,None,"missing","Invalid cached record")
        return Evidence(data,stamp,"fresh" if 0<=age<TTL else "stale")
    def demand(self,tank_id,kind,fetch):
        old=self.get(tank_id,kind)
        if old.status=="fresh":return old
        try:
            data=fetch(tank_id,kind);self._validate(tank_id,kind,data)
            # An incomplete setup refresh must not replace a more complete last observation.
            if kind=="loadouts" and old.data and set(data.get("gaps",[]))-set(old.data.get("gaps",[])):
                raise EvidenceUnavailable("Refresh missing previously observed setup fields")
            stamp=self.clock();key=self._key(tank_id,kind)
            with closing(sqlite3.connect(self.path)) as c,c:
                c.execute("INSERT INTO public_evidence VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(tank_id,kind,source,region,mode,cohort) DO UPDATE SET retrieved=excluded.retrieved,payload=excluded.payload WHERE excluded.retrieved>=public_evidence.retrieved",(*key,stamp,json.dumps(data,ensure_ascii=False,allow_nan=False)))
            return self.get(tank_id,kind)
        except (OSError,ValueError,TypeError,sqlite3.Error) as e:
            return Evidence(old.data,old.retrieved_at,"stale" if old.data is not None else "missing",str(e))

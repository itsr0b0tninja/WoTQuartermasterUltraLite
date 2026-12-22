"""Empirical Calculator ranking; independent of accounts and legacy scores."""
from collections import defaultdict
from dataclasses import dataclass
import re
import unicodedata
from .official_roles import resolve

CLASS_ONLY="class-only"
ALL_ROLES="all"

def candidates(vehicles,vehicle_class,role=ALL_ROLES,nation=None,tiers=None):
    rows=[]
    for v in vehicles:
        if not v.get("researchable") or (nation not in (None,"all") and v["nation"]!=nation) or (tiers is not None and v["tier"] not in tiers):
            continue
        r=resolve(v)
        if r.vehicle_class!=vehicle_class:continue
        if role==CLASS_ONLY and r.status!="class-only":continue
        if role not in (ALL_ROLES,CLASS_ONLY) and (r.status!="verified" or r.tag!=role):continue
        rows.append(v)
    return sorted(rows,key=lambda v:v["id"])

def role_options(vehicles,vehicle_class):
    rows=candidates(vehicles,vehicle_class)
    tags={r.tag:r.role for v in rows if (r:=resolve(v)).status=="verified"}
    result=[("All roles",ALL_ROLES)]+sorted(((name,tag) for tag,name in tags.items()))
    if any(resolve(v).status=="class-only" for v in rows):result.append(("Class only (Tiers I–V)",CLASS_ONLY))
    return result

def vehicle_row(v):
    r=resolve(v)
    return {"id":v["id"],"name":v["name"],"tier":v["tier"],"nation":v["nation"],
            "vehicle_class":r.vehicle_class,"role":r.role,"role_tag":r.tag,"role_status":r.status}

def slug(v):
    # ID is authoritative; the site's readable slug can redirect to its canonical name.
    name=unicodedata.normalize("NFKD",str(v["name"])).encode("ascii","ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+","-",name).strip("-")[:100].rstrip("-") or "tank"

def observed_count(value):
    return value if type(value) is int and value>=0 else None

def ordered(rows):
    groups=defaultdict(list)
    for r in rows:groups[r["differential_pp"]].append(r)
    result=[]
    for value in sorted(groups,reverse=True):
        group=groups[value]
        # Only compare a common measured cohort population across the whole tied group.
        # Approved order: same-cohort unique players first, then battles
        # only where comparable for every remaining tied entry, then ID.
        player_groups=defaultdict(list)
        has_players=all(r.get("cohort_players") is not None for r in group)
        for r in group:player_groups[r["cohort_players"] if has_players else 0].append(r)
        for players in sorted(player_groups,reverse=True):
            tied=player_groups[players]
            has_battles=all(r.get("cohort_battles") is not None for r in tied)
            result.extend(sorted(tied,key=lambda r:(-r["cohort_battles"] if has_battles else 0,r["id"])))
    return result[:10]

@dataclass
class RankingSearch:
    vehicles:list
    cache:object
    fetch:object
    def __post_init__(self):
        self.index=0
        self.rows=[]
        self.missing=0
        self.stale=0
        self.source_error=None
        self.cancelled=False
    @property
    def done(self):return self.cancelled or self.index>=len(self.vehicles)
    def step(self):
        if self.done:return
        v=self.vehicles[self.index]
        # Once a transport-wide failure is observed, use cache only for the remaining IDs.
        if self.source_error:
            evidence=self.cache.get(v["id"],"stats")
        else:
            evidence=self.cache.demand(v["id"],"stats",lambda tid,kind:self.fetch(v,kind))
            if evidence.error and any(x in evidence.error.lower() for x in ("err_","policy","429","403","denied","forbidden","rate limit","transport unavailable")):
                self.source_error=evidence.error
        if self.cancelled:return
        self.index+=1
        if evidence.data is None:self.missing+=1;return
        d=evidence.data
        self.stale+=evidence.status=="stale"
        self.rows.append(vehicle_row(v)|{"differential_pp":d["differential_pp"],"status":evidence.status,"retrieved_at":evidence.retrieved_at,
            "cohort_battles":observed_count(d.get("cohort_battles")),"cohort_players":observed_count(d.get("cohort_players")),
            "overall_battles":observed_count(d.get("overall_30_day_battles")),"source_url":d.get("source_url")})
    def top(self):return ordered(self.rows)

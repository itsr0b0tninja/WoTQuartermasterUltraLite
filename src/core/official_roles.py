"""Resolve official class/role from the existing compatibility projection."""
from dataclasses import dataclass

CLASSES={"lighttank":"Light Tank","mediumtank":"Medium Tank","heavytank":"Heavy Tank","at-spg":"Tank Destroyer","spg":"SPG"}
PREFIX={"lighttank":"LT","mediumtank":"MT","heavytank":"HT","at-spg":"ATSPG","spg":"SPG"}
LABELS={"scout":"Scout","universal":"Universal","support":"Support","sniper":"Sniper","assault":"Assault","break":"Breakthrough","wheeled":"Wheeled"}
@dataclass(frozen=True)
class OfficialRole:
    vehicle_class:str
    role:str|None
    tag:str|None
    status:str

def resolve(vehicle):
    kind=str(vehicle.get("class","")).lower()
    if kind not in CLASSES:raise ValueError("Unrecognised official class")
    cls=CLASSES[kind]
    tags=vehicle.get("game_tags")
    if not isinstance(tags,list) or not all(isinstance(x,str) for x in tags):
        return OfficialRole(cls,None,None,"missing")
    roles=sorted(set(t for t in tags if t.startswith("role_")))
    if not roles:
        tier=vehicle.get("tier")
        return OfficialRole(cls,None,None,"class-only" if type(tier) is int and 1<=tier<=5 else "missing")
    if len(roles)!=1:return OfficialRole(cls,None,None,"ambiguous")
    tag=roles[0]
    if kind=="spg" and tag=="role_SPG":return OfficialRole(cls,"SPG",tag,"verified")
    prefix="role_"+PREFIX[kind]+"_"
    if kind=="spg" or not tag.startswith(prefix) or tag[len(prefix):] not in LABELS:
        return OfficialRole(cls,None,tag,"unknown")
    return OfficialRole(cls,LABELS[tag[len(prefix):]],tag,"verified")

def eligible_vehicles(cache,*,vehicle_class=None,role_tag=None,nation=None,tiers=None):
    """Reuse verified F2P eligibility and existing filters; do not infer roles."""
    for tank in cache.vehicles(researchable=True,nation=nation,tiers=tiers):
        role=resolve(tank)
        if vehicle_class is not None and role.vehicle_class!=vehicle_class:continue
        if role_tag is not None and not (role.status=="verified" and role.tag==role_tag):continue
        yield tank,role

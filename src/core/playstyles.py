"""Agreed Ultra Lite profiles, derived from Quartermaster playstyles.py v1.
The Living Project Specification sections 6.1–6.7 define the overrides.
All values are integer percentages; no player data or class preference.
"""
from copy import deepcopy
import hashlib
import json
from .database import encode, decode
from .foundation import ROLES

CATEGORIES = ("Reconnaissance","Concealment","Mobility","Firepower","Gun handling","Protection","Flexibility")
GROUPS = (
    (("view",100),),
    (("still",50),("moving",35),("firecamo",15)),
    (("power",30),("speed",25),("terrain",20),("traverse",15),("reverse",10)),
    (("dpm",30),("pen",35),("alpha",25),("burst",10)),
    (("accuracy",35),("aim",25),("bloom",25),("velocity",15)),
    (("hp",30),("hull",35),("turret",25),("side",10)),
    (("depression",35),("arc",40),("guntraverse",25)),
)
ARTILLERY=(("dpm",15),("alpha",10),("pen",5),("explosion",15),("stun",15),("accuracy",10),("aim",10),("travel",5),("arc",5),("range",5),("mobility",5))
BASELINE=dict(zip(tuple(ROLES)[:4],[(35,35,20,0,0,5,5),(15,10,35,20,15,5,0),(0,20,5,35,30,5,5),(0,0,5,30,15,40,10)]))
LABELS=dict(view="View range",still="Stationary concealment",moving="Moving concealment",firecamo="Firing concealment",power="Power-to-weight",speed="Top speed",terrain="Terrain resistance",traverse="Hull traverse",reverse="Reverse speed",dpm="Damage per minute",pen="Penetration",alpha="Alpha damage",burst="Burst damage",accuracy="Accuracy",aim="Aim time",bloom="Dispersion factors",velocity="Shell velocity",hp="Hit points",hull="Frontal hull armour",turret="Frontal turret armour",side="Side armour",depression="Gun depression",arc="Gun arc",guntraverse="Gun traverse",explosion="Explosion radius",stun="Stun duration",travel="Shell travel time",range="Range",mobility="Mobility")
PROFILE_VERSION=1
def key(name):return name.lower().replace(" ","_")
def weights(group,values):
    return dict(zip((f for f,_ in group),values))
def _profile(role,name,cats,overrides=None):
    groups={n:dict(g) for n,g in zip(CATEGORIES,GROUPS)}
    for n,vals in (overrides or {}).items():groups[n]=weights(GROUPS[CATEGORIES.index(n)],vals)
    return {"role":role,"name":name,"groups":{"Categories":dict(zip(CATEGORIES,cats)),**groups}}
def _arty(name,vals):
    return {"role":"Artillery Support","name":name,"groups":{"Artillery":weights(ARTILLERY,vals),"Mobility":dict(GROUPS[2])}}
P=[
_profile("Scout","Passive Scout",(40,45,10,0,0,0,5),{"Concealment":(75,20,5),"Mobility":(30,25,10,10,25)}),
_profile("Scout","Active Scout",(30,30,30,0,0,5,5),{"Concealment":(30,65,5),"Mobility":(30,30,15,15,10)}),
_profile("Mobile Fighter","Combat Scout",(20,20,30,15,10,5,0),{"Concealment":(35,35,30),"Mobility":(30,30,10,10,20),"Firepower":(30,20,20,30),"Gun handling":(25,25,35,15)}),
_profile("Mobile Fighter","Flanker",(5,5,35,30,20,5,0),{"Concealment":(20,50,30),"Mobility":(35,25,15,15,10),"Firepower":(20,30,35,15),"Gun handling":(20,25,40,15)}),
_profile("Fire Support","General Support",(0,10,10,40,25,10,5),{"Concealment":(40,25,35),"Mobility":(30,25,20,15,10),"Firepower":(40,30,20,10),"Gun handling":(30,25,30,15)}),
_profile("Fire Support","Concealed Sniper",(0,30,5,30,35,0,0),{"Concealment":(55,10,35),"Mobility":(25,15,15,15,30),"Firepower":(20,40,40,0),"Gun handling":(45,15,15,25)}),
_profile("Frontline Fighter","Brawler",(0,0,5,35,15,40,5),{"Mobility":(35,15,20,20,10),"Firepower":(30,30,30,10),"Gun handling":(15,35,40,10),"Protection":(35,30,20,15),"Flexibility":(20,35,45)}),
_profile("Frontline Fighter","Defensive Fighter",(0,0,5,25,10,45,15),{"Mobility":(25,10,15,20,30),"Firepower":(30,35,30,5),"Gun handling":(30,25,35,10),"Protection":(20,30,40,10),"Flexibility":(55,25,20)}),
_arty("Bombardment",(15,25,10,10,0,15,10,5,5,3,2)),
_arty("Suppression",(15,5,0,20,25,5,10,5,5,5,5))]
DEFAULT_PROFILES={key(p["name"]):p for p in P}
del P
def defaults(profile):return deepcopy(DEFAULT_PROFILES[profile])
def validate(profile,groups):
    default=DEFAULT_PROFILES.get(profile)
    if not default or not isinstance(groups,dict) or set(groups)!=set(default["groups"]):raise ValueError("Invalid profile groups")
    for name,fields in default["groups"].items():
        values=groups[name]
        if not isinstance(values,dict) or set(values)!=set(fields) or any(type(n) is not int or not 0<=n<=100 for n in values.values()) or sum(values.values())!=100:
            raise ValueError(name+" must total 100%, using whole percentages")
    return {"role":default["role"],"name":default["name"],"groups":deepcopy(groups)}
def digest(profile):
    return hashlib.sha256(json.dumps([PROFILE_VERSION,profile],sort_keys=True,separators=(",",":")).encode()).hexdigest()
class Profiles:
    def __init__(self,db):self.db=db
    def get(self,profile):
        with self.db.transaction(write=False) as conn:
            row=conn.execute("SELECT payload FROM scoring_profiles WHERE profile=?",(profile,)).fetchone()
        return validate(profile,decode(row[0])) if row else defaults(profile)
    def save(self,profile,groups):
        p=validate(profile,groups)
        with self.db.transaction() as conn:
            row=conn.execute("SELECT payload FROM scoring_profiles WHERE profile=?",(profile,)).fetchone()
            old=validate(profile,decode(row[0])) if row else defaults(profile)
            if digest(old)==digest(p):return False
            conn.execute("INSERT OR REPLACE INTO scoring_profiles VALUES (?,?)",(profile,encode(groups)))
            conn.execute("DELETE FROM suitability_scores WHERE profile=?",(profile,))
        return True
    def reset(self,profile):
        defaults(profile) # validate identity even when the stored value is corrupt
        with self.db.transaction() as conn:
            changed=conn.execute("DELETE FROM scoring_profiles WHERE profile=?",(profile,)).rowcount
            conn.execute("DELETE FROM suitability_scores WHERE profile=?",(profile,))
        return bool(changed)

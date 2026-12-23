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

# Explanatory playstyle guidance, never used by the ranking engine.
# Based on the official vehicle-types guide and 2.4 light-tank role update:
# https://worldoftanks.eu/en/content/guide/game-mechanics-and-achievements/vehicle-types-and-functions/
# https://worldoftanks.eu/en/news/general-news/2-4-lt-roles-rebalance/
# Tags remain the authoritative shared-database identifiers; not custom roles.
ROLE_DESCRIPTIONS={
    "role_LT_scout":"Spot for your team. Use concealment, view range and mobility to gather information; avoid trading shots with stronger tanks.",
    "role_LT_support":"Combine mobility with stronger firepower. Help allies from the flank, relocate quickly and exploit brief damage opportunities.",
    "role_LT_universal":"A versatile light tank. Alternate reconnaissance, supporting fire and flanking as the fight changes.",
    "role_LT_wheeled":"Use speed and agility to scout actively, maintain distance and escape danger; avoid stationary fights.",
    "role_MT_universal":"A versatile medium tank. Balance mobility, firepower and protection, switching between supporting, flanking and defending.",
    "role_MT_sniper":"Use accuracy and ranged fire from safer positions. Avoid prolonged close-range trades where lighter protection is a disadvantage.",
    "role_MT_assault":"Use stronger protection and firepower in closer engagements, supporting frontline allies and challenging enemy tanks.",
    "role_MT_support":"Provide supporting or burst fire from favourable positions. Strike distracted opponents and relocate rather than leading the assault.",
    "role_HT_assault":"Fight on the frontline using armour and substantial firepower. Anchor positions and trade carefully at close range.",
    "role_HT_break":"Use mobility together with protection to spearhead pushes, exploit openings and shift the attack when needed.",
    "role_HT_universal":"A versatile heavy tank. Balance protection, gun performance and mobility to attack or defend as the situation requires.",
    "role_HT_support":"Deliver heavy or concentrated fire while allies draw attention. Avoid absorbing sustained fire when protection is limited.",
    "role_ATSPG_sniper":"Fight from concealed or distant firing positions. Use accurate, penetrating fire and avoid exposure at close range.",
    "role_ATSPG_assault":"Use strong frontal protection and a powerful gun to support close-range advances and hold important lanes.",
    "role_ATSPG_support":"Support allied advances with powerful or burst fire from safer positions; use cover during reloads and avoid unnecessary exposure.",
    "role_ATSPG_universal":"A versatile tank destroyer. Balance firepower, mobility and protection to support allies from different positions.",
    "role_SPG":"Provide indirect fire from protected positions, disrupting enemy concentrations and supporting allies across the battlefield.",
}
CLASS_DESCRIPTIONS={
    "Light Tank":"Mobile reconnaissance and flank support; individual light tanks vary in scouting and firepower.",
    "Medium Tank":"Flexible vehicles combining mobility and firepower, with different protection and engagement range.",
    "Heavy Tank":"Frontline combat and support, with different balances of protection, movement and damage.",
    "Tank Destroyer":"Firepower-focused vehicles ranging from concealed snipers to armoured frontline support.",
    "SPG":"Indirect fire support from protected positions.",
}

def role_description(vehicle_class,tag):
    if tag=="all":
        return CLASS_DESCRIPTIONS.get(vehicle_class,"Class description unavailable.")+" Select a specific role for its playstyle; all roles are included in this filter."
    if tag=="class-only":
        return CLASS_DESCRIPTIONS.get(vehicle_class,"Class description unavailable.")+" These lower-tier vehicles have no verified individual role tag in the database."
    return ROLE_DESCRIPTIONS.get(tag,"No playstyle explanation is available for this official role yet.")

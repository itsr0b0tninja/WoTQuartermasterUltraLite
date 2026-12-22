"""Role-oriented decisions from coherent native previews, not suitability scores."""
from .module_facts import signature,number
from .official_roles import resolve

# Ordered physical characteristics, not additive weights or normalized scores.
# Intermediate upgrades must improve at least one and worsen none.
ROLE_ATTRIBUTES={
 "role_LT_scout":("still","moving","view","power","speed","reverse","terrain","traverse"),
 "role_LT_support":("burst","dpm","pen","moving","view","power","accuracy"),
 "role_LT_universal":("moving","view","power","dpm","pen","speed","accuracy"),
 "role_LT_wheeled":("speed","power","moving","view","reverse","terrain","traverse"),
 "role_MT_universal":("dpm","pen","power","accuracy","aim","view","hp","depression"),
 "role_MT_support":("burst","dpm","pen","accuracy","aim","power","view"),
 "role_MT_sniper":("accuracy","pen","velocity","still","aim","dpm","view"),
 "role_MT_assault":("turret","hull","hp","pen","dpm","depression","power"),
 "role_HT_assault":("turret","hull","hp","side","pen","alpha","dpm"),
 "role_HT_break":("power","speed","turret","hull","hp","pen","dpm"),
 "role_HT_universal":("hp","turret","hull","pen","dpm","power","depression"),
 "role_HT_support":("burst","pen","dpm","alpha","accuracy","aim","power"),
 "role_ATSPG_sniper":("accuracy","pen","velocity","still","aim","dpm"),
 "role_ATSPG_assault":("hull","hp","pen","alpha","dpm","traverse"),
 "role_ATSPG_support":("burst","pen","dpm","alpha","accuracy","aim"),
 "role_ATSPG_universal":("pen","dpm","accuracy","power","still","hp"),
 "role_SPG":("stun","explosion","range","accuracy","aim","travel","dpm"),
}
def compare(candidate,baseline,keys):
    a=candidate["attrs"];b=baseline["attrs"]
    return {k:(a[k],b[k]) for k in keys if number(a.get(k)) is not None and number(b.get(k)) is not None and abs(a[k]-b[k])>1e-8}

def select_modules(vehicle,options,current,policy,matched_gun=None):
    keys=ROLE_ATTRIBUTES.get(resolve(vehicle).tag,())
    if not keys or policy=="Minimal":return []
    baseline=next((o for o in options if signature(o["modules"])==current),None)
    if not baseline:return []
    ranked=[]
    for o in options:
        sig=signature(o["modules"])
        if not sig or sig==current:continue
        changes=compare(o,baseline,keys)
        # Missing evidence never proves improvement.
        if any(number(baseline["attrs"].get(k)) is not None and number(o["attrs"].get(k)) is None for k in keys):continue
        increases=[k for k,(a,b) in changes.items() if a>b]
        losses=[k for k,(a,b) in changes.items() if a<b]
        if not increases or (losses and policy in ("Optimal","Full")):continue
        # For a trade-off require improvement to the first differing role
        # characteristic; expose every loss. Do not infer popularity.
        if losses and next(k for k in keys if k in changes) in losses:continue
        ranked.append({**o,"improvements":increases,"tradeoffs":losses,"changes":changes,
                       "player_gun_match":matched_gun is not None and sig[-1]==matched_gun})
    def order(o):
        return (not o["player_gun_match"],tuple(-o["attrs"][k] if number(o["attrs"].get(k)) is not None else float("inf") for k in keys),
                sum(a!=b for a,b in zip(signature(o["modules"]),current)),signature(o["modules"]))
    return sorted(ranked,key=order)

def shell_type(value):
    return {"ARMOR_PIERCING":"AP","ARMOR_PIERCING_CR":"APCR","HOLLOW_CHARGE":"HEAT",
            "HIGH_EXPLOSIVE":"HE","AP":"AP","APCR":"APCR","HEAT":"HEAT","HE":"HE"}.get(str(value).upper())

def gun_ammo_match(native,pro):
    """Capacity and ordered shell type evidence; no comparison of modified
    player stats to naked module stats. A gun ID is returned only if unique."""
    from .configuration import observed
    if not pro:return None
    ammo=pro.get("ammo",[])
    types=[shell_type(a.get("type")) for a in ammo]
    if not types or None in types:return None
    capacity=sum(a["count"] for a in ammo)
    matches=set()
    for group in native.get("turret_groups",[]):
        for turret in group:
            for gun in turret.get("guns",[]):
                kinds=[shell_type(observed(s.get("shell",{}).get("kind"))) for s in gun.get("shots",[])]
                if kinds==types and observed(gun.get("maxAmmo"))==capacity:
                    mid=observed(gun.get("compactDescr"))
                    if type(mid) is int:matches.add(mid)
    return next(iter(matches)) if len(matches)==1 else None

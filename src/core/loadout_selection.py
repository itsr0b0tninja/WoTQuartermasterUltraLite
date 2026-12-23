"""Selection of measured combinations and native compatible alternatives."""
from itertools import product,permutations
import re
from .configuration_rules import effect_vector,numeric,vehicle_filter

ALIASES={
 # Tomato.gg EU equipment icon rammer.webp = native Gun Rammer family.
 "rammer":"tankRammer",
 "deluxeTurbocharger":"turbocharger","deluxeExtraHealthReserve":"extraHealthReserve",
 "deluxeImprovedRotationMechanism":"improvedRotationMechanism","deluxeImprovedSights":"improvedSights",
 "deluxeAdditionalInvisibilityDevice":"additionalInvisibilityDevice","deluxeStereoscope":"stereoscope",
 "deluxeCamouflageNet":"camouflageNet","additInvisibilityDevice":"additionalInvisibilityDevice",
 "trophyBasicImprovedRotationMechanism":"improvedRotationMechanism","trophyUpgradedImprovedRotationMechanism":"improvedRotationMechanism",
 "trophyBasicExtraHealthReserve":"extraHealthReserve","trophyUpgradedExtraHealthReserve":"extraHealthReserve",
}
def family(item):
    name=item.get("family") or item.get("internal")
    if not isinstance(name,str):return None
    # Multi-effect experimental equipment is not a same-family substitute.
    if str(item.get("internal","")).startswith("modernized"):return re.sub(r"[123]$","",item["internal"])
    return ALIASES.get(name,re.sub(r"_tier[1-4]$","",name))

def measured_rows(table):
    rows=table.get("rows",[]) if isinstance(table,dict) else []
    rows=[r for r in rows if type(r.get("adjusted_wr_pp")) in (int,float) and type(r.get("usage_pct")) in (int,float)]
    return sorted(rows,key=lambda r:(r["adjusted_wr_pp"]<=0,-r["usage_pct"],-r.get("battles",0),tuple(r["items"])))

def identity_key(value):
    return re.sub(r"[^a-z0-9]","",str(value).casefold())

def resolve_equipment_ids(row,items):
    """Recognise native variant IDs, exact English names and family IDs.
    Ambiguous display labels may resolve only when all candidates share a family."""
    lookup={}
    for item in items:
        f=family(item)
        if not f:continue
        for key in (item.get("internal"),item.get("name"),re.sub(r"\s+Class\s+[1-4]$","",item.get("name") or "",flags=re.I),f):
            if key:lookup.setdefault(identity_key(key),set()).add(f)
    for key,f in ALIASES.items():
        if any(family(i)==f for i in items):lookup.setdefault(identity_key(key),set()).add(f)
    result=[]
    keys=row.get("item_keys") or row["items"]
    for key,label in zip(keys,row["items"]):
        values=lookup.get(identity_key(key),set())
        if not values:values=lookup.get(identity_key(label),set())
        if len(values)!=1:return None
        result.append(next(iter(values)))
    return result

def fitted_combinations(row,items,entries,vehicle,slots,category):
    """Exact source family/ID mapping and observed slot legality. No arbitrary
    substitute families, no claim of fit when reference evidence is absent."""
    from .configuration import compatible
    names=resolve_equipment_ids(row,items) if category=="equipment" else row.get("item_keys") or row["items"]
    if not names or len(set(names))!=len(names):return
    allowed={(e["slot"],e["item_id"]) for e in entries if e["category"]==category and e["allowed"]}
    indices=sorted({s for s,i in allowed})
    if len(names)!=len(indices):return
    byname=[[x for x in items if (family(x) if category=="equipment" else x["internal"])==n and vehicle_filter(x.get("filter"),vehicle) is not False] for n in names]
    if any(not a for a in byname):return
    for selection in product(*byname):
        if any(not compatible(a,b) for i,a in enumerate(selection) for b in selection[i+1:]):continue
        for arrangement in permutations(selection):
            if not all((s,i["id"]) in allowed for s,i in zip(indices,arrangement)):continue
            yield [{**i,"slot":s,"slot_categories":slots.get(s,[]),"vehicle_class":vehicle.get("class"),"family":family(i)} for s,i in zip(indices,arrangement)]

# Compare actual effect magnitude against neutral for the same functional
# family, preserving native effect identity. Deliberately reject incomparable
# effects as evidence of superiority, rather than summing different benefits.
def strength(item):
    result={}
    for e in effect_vector(item,item.get("slot_categories",[])):
        n=e.get("name");v=numeric(e.get("value"));typ=e.get("type")
        if not n or v is None:continue
        name=n.replace("Deluxe","")
        key=(name,typ,1 if v> (1 if typ in ("mul","classMul") else 0) else -1)
        if typ in ("mul","classMul"):
            result[key]=abs(v-1)
        elif typ=="add":result[key]=abs(v)
    return result

def dominates(a,b):
    x=strength(a);y=strength(b)
    return bool(x and set(y)<=set(x) and all(x[k]>=v-1e-6 for k,v in y.items()) and any(x[k]>v+1e-6 for k,v in y.items()))

def build_order(builds):
    # Pareto fronts within a single observed combination, then deterministic
    # slot/ID tie break; never add unrelated physical effect magnitudes.
    def better(a,b):
        x={family(i):i for i in a};y={family(i):i for i in b}
        return set(x)==set(y) and all(strength(x[k])==strength(y[k]) or dominates(x[k],y[k]) for k in x) and any(dominates(x[k],y[k]) for k in x)
    remaining=list(builds)
    while remaining:
        front=[a for a in remaining if not any(better(b,a) for b in remaining)]
        if not front:front=remaining
        front.sort(key=lambda a:tuple(i["id"] for i in a))
        yield from front
        ids={id(a) for a in front};remaining=[a for a in remaining if id(a) not in ids]

def choose_build(table,items,entries,vehicle,slots,category):
    for row in measured_rows(table):
        builds=list(fitted_combinations(row,items,entries,vehicle,slots,category))
        if builds:return row,builds
    return None,[]

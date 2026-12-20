"""Interpret captured rule trees, preserving source nodes and currencies.

A calculated KPI projection is an advisor model, not a claim about an unseen
server combination. Unsupported/conditional effects stay visible.
"""
from collections import defaultdict
from math import isfinite
import re

def children(value):
    return {x["name"]:x.get("data") for x in value.get("children",[]) if isinstance(x,dict)} if isinstance(value,dict) else {}

def nodes(value,name):
    return [x.get("data") for x in value.get("children",[]) if x.get("name")==name] if isinstance(value,dict) else []

def words(value):
    return value.split() if isinstance(value,str) else value if isinstance(value,list) else []

def ids(value):
    return [int(v) for v in str(value).split() if v.isdecimal()]

def numeric(value):
    try:
        if isinstance(value,bool):return None
        v=float(value)
        return v if isfinite(v) else None
    except (ValueError,TypeError):return None

def kpis(definition):
    result=[]
    for x in (definition.get("kpi") or {}).get("children",[]):
        raw=x.get("data");d=children(raw)
        if x["name"]=="aggregateMul":
            # Preserve repeated class-specific subnodes instead of flattening the
            # native presentation's consolidated min/max range.
            for sub in nodes(raw,"mul"):
                q=children(sub);result.append({"type":"classMul","group":d.get("name"),**q})
        else:result.append({"type":x["name"],**d})
    return result

def currency(value):
    if type(value) is int and value>=0:return {"credits":value}
    if not isinstance(value,dict) or type(value.get("value")) is not int or value["value"]<0:return None
    parts=value.get("children",[])
    return {parts[0]["name"]:value["value"]} if len(parts)==1 else None

def vehicle_filter(rule,vehicle):
    """Evaluate the documented include/exclude vehicle filters, three-valued.
    Multiple vehicle entries are alternatives; tags=any, mandatoryTags=all.
    Unknown fields cannot become a positive compatibility claim.
    """
    if not rule:return True
    tags=vehicle.get("game_tags");tier=vehicle.get("tier")
    if not isinstance(tags,list) or not tags or type(tier) is not int:return None
    tags=set(tags)
    def one(raw):
        q=children(raw)
        if set(q)-{"minLevel","maxLevel","tags","mandatoryTags"}:return None
        if "minLevel" in q and tier<q["minLevel"]:return False
        if "maxLevel" in q and tier>q["maxLevel"]:return False
        if "tags" in q and not tags.intersection(words(q["tags"])):return False
        if "mandatoryTags" in q and not set(words(q["mandatoryTags"])).issubset(tags):return False
        return True
    def group(raw):
        if not isinstance(raw,dict):return None
        vs=nodes(raw,"vehicle")
        if len(vs)!=len(raw.get("children",[])) or not vs:return None
        x=[one(v) for v in vs]
        return True if True in x else None if None in x else False
    o=children(rule)
    if set(o)-{"include","exclude"}:return None
    inc=group(o["include"]) if "include" in o else True
    exc=group(o["exclude"]) if "exclude" in o else False
    return False if inc is False or exc is True else True if inc is True and exc is False else None

# attr, multiplier direction (inverse for times), additive direction, unit
# For negative desirability attributes (accuracy, aim and bloom) use signed values.
MAP={
 "vehicleCircularVisionRadius":(("view",),False,1), "vehicleGunAimSpeed":(("aim",),True,-1),
 "vehicleGunShotFullDispersion":(("accuracy",),False,-1), "vehicleGunShotDispersion":(("bloomm","bloomh","bloomt"),False,-1),
 "vehicleGunShotDispersionChassisMovement":(("bloomm",),False,-1),
 "vehicleGunShotDispersionChassisRotation":(("bloomh",),False,-1),
 "vehicleGunShotDispersionTurretRotation":(("bloomt",),False,-1),
 "vehicleGunReloadTime":(("dpm",),True,0), "vehicleStrength":(("hp",),False,1),
 "vehicleEnginePower":(("power",),False,0), "vehicleAllGroundRotationSpeed":(("traverse",),False,1),
 "vehicleTurretOrCuttingRotationSpeed":(("guntraverse",),False,1), "vehicleTurretRotationSpeed":(("guntraverse",),False,1),
 "vehicleForwardMaxSpeed":(("speed",),False,1),"vehicleBackwardMaxSpeed":(("reverse",),False,1),
 "vehicleCamouflage":(("still","moving"),False,0),"vehicleInvisibilityAfterShot":(("firecamo",),False,0),
 "allShellDamage":(("alpha",),False,1),"allShellsVelocity":(("velocity",),False,1),
 "standardShellPenetration":(("pen",),False,1),"standardShellVelocity":(("velocity",),False,1),
 "gunDepression":(("depression",),False,1),
}

def effect_vector(item,slot_categories=()):
    for e in item.get("effects",[]):
        e=dict(e)
        if e.get("type")=="classMul" and item.get("vehicle_class") not in words(e.get("vehicleTypes")):continue
        if set(slot_categories)&set(item.get("categories",[])) and e.get("specValue") is not None:e["value"]=e["specValue"]
        yield e

def project(attrs,items):
    """Compose explicitly mapped ordinary KPI multipliers and additions.
    Conditional, aggregate, complex gun, crew and unit-ambiguous effects are
    retained separately. This is a model for choosing fits, not live stat proof.
    """
    factors=defaultdict(lambda:1.);adds=defaultdict(float);unsupported=set()
    for item in items:
        for e in effect_vector(item,item.get("slot_categories",[])):
            name=e.get("name");m=MAP.get(name);v=numeric(e.get("value"))
            if e.get("type")=="classMul" and name in ("vehicleCamouflage","vehicleStillCamouflage") and v is not None:
                # Published class-specific concealment KPI is a percentage-point
                # addition, not a relative multiplier (checked against isolated
                # native effect samples). Nets only change stationary concealment.
                delta=(v-1)*100
                if name=="vehicleStillCamouflage" and not item.get("stationary"):continue
                adds["still"]+=delta
                if name=="vehicleCamouflage":adds["moving"]+=delta
                if numeric(attrs.get("still")) and numeric(attrs.get("firecamo")) is not None:adds["firecamo"]+=delta*attrs["firecamo"]/attrs["still"]
                continue
            if name in ("vehicleStillCircularVisionRadius","vehicleStillCircularVisionRadiusDeluxe") and v is not None:
                if item.get("stationary") and e.get("type")=="mul":factors["view"]*=v
                continue
            if not m or v is None or e.get("vehicleTypes") or e.get("type") not in ("mul","add"):
                if name:unsupported.add(name)
                continue
            fields,inverse,sign=m
            if e["type"]=="mul" and v>0:
                for f in fields:factors[f]*=(1/v if inverse else v)
            elif e["type"]=="add" and sign:
                for f in fields:adds[f]+=v*sign
            else:unsupported.add(name)
    result=dict(attrs)
    for f in factors.keys()|adds.keys():
        if numeric(attrs.get(f)) is not None:result[f]=attrs[f]*factors[f]+adds[f]
    # Alpha and DPM are related; do not invent reload changes for multi-gun modes.
    return result,sorted(unsupported)

def merit(attrs,items,weights):
    projected,_=project(attrs,items);total=0.
    for field,w in weights.items():
        fs=("bloomm","bloomh","bloomt") if field=="bloom" else (field,)
        values=[(projected[f]-attrs[f])/abs(attrs[f]) for f in fs if numeric(attrs.get(f)) not in (None,0) and numeric(projected.get(f)) is not None]
        if values:total+=w*sum(values)/len(values)
    return total

class FieldTrees:
    def __init__(self,definitions):
        self.byid={r.get("id"):r for r in definitions}
        self.byname=defaultdict(list)
        for r in definitions:
            if r["area"]=="field_modifications":self.byname[r["name"]].append(r)
    def find(self,name,suffix,member=None):
        rows=[r for r in self.byname.get(name,[]) if r["member"].endswith(suffix)]
        if member:
            exact=[r for r in rows if r["member"]==member]
            if len(exact)==1:return children(exact[0]["definition"])
        # Canonical common definitions; prefer exact per-vehicle file when given.
        common=[r for r in rows if "/veh_skill_configs/" not in r["member"] and not r["member"].endswith("/field_modifications.xml")]
        if len(common)==1:return children(common[0]["definition"])
        if len(rows)==1:return children(rows[0]["definition"])
        return None
    def price(self,name,tier):
        q=self.find(name,"/prices.xml")
        return currency(q.get("level_"+str(tier))) if q else None
    def plan(self,vehicle,tree,weights,attrs):
        tier=vehicle["tier"]
        if tier<6:return {"status":"not_applicable","steps":[],"effects":[],"xp":0,"credits":0,"slot":None}
        if not tree:return {"status":"unavailable","steps":[],"effects":[],"xp":None,"credits":None,"slot":None}
        d=children(tree["definition"]);member=tree["member"];steps=[];effects=[];unknown=[];totals=defaultdict(int);slot=None
        specific=member.replace("_tree.xml","_modifications.xml") if tier==11 else None
        eligible=[]
        for raw in nodes(d.get("steps"),"step"):
            s=children(raw);fit=vehicle_filter(s.get("vehicleFilter"),vehicle)
            if fit is False:continue
            if fit is None:unknown.append("Step "+str(s.get("id"))+" applicability");continue
            eligible.append(s)
        valid={s["id"] for s in eligible}
        for s in eligible:
            action=children(s.get("action"));typ=action.get("type");name=action.get("value")
            price=self.price(s.get("price"),tier)
            row={"id":s["id"],"level":s.get("level"),"type":typ,"name":name,"node_type":s.get("type"),"unlocks":[n for n in ids(s.get("unlocks")) if n in valid],"cost":price,"effects":[]}
            if price is None:unknown.append("Step "+str(s["id"])+" price")
            else:
                for k,v in price.items():totals[k]+=v
            if typ=="modification":
                mod=self.find(name,"modifications.xml",specific)
                if mod is None:unknown.append(name+" definition")
                else:row["effects"]=kpis(mod);row["label"]=mod.get("locName") if isinstance(mod.get("locName"),str) else name
            elif typ=="pair_modification":
                pair=self.find(name,"/pairs.xml");choices=[]
                if pair:
                    for side in ("first","second"):
                        ch=children(pair.get(side));m=self.find(ch.get("name"),"modifications.xml")
                        q=self.price(ch.get("price"),tier)
                        if m is None or q is None:unknown.append(name+" "+side);continue
                        es=kpis(m);choices.append({"name":ch["name"],"label":m.get("locName"),"effects":es,"cost":q,"merit":merit(attrs,[{"effects":es}],weights)})
                row["choices"]=choices;row["choice"]=max(choices,key=lambda x:x["merit"]) if choices and max(x["merit"] for x in choices)>0 else None
                if row["choice"]:
                    row["effects"]=row["choice"]["effects"]
                    for k,v in row["choice"]["cost"].items():totals[k]+=v
            elif typ=="feature" and name=="roleSlot":slot={"step":s["id"],"level":s.get("level"),"cost":price}
            elif typ!="feature":unknown.append(str(typ))
            if row["effects"]:effects.append({"effects":row["effects"]})
            steps.append(row)
        return {"status":"reference_plan" if not unknown else "partial","steps":steps,"effects":effects,
                "tree":tree["name"],"root":d.get("rootStep"),"source":member,"xp":totals["xp"] if not unknown else None,"credits":totals["credits"] if not unknown else None,
                "slot":slot,"unknown":unknown}

def field_budget(plan,vehicle_state,credit_budget,combat_xp,free_xp,spent_credits=0):
    """Ordered incremental field plan using verified state when available.

    With missing current unlock/selection state, produce only a conservative
    from-zero forecast; never advise rebuying already-owned modifications.
    Tier XI has a graph, not the generic VI–X linear sequence.
    """
    if plan.get("status")=="not_applicable":return {"status":"not_applicable","steps":[]}
    if plan.get("status")!="reference_plan":return {"status":"reference_unavailable","steps":[]}
    if not vehicle_state or vehicle_state.get("inventory_id") is None or vehicle_state.get("elite") is not True:
        return {"status":"elite_or_ownership_unverified","steps":[]}
    if any(type(x) is not int or x<0 for x in (credit_budget,combat_xp,free_xp,spent_credits)):
        return {"status":"balances_unavailable","steps":[]}
    observed=vehicle_state.get("field_modification_status")
    known=isinstance(observed,dict) and isinstance(observed.get("unlocked_steps"),list) and isinstance(observed.get("choices"),dict)
    byid={s["id"]:s for s in plan["steps"]}
    if known and (any(type(i) is not int or i not in byid for i in observed["unlocked_steps"]) or
                  any(not str(k).isdigit() or int(k) not in byid or not isinstance(v,str) for k,v in observed["choices"].items())):known=False
    if known and any(int(k) not in observed["unlocked_steps"] or
                     v not in {c["name"] for c in byid[int(k)].get("choices",[])}
                     for k,v in observed["choices"].items()):known=False
    unlocked=set(observed["unlocked_steps"]) if known else set()
    choices=observed["choices"] if known else {}
    credit=max(0,credit_budget-spent_credits);xp=combat_xp;fxp=free_xp
    selected=[];done=set();root=plan.get("root")
    while True:
        reachable={root}|{n for i in unlocked for n in byid[i]["unlocks"]}
        changed=False
        for s in plan["steps"]:
            i=s["id"]
            if i in done or i not in reachable and i not in unlocked:continue
            # XI final node has additional progression conditions not represented
            # by an ordinary adjacent edge: do not forecast it before all other
            # nodes have been unlocked.
            if s.get("node_type")=="final" and len(unlocked)<len(byid)-1 and i not in unlocked:continue
            done.add(i)
            quote=s["cost"] if i not in unlocked else {}
            if quote is None or set(quote)-{"credits","xp"}:continue
            x=quote.get("xp",0);c=quote.get("credits",0)
            if x>xp+fxp or c>credit:continue
            used=min(xp,x);xp-=used;fxp-=x-used;credit-=c
            if i not in unlocked:
                unlocked.add(i);changed=True
                selected.append({"id":i,"name":s["name"],"kind":"unlock","credits":c,"combat_xp":used,"free_xp":x-used})
            choice=s.get("choice")
            if choice and choices.get(str(i)) is None:
                q=choice["cost"];c=q.get("credits",0);x=q.get("xp",0)
                if not set(q)-{"credits","xp"} and c<=credit and x<=xp+fxp:
                    used=min(xp,x);xp-=used;fxp-=x-used;credit-=c
                    selected.append({"id":i,"name":choice["name"],"kind":"choose","credits":c,"combat_xp":used,"free_xp":x-used})
        if not changed:break
    return {"status":"known_state" if known else "from_zero_forecast","steps":selected,
            "credits":max(0,credit_budget-spent_credits)-credit,"combat_xp":combat_xp-xp,"free_xp":free_xp-fxp}

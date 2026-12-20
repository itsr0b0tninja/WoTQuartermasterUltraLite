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
    if type(value) in (int,float):return value if isfinite(value) else None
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
 "vehicleCamouflage":(("still","moving","firecamo"),False,0),"vehicleInvisibilityAfterShot":(("firecamo",),False,0),
 "allShellDamage":(("alpha",),False,1),"allShellsVelocity":(("velocity",),False,1),
 "standardShellPenetration":(("pen",),False,1),"standardShellVelocity":(("velocity",),False,1),
 "gunDepression":(("depression",),False,-1),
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
    factors=defaultdict(lambda:1.);adds=defaultdict(float);unsupported=set();shot_factor=1.
    for item in items:
        for e in effect_vector(item,item.get("slot_categories",[])):
            name=e.get("name");m=MAP.get(name);v=numeric(e.get("value"))
            if name=="vehicleInvisibilityAfterShot" and e.get("type")=="mul" and v is not None and v>0:
                shot_factor*=v
                continue
            field_camo=item.get("source")=="field" and name=="vehicleCamouflage" and e.get("type")=="mul"
            if (e.get("type")=="classMul" or field_camo) and name in ("vehicleCamouflage","vehicleStillCamouflage","vehicleStillCamouflageDeluxe") and v is not None:
                # Published class-specific concealment KPI is a percentage-point
                # addition, not a relative multiplier (checked against isolated
                # native effect samples). Nets only change stationary concealment.
                delta=(v-1)*100
                if name in ("vehicleStillCamouflage","vehicleStillCamouflageDeluxe") and not item.get("stationary"):continue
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
    if numeric(result.get("firecamo")) is not None:result["firecamo"]*=shot_factor
    # Alpha and DPM are related; do not invent reload changes for multi-gun modes.
    return result,sorted(unsupported)

def configured_projection(attrs,items,mechanics,layout):
    """Reference-only combined projection. Absolute native terms are applied
    using the observed mass/cycle; an ordinary crew-efficiency coefficient
    is calibrated against raw vs calculated game parameters. Never claim
    server-exact stacking; special mechanisms use separate observed cycles.
    """
    from .suitability import ballistic,heat_rate
    crew_bonus=0.;reload_factor=1.;reload_add=0.;clip_add=0.;power_add=0.;mass_add=0.;camo_perk=0.;ordinary=[];unknown=set()
    clip=mechanics.get('clip') or [];magazine=len(clip)==2 and type(clip[0]) is int and clip[0]>1
    mode=mechanics.get('mode','unknown' if mechanics.get('special') else 'magazine' if magazine else 'single')
    heat_changed=False;heat_cool=1.;heat_delay=0.;heat_unknown=False
    cycle_valid=mode!='unknown' and len(clip)==2 and numeric(mechanics.get('reload')) is not None and mechanics['reload']>0
    for item in items:
        es=[]
        if item.get('category')=='equipment':
            mass=numeric(item.get('weight_kg'))
            if mass is None or mass<0:unknown.add('equipment mass unavailable: '+str(item.get('name',item.get('id','unknown'))))
            else:mass_add+=mass/1000
        for e in effect_vector(item,item.get('slot_categories',[])):
            name=e.get('name');v=numeric(e.get('value'));typ=e.get('type')
            if name=='crewLevel' and v is not None:
                if typ=='mul':crew_bonus+=(v-1)*100
                elif typ=='add':crew_bonus+=v
                else:unknown.add(name)
            elif name=='vehicleCamouflage' and e.get('crew_perk')=='camouflage' and typ=='mul' and v is not None:
                camo_perk+=v-1
            elif name in ('vehicleGunReloadTime','magazineGunReloadSpeed','reloadTimeInClip') and v is not None:
                if not cycle_valid:unknown.add(name+' (special/unknown cycle)');continue
                if name=='magazineGunReloadSpeed' and mode not in ('magazine','continuous'):continue
                if name=='reloadTimeInClip' and mode in ('magazine','continuous') and typ=='add':clip_add+=v
                elif name!='reloadTimeInClip' and typ=='mul' and v>0:reload_factor*=v
                elif name!='reloadTimeInClip' and typ=='add':reload_add+=v
                else:unknown.add(name)
            elif name=='vehicleEnginePower' and typ=='add' and v is not None:power_add+=v
            elif name in ('gunTraverse','turretTraverse','standardShellDamage','nonHEShellDamage','basicShellDamage'):
                # Native signs and shell-specific modes must be reconciled before
                # mapping to the generic scored primary-shell and arc attributes.
                unknown.add(name)
            elif mode=='heat' and name in ('temperatureGunCoolingDelay','temperatureGunCoolingPerSec','coolingPerSec') and v is not None:
                heat_changed=True
                if name=='temperatureGunCoolingDelay' and typ=='add':heat_delay+=v
                elif name in ('temperatureGunCoolingPerSec','coolingPerSec') and typ=='mul' and v>0:heat_cool*=v
                else:heat_unknown=True;unknown.add(name+' (unsupported heat modification)')
            elif item.get('source')=='field' and item.get('tier11') and typ=='add' and name in ('vehicleGunAimSpeed','vehicleGunShotFullDispersion','vehicleTurretOrCuttingRotationSpeed','vehicleAllGroundRotationSpeed') and v is not None:
                # Tier XI definitions modify raw descriptor units; transform
                # those additions to the captured baseline parameter units.
                scale=(mechanics.get('raw_scales') or {}).get(name)
                if scale is None:unknown.add(name+' (raw scale unavailable)')
                else:es.append({**e,'value':v*scale})
            else:es.append(e)
        ordinary.append({**item,'effects':es,'slot_categories':[]})
    # Manticore calibration: the native .008 per perk level contributes
    # .00792 of baseline concealment; total crew bonus boosts ONLY this
    # perk contribution. Do not multiply exhaust/paint/field point additions.
    if camo_perk:
        ordinary.append({'effects':[{'name':'vehicleCamouflage','type':'mul',
                         'value':1+camo_perk*.99*(1+crew_bonus/100)}]})
    out,missing=project(attrs,ordinary);unknown.update(missing)
    # Baseline already contains commander contribution for non-commander
    # seats. Incremental coefficients calibrated to the supplied Manticore
    # BIA (+5) and food (+10) observations and later special-mechanic samples;
    # coefficients remain provisional to the last display digit.
    def factor(role):
        seats=[x for x in layout if role in [x['role']]+x.get('secondary',[])]
        if not seats:return 1.
        return 1+crew_bonus*sum(.0043 if x['role']=='commander' else .00454 for x in seats)/len(seats)
    if crew_bonus and layout:
        for f,role,inverse in (('view','commander',False),('accuracy','gunner',True),('aim','gunner',True),
                               ('guntraverse','gunner',False),('traverse','driver',False),('terrain','driver',True)):
            if numeric(out.get(f)) is not None:out[f]*=(1/factor(role) if inverse else factor(role))
        if cycle_valid:reload_factor/=factor('loader')
        else:unknown.add('crewLevel (special/unknown reload cycle)')
    elif crew_bonus:unknown.add('crewLevel (missing layout)')
    weight=numeric(mechanics.get('weight'))
    engine=numeric(mechanics.get('engine_power'))
    if weight and weight>0:
        out['weight']=weight+mass_add
        if engine is not None and engine>0 and numeric(attrs.get('power')) not in (None,0):
            # Apply native engine multipliers first, then absolute horsepower,
            # then the complete installed fit mass. Game display uses whole hp.
            ratio=out['power']/attrs['power']
            engine=round(engine*ratio+power_add)
            out['engine_power']=engine
            if mass_add or power_add or ratio!=1:out['power']=engine/out['weight']
        elif numeric(out.get('power')) is not None:
            out['power']=(out['power']*weight+power_add)/out['weight']
            if mass_add or power_add:unknown.add('engine power inferred from base specific power')
        elif mass_add or power_add:unknown.add('engine power unavailable')
    elif mass_add or power_add:unknown.add('vehicle mass unavailable')
    radio=numeric(mechanics.get('radio'))
    if radio is not None:
        out['radio']=radio*factor('radioman') if layout else radio
    if cycle_valid and numeric(out.get('alpha')) is not None and numeric(attrs.get('dpm')) is not None:
        n=clip[0];interval=numeric(clip[1]) or 0
        reload=mechanics['reload']*reload_factor+reload_add
        details=dict(mechanics.get('details') or {})
        if mode in ('single','magazine','continuous'):
            duration=reload+(n-1)*(interval+clip_add)
            old=mechanics['reload']+(n-1)*interval
        elif mode in ('autoreload','double','twin','heat'):
            n=1;duration=reload;old=mechanics['reload']
        else:duration=old=0
        if mode=='autoreload':
            times=[t*reload_factor+reload_add for t in mechanics['auto_reload']]
            details['auto_reload']=times
            mag=mechanics['magazine']
            details['magazine']=[sum(times),*mag[1:]]
        elif mode=='double':
            times=[t*reload_factor+reload_add for t in mechanics['reloads']]
            details['reload_modes']=times
            details['magazine']=[sum(times),*mechanics['magazine'][1:]]
        elif mode=='twin':
            details['reload_modes']=[t*reload_factor+reload_add for t in mechanics['reloads']]
        elif mode=='magazine':
            details['magazine']=[reload,interval+clip_add,n]
        if n>0 and duration>0 and interval+clip_add>=0:
            if mode=='heat':
                # Heat-controlled rate is independent of belt loading; only
                # damage changes can be applied without cooling-cycle evidence.
                if heat_changed:
                    h=mechanics.get('heat') or {}
                    rate=heat_rate(h['heat_per_round'],h['cooling_per_second']*heat_cool,
                                   h['delay']+heat_delay,details.get('continuous_rate')) if h and not heat_unknown else None
                    if rate is None:
                        out['dpm']=None;details.pop('rate',None)
                        unknown.add('heat cycle parameters unavailable')
                    else:out['dpm']=out['alpha']*rate;details['rate']=rate
                elif attrs.get('alpha'):out['dpm']=attrs['dpm']*out['alpha']/attrs['alpha']
            elif duration!=old or out['alpha']!=attrs.get('alpha'):
                out['dpm']=out['alpha']*n*60/duration
            out['reload']=reload
            if mode!='heat' and out['alpha'] and (duration!=old or out['alpha']!=attrs.get('alpha')):details['rate']=n*60/duration
            if mode in ('magazine','continuous') and clip_add and interval+clip_add>0 and numeric(out.get('burst')) is not None:
                out['burst']=out['alpha']*min(n,1+int(5/(interval+clip_add)))
            elif numeric(out.get('burst')) is not None and attrs.get('alpha'):out['burst']*=out['alpha']/attrs['alpha']
        else:unknown.add('reload cycle invalid')
        # Alternate parameter series share the same equipment and crew rules.
        for key,attr,sign in (('aim_modes','aim',-1),('dispersion_modes','accuracy',-1),('guntraverse_modes','guntraverse',1)):
            if details.get(key) and attrs.get(attr):
                ratio=out[attr]/attrs[attr]
                details[key]=[v*ratio for v in details[key]]
        if numeric(details.get('cooling')) is not None:details['cooling']/=factor('gunner')
        if numeric(details.get('turbo_engine_power')) is not None and engine:
            # Same engine modifiers are applied to both engines; absolute adds
            # are not inferred as a relative multiplier.
            ratio=project(attrs,ordinary)[0]['power']/attrs['power']
            details['turbo_engine_power']=round(details['turbo_engine_power']*ratio+power_add)
            if weight and (mass_add or power_add or ratio!=1):details['turbo_power']=details['turbo_engine_power']/out['weight']
        for key in ('turbo_speeds','salvo_speeds'):
            if key in details:details[key]=[v+out[f]-attrs[f] for v,f in zip(details[key],('speed','reverse'))]
        # Do not insert nested structures into scored numeric attributes.
        for key,value in details.items():
            if numeric(value) is not None:out[key]=value
            elif isinstance(value,list):
                for i,v in enumerate(value):
                    if numeric(v) is not None:out[f'{key}_{i}']=v
            elif isinstance(value,dict):
                for k,v in value.items():
                    if numeric(v) is not None:out[f'{key}_{k}']=v
    if numeric(out.get('velocity')) is not None and out.get('velocity')!=attrs.get('velocity'):
        r,t=ballistic(out['velocity'],mechanics.get('gravity'),mechanics.get('elevation'))
        if r is not None:out['range']=r;out['travel']=-t if t is not None else None
    for f in ('still','moving','firecamo'):
        if numeric(out.get(f)) is not None:out[f]=min(100,max(0,out[f]))
    return out,sorted(unknown)

def configured_merit(attrs,items,weights,mechanics,layout):
    projected,_=configured_projection(attrs,items,mechanics,layout)
    return relative_merit(attrs,projected,weights)

def relative_merit(attrs,projected,weights):
    total=0.
    for field,w in weights.items():
        if not w:continue
        fs=('bloomm','bloomh','bloomt') if field=='bloom' else (field,)
        vals=[(projected[f]-attrs[f])/abs(attrs[f]) for f in fs if numeric(attrs.get(f)) not in (None,0) and numeric(projected.get(f)) is not None]
        if vals:total+=w*sum(vals)/len(vals)
    return total


def merit(attrs,items,weights):
    projected,_=project(attrs,items);total=0.
    for field,w in weights.items():
        if not w:continue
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
                else:
                    row["effects"]=kpis(mod)
                    # Tier XI mechanics sometimes label the KPI simply 'value'.
                    # Recover the exact modifier path instead of dropping it.
                    if tier==11:
                        for e in row["effects"]:
                            if e.get("name")!="value":continue
                            modifiers=nodes(mod.get("modifiers"),e["type"])
                            paths=[children(q).get("name") for q in modifiers]
                            mapping={"miscAttrs/temperatureGun/coolingDelay":"temperatureGunCoolingDelay",
                                     "miscAttrs/temperatureGun/coolingPerSec":"temperatureGunCoolingPerSec"}
                            if len(paths)==1 and paths[0] in mapping:e["name"]=mapping[paths[0]]
                    row["label"]=mod.get("locName") if isinstance(mod.get("locName"),str) else name
            elif typ=="pair_modification":
                pair=self.find(name,"/pairs.xml");choices=[]
                if pair:
                    for side in ("first","second"):
                        ch=children(pair.get(side));m=self.find(ch.get("name"),"modifications.xml")
                        q=self.price(ch.get("price"),tier)
                        if m is None or q is None:unknown.append(name+" "+side);continue
                        es=kpis(m);choices.append({"name":ch["name"],"label":m.get("locName"),"effects":es,"cost":q,"merit":merit(attrs,[{"effects":es,"source":"field","vehicle_class":vehicle.get("class")}],weights)})
                row["choices"]=choices;row["choice"]=max(choices,key=lambda x:x["merit"]) if choices and max(x["merit"] for x in choices)>0 else None
                if row["choice"]:
                    row["effects"]=row["choice"]["effects"]
                    for k,v in row["choice"]["cost"].items():totals[k]+=v
            elif typ=="feature" and name=="roleSlot":slot={"step":s["id"],"level":s.get("level"),"cost":price}
            elif typ!="feature":unknown.append(str(typ))
            if row["effects"]:effects.append({"effects":row["effects"],"source":"field","vehicle_class":vehicle.get("class"),**({"tier11":True} if tier==11 else {})})
            steps.append(row)
        return {"status":"reference_plan" if not unknown else "partial","steps":steps,"effects":effects,
                "vehicle_class":vehicle.get("class"),"tree":tree["name"],"root":d.get("rootStep"),"source":member,"xp":totals["xp"] if not unknown else None,"credits":totals["credits"] if not unknown else None,
                "slot":slot,"unknown":unknown}

def field_observation(plan,state):
    """Validate exact observed IDs and selected pair names. Missing and empty
    are distinct; no inference from elite status or a static tree definition."""
    if plan.get('status')!='reference_plan':return None
    observed=(state or {}).get('field_modification_status')
    if not isinstance(observed,dict) or not isinstance(observed.get('unlocked_steps'),list) or not isinstance(observed.get('choices'),dict):return None
    byid={s['id']:s for s in plan['steps']};raw=observed['unlocked_steps']
    if any(type(i) is not int or i not in byid for i in raw) or len(set(raw))!=len(raw):return None
    unlocked=set(raw);choices=observed['choices']
    for k,v in choices.items():
        if not isinstance(k,str) or not k.isdigit() or int(k) not in unlocked or not isinstance(v,str) or v not in {x['name'] for x in byid[int(k)].get('choices',[])}:return None
    return unlocked,choices

def active_field_effects(plan,state):
    seen=field_observation(plan,state)
    if seen is not None and (state.get('field_modification_status') or {}).get('active') is not True:return [],['field modifications not confirmed active']
    if seen is None:return [],['actual field unlock/choice state unavailable'] if plan.get('status')!='not_applicable' else []
    unlocked,choices=seen;effects=[]
    tier11={'tier11':True} if '/veh_skill_configs/' in plan.get('source','') else {}
    for row in plan['steps']:
        if row['id'] not in unlocked:continue
        if row.get('type')=='pair_modification':
            selected=next((c for c in row.get('choices',[]) if c['name']==choices.get(str(row['id']))),None)
            if selected and selected['effects']:effects.append({'effects':selected['effects'],'source':'field','vehicle_class':plan.get('vehicle_class'),**tier11})
        elif row.get('effects'):effects.append({'effects':row['effects'],'source':'field','vehicle_class':plan.get('vehicle_class'),**tier11})
    return effects,[]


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
    seen=field_observation(plan,vehicle_state)
    known=seen is not None
    if known and vehicle_state["field_modification_status"].get("active") is False:return {"status":"inactive","steps":[]}
    byid={s["id"]:s for s in plan["steps"]}
    unlocked,choices=seen if known else (set(),{})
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

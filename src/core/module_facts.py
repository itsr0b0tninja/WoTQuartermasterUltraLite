"""Native module configuration observations and physical stat extraction; no ranking."""
import math,json,hashlib,threading
from collections import defaultdict
from .compatibility import records
def obj(x):return x if isinstance(x,dict) else {}
def seq(x):return x if isinstance(x,list) else []
def number(x):return x if type(x) in (int,float) and math.isfinite(x) else None
def nonneg(x):return x if number(x) is not None and x>=0 else None
def neg(x):return -x if number(x) is not None else None
def one(x):return number(x[0]) if isinstance(x,list) and x else number(x)
def at(x,i):return number(x[i]) if isinstance(x,list) and len(x)>i else None
def observed(x):return x.get('value') if isinstance(x,dict) and x.get('status') in ('observed','file_reconciled') else None
def is_arty(v):return str(v.get('type')).lower()=='spg'
def signature(m):
    m=obj(m);ts=seq(m.get('turrets')); keys=('chassis','engine','radio','fuelTank')
    if len(ts)!=1 or len(seq(ts[0]))!=2:return None
    a=tuple(m.get(k) for k in keys)+tuple(ts[0]);return a if all(type(i) is int and i>0 for i in a) else None

def ballistic(speed,gravity,elevation,distance=400):
    if any(number(x) is None or x<=0 for x in (speed,gravity,elevation,distance)):return None,None
    # Flat ground; optimal elevation capped at 45 degrees. Lower trajectory.
    elev=math.radians(min(elevation,45)); r=speed**2*math.sin(2*elev)/gravity
    q=distance*gravity/speed**2
    if q>1 or distance>r+1e-8:return r,None
    angle=0.5*math.asin(q)
    return r,distance/(speed*math.cos(angle))

def attributes(c,stuns=None,params=None):
    p=obj(c.get('parameters')) if params is None else obj(params)
    g=obj(obj(c.get('gun')).get('values')); ch=obj(obj(c.get('chassis')).get('values')); shots=seq(c.get('shots')); shot=obj(shots[0]) if shots else {}
    camo=obj(p.get('invisibilityStillFactor')); moving=obj(p.get('invisibilityMovingFactor'))
    a=dict(view=one(p.get('circularVisionRadius')),still=number(camo.get('current')),moving=number(moving.get('current')),firecamo=number(camo.get('atShot')),power=one(p.get('enginePowerPerTon')),speed=at(p.get('speedLimits'),0),reverse=at(p.get('speedLimits'),1),traverse=one(p.get('chassisRotationSpeed')),dpm=one(p.get('avgDamagePerMinute')),pen=one(p.get('avgPiercingPower')),alpha=one(p.get('avgDamage')),accuracy=neg(one(p.get('shotDispersionAngle'))),aim=neg(one(p.get('aimingTime'))),velocity=number(shot.get('speed')),hp=one(p.get('maxHealth')),hull=at(p.get('hullArmor'),0),turret=at(p.get('turretArmor'),0),side=at(p.get('hullArmor'),1),depression=neg(at(p.get('pitchLimits'),0)),guntraverse=one(p.get('turretRotationSpeed')))
    if a['dpm'] is None:a['dpm']=one(p.get('temperatureAvgDamagePerMinute'))
    tr=ch.get('terrainResistance'); a['terrain']=-(tr[0]+tr[1])/2 if isinstance(tr,list) and len(tr)>=2 and all(number(x) is not None and x>0 for x in tr[:2]) else None
    disp=ch.get('shotDispersionFactors');a.update(bloomm=neg(at(disp,0)),bloomh=neg(at(disp,1)),bloomt=neg(number(obj(g.get('shotDispersionFactors')).get('turretRotation'))))
    arc=p.get('gunYawLimits') if p.get('gunYawLimits') is not None else p.get('turretYawLimits')
    casemate=bool(p.get('gunYawLimits') is not None and not p.get('turretArmor'))
    if isinstance(arc,list) and len(arc)==2 and all(number(x) is not None for x in arc):
        width=sum(arc) if min(arc)>=0 else abs(arc[1]-arc[0]);a['arc']=width if 0<width<=360 else None
    elif arc is None and a['guntraverse'] is not None and a['guntraverse']>0 and p.get('turretArmor') and not casemate:a['arc']=360
    else:a['arc']=None
    alpha=a['alpha'];clip=seq(g.get('clip'));burst=seq(g.get('burst'));times=None
    if not p.get('temperatureAvgDamagePerMinute') and alpha is not None and len(clip)==2 and len(burst)>=2:
        n,dt=clip;b,bi=burst[:2]
        if type(n) is int and 1<=n<=1000 and nonneg(dt) is not None:
            if p.get('autoShootClipFireRate'):times=[j*dt for j in range(n)]
            elif p.get('chargeTime') and nonneg(one(p['chargeTime'])) is not None:times=[one(p['chargeTime'])]*2
            elif p.get('twinGunSwitchFireModeTime'):times=[0,0]
            elif type(b) is int and b>1 and n%b==0 and dt>0 and nonneg(bi) is not None and bi>0:times=[(j//b)*((b-1)*bi+dt)+(j%b)*bi for j in range(n)]
            elif b==1:times=[j*dt for j in range(n)]
    a['burst']=alpha*sum(t<=5+1e-9 for t in times) if times is not None else None
    a['explosion']=nonneg(one(p.get('explosionRadius')))
    has_stun=(stuns or {}).get(shot.get('shell_id'));lo=nonneg(one(p.get('stunMinDuration')));hi=nonneg(one(p.get('stunMaxDuration')))
    a['stun']=0 if has_stun is False else (lo+hi)/2 if has_stun is True and lo is not None and hi is not None and lo<=hi else None
    r,t=ballistic(shot.get('speed'),shot.get('gravity'),at(p.get('pitchLimits'),1));a['range']=r;a['travel']=neg(t)
    return a,casemate

def heat_rate(heat_per_round,cooling_per_second,delay,continuous_rate):
    """Garage-average heat-limited cycle, not burst or optimal stop/start DPM.
    Heat is measured in percent; overheat requires a double cooling interval.
    """
    if any(number(x) is None or x<=0 for x in (heat_per_round,cooling_per_second,continuous_rate)) or nonneg(delay) is None:return None
    rounds=100/heat_per_round
    return 60*rounds/(rounds*60/continuous_rate+delay+200/cooling_per_second)

# Supplemental published raw inputs (not displayed result overrides). Shared
# QMPACK 2.4.2.2 omits these descriptor values. Activate only for an exact gun
# identity AND matching precise native baseline rate/DPM, so future balance
# patches cannot silently inherit stale cooling parameters.
HEAT_REFERENCE={
    83236:{"heat_per_round":11.0,"cooling_per_second":10.0,"delay":2.0,
           "source":"https://wikiwiki.jp/wotanks/Ares%2090"},
    83492:{"heat_per_round":11.0,"cooling_per_second":10.9,"delay":2.0,
           "source":"https://wikiwiki.jp/wotanks/Ares%2090%20C"},
}

def cycle_metadata(p,g,shot,turret=None,chassis=None,gun_id=None):
    clip=seq(g.get("clip"));burst=seq(g.get("burst"))
    mag=seq(p.get("clipFireRate"));auto=seq(p.get("autoReloadTime"))
    reloads=seq(p.get("reloadTimeSecs"));continuous=one(p.get("continuousShotsPerMinute"))
    mode="unknown";reload=None
    if p.get("temperatureAvgDamagePerMinute"):
        mode="heat"
        # Belt loading is not the heat-limited sustained firing cycle.
        raw=number(g.get("reloadTime"))
        if raw and len(seq(p.get("aimingTime"))) and number(g.get("aimingTime")):
            reload=raw*one(p["aimingTime"])/g["aimingTime"]
    elif auto and all(nonneg(x) and x>0 for x in auto):
        mode="autoreload";reload=min(auto)
    elif p.get("chargeTime") and len(reloads)==2 and len(mag)==3:
        mode="double";reload=one(reloads)
    elif p.get("twinGunSwitchFireModeTime") and len(reloads)==2:
        mode="twin";reload=one(reloads)
    elif len(seq(p.get("autoShootClipFireRate")))==2 and continuous:
        mode="continuous";reload=one(p["autoShootClipFireRate"])
    elif g.get("autoReload") or any(p.get(k) for k in ("chargeTime","twinGunSwitchFireModeTime","autoShootClipFireRate")) or (len(burst)>=2 and burst[0]!=1):pass
    elif len(mag)==3 and len(clip)==2 and clip[0]>1:
        mode="magazine";reload=one(mag)
    elif len(clip)==2 and clip[0]==1 and reloads:
        mode="single";reload=one(reloads)
    heat=None
    if mode=="heat" and gun_id in HEAT_REFERENCE:
        h=HEAT_REFERENCE[gun_id]
        r=heat_rate(h["heat_per_round"],h["cooling_per_second"],h["delay"],continuous)
        native_rate=one(p.get("temperatureReloadTime"));native_dpm=one(p.get("temperatureAvgDamagePerMinute"));alpha=one(p.get("avgDamage"))
        if r is not None and native_rate is not None and alpha is not None and math.isclose(r,native_rate,rel_tol=0,abs_tol=1e-8) and round(r*alpha)==native_dpm:heat=dict(h)
    details={}
    for name,key in (("aim_modes","aimingTime"),("dispersion_modes","shotDispersionAngle"),
                     ("guntraverse_modes","turretRotationSpeed"),("switch_times","switchTime"),
                     ("salvo_preparation","chargeTime"),("fire_mode_switch","twinGunSwitchFireModeTime"),
                     ("salvo_speeds","twinGunTopSpeed"),("turbo_speeds","turboshaftSpeedModeSpeed"),
                     ("turbo_switch","turboshaftSwitchTime"),("cooling","dualAccuracyCoolingDelay"),
                     ("turbo_engine_power","turboshaftEnginePower"),("continuous_rate","continuousShotsPerMinute"),
                     ("damage_per_second","avgDamagePerSecond"),("rate","temperatureReloadTime" if mode=="heat" else "reloadTime")):
        if p.get(key) is not None:details[name]=p[key]
    if p.get("turboshaftEnginePower"):
        details["turbo_power"]=at(p.get("enginePowerPerTon"),1)
        details["turbo_camo_still"]=p.get("turboshaftInvisibilityStillFactor")
        details["turbo_camo_moving"]=p.get("turboshaftInvisibilityMovingFactor")
    raw_scales={}
    for name,param,raw in (
        ("vehicleGunAimSpeed","aimingTime",number(g.get("aimingTime"))),
        ("vehicleGunShotFullDispersion","shotDispersionAngle",math.tan(g["shotDispersionAngle"])*100 if number(g.get("shotDispersionAngle")) else None),
        ("vehicleTurretOrCuttingRotationSpeed","turretRotationSpeed",math.degrees(turret["rotationSpeed"]) if turret and number(turret.get("rotationSpeed")) else None),
        ("vehicleAllGroundRotationSpeed","chassisRotationSpeed",math.degrees(chassis["rotationSpeed"]) if chassis and number(chassis.get("rotationSpeed")) else None)):
        if raw and one(p.get(param)) is not None:raw_scales[name]=one(p[param])/raw
    return dict(heat=heat,raw_scales=raw_scales,clip=clip,special=mode not in ("single","magazine"),mode=mode,reload=reload,
        reloads=reloads,auto_reload=auto,magazine=mag,details=details,
        weight=one(p.get("vehicleWeight")),engine_power=one(p.get("enginePower")),
        radio=one(p.get("radioDistance")),gravity=shot.get("gravity"),elevation=at(p.get("pitchLimits"),1))

def load_candidates(pack,vehicles):
    """Full's bulk adapter, with QMPACK nested value integrity and load status.
    Only recorded single-turret module previews; no manufactured combinations.
    """
    headers={r["id"]:r for r in records(pack,"native_row_headers") if r.get("has_document") and r["category"] in ("ammunition","configurations")}
    config_rows=[r for r in records(pack,"data_config_records") if r["vehicle_id"] in vehicles and r["legality"] in ("native_component_checks_passed_load_unverified","native_component_checks_passed") and r["native_row"] in headers]
    selected={r["native_row"] for r in config_rows}
    headers={i:h for i,h in headers.items() if h["category"]=="ammunition" or i in selected}
    defaults={r["vehicle_id"]:r["stock_json"] for r in records(pack,"data_automatic_defaults") if r["status"]=="stock_default_rule_applied_extra_fake_turrets_not_observed"}
    needed=set(defaults.values());parts=defaultdict(dict);fallback={}
    for r in records(pack,"native_document_parts"):
        h=headers.get(r["row_id"])
        if h is None:continue
        k=json.loads(r["key_json"])
        if (h["category"]=="ammunition" and k=="descriptor") or (h["category"]=="configurations" and k in ("modules","parameters","gun","turret","chassis","shots","crew_bonuses","status","legality")):
            parts[r["row_id"]][k]=r["value_id"];needed.add(r["value_id"])
    for r in records(pack,"native_document_fallback"):
        if r["row_id"] in headers and r["row_id"] not in parts:
            fallback[r["row_id"]]=r["value_id"];needed.add(r["value_id"])
    vals={r["id"]:json.loads(r["value"]) for r in records(pack,"value_pool") if r["id"] in needed and r["value"]}
    nested={r["value_id"]:r for r in records(pack,"nested_values") if r["value_id"] in needed-vals.keys()}
    links=defaultdict(list);chunk_ids=set()
    for r in records(pack,"nested_parts"):
        if r["value_id"] in nested:links[r["value_id"]].append((r["ordinal"],r["chunk_id"]));chunk_ids.add(r["chunk_id"])
    chunks={r["id"]:r["chunk"] for r in records(pack,"nested_chunks") if r["id"] in chunk_ids}
    for k,m in nested.items():
        ps=sorted(links[k]);raw="".join(chunks[i] for _,i in ps).encode()
        if [i for i,_ in ps]!=list(range(len(ps))) or len(raw)!=m["raw_bytes"] or hashlib.sha256(raw).hexdigest()!=m["raw_sha256"]:raise ValueError("Invalid nested value")
        vals[k]=json.loads(raw)
    def doc(rid):return obj(vals.get(fallback[rid])) if rid in fallback else {k:vals.get(x) for k,x in parts[rid].items()}
    stuns={}
    for rid,h in headers.items():
        if h["category"]=="ammunition" and h["identity"].isdigit():
            x=observed(obj(doc(rid).get("descriptor")).get("hasStun"))
            if type(x) is bool:stuns[int(h["identity"])]=x
    configs=defaultdict(list);seen=defaultdict(set)
    for r in config_rows:
        i=r["vehicle_id"];d=doc(r["native_row"]);m=obj(d.get("modules"));sig=signature(m)
        if not sig or sig in seen[i] or d.get("status")!="calculated" or not obj(d.get("parameters")) or not obj(d.get("crew_bonuses")) or any(number(x)!=0 for x in obj(d.get("crew_bonuses")).values()):continue
        seen[i].add(sig)
        a,case=attributes(d,stuns)
        p=obj(d.get("parameters"));g=obj(obj(d.get("gun")).get("values"));clip=seq(g.get("clip"));burst=seq(g.get("burst"))
        shots=seq(d.get("shots"));sh=obj(shots[0]) if shots else {}
        # Calculated parameter shapes, not the raw gun's nominal clip, determine
        # the actual firing mechanism. Some special guns expose a dummy clip.
        mechanics=cycle_metadata(p,g,sh,obj(obj(d.get("turret")).get("values")),obj(obj(d.get("chassis")).get("values")),sig[-1])
        configs[i].append(dict(modules=m,attrs=a,casemate=case,stock=signature(vals.get(defaults.get(i)))==sig,
                               provisional=True,
                               quality=r["legality"],native_row=r["native_row"],mechanics=mechanics))
    return dict(configs)

class ModuleFacts:
    """Generation-scoped factual module preview cache, never a score."""
    def __init__(self,cache):
        self.cache=cache;self._model=None;self._lock=threading.RLock()
    def model(self):
        with self._lock:
            generation=self.cache.identity()
            if self._model and self._model[0]==generation:return self._model[1:]
            vehicles={v["id"]:v for v in self.cache.vehicles() if type(v["tier"]) is int and 1<=v["tier"]<=11}
            saved=self.cache.get("module_observations_v1","all")
            if saved is None:
                with self.cache.reference.read() as pack:configs=load_candidates(pack,vehicles)
                if not configs:raise ValueError("No historical configuration observations")
                saved=self.cache.store_derived("module_observations_v1","all",{str(k):v for k,v in configs.items()},generation)
            configs={int(k):v for k,v in saved.items()}
            if self.cache.identity()!=generation:raise ValueError("Reference changed")
            self._model=(generation,vehicles,configs)
            return vehicles,configs
    def options(self,tank):
        return self.model()[1].get(tank,[])

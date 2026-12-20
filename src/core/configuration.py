"""Independent advisory setup engine. Static fit observations are not live
upgraded-fit proof; individual KPI ordering is not a stacked performance score.
"""
import json
from itertools import product
from math import floor, isfinite
from .compatibility import records, observed, compact_id
from .suitability import signature
from .playstyles import key
from .affordability import AccountEvidence, installed_quantities, evaluate, loadout_buffer, spending_limits, money

MODULES=(("chassis","chassis"),("engine","engines"),("radio","radios"),("fuelTank","fuelTanks"),("turret","turrets"),("gun","guns"))
NORMAL_CONSUMABLES={"handExtinguishers","autoExtinguishers","smallMedkit","largeMedkit","smallRepairkit","largeRepairkit"}
EFFECTS={"vehicleCircularVisionRadius":("view",1),"vehicleStillCircularVisionRadius":("view",1),
         "vehicleStillCircularVisionRadiusDeluxe":("view",1),"vehicleGunAimSpeed":("aim",1),
         "vehicleGunShotFullDispersion":("accuracy",-1),"vehicleGunShotDispersion":("bloom",-1),
         "vehicleGunReloadTime":("dpm",-1),"vehicleStrength":("hp",1),"vehicleEnginePower":("power",1),
         "vehicleAllGroundRotationSpeed":("traverse",1),"vehicleTurretOrCuttingRotationSpeed":("guntraverse",1),
         "vehicleTurretRotationSpeed":("guntraverse",1),"vehicleCamouflageGroup":("still",1),
         "vehicleStillCamouflageGroup":("still",1)}

def children(value):
    return {x["name"]:x.get("data") for x in (value or {}).get("children",[]) if isinstance(x,dict)} if isinstance(value,dict) else {}

def words(value):
    return value.split() if isinstance(value,str) else value if isinstance(value,list) else []

def item_from(doc, category, mid):
    ident=doc.get("identity") or {};desc=doc.get("descriptor") or {}
    name=observed(ident.get("userName")) or observed(ident.get("name")) or str(mid)
    internal=observed(ident.get("name"))
    return dict(id=mid,category=category,name=name,internal=internal,count=1,base=doc.get("base_buy"),
                tags=observed(desc.get("tags")) or [],categories=observed(desc.get("categories")) or [],
                shop=observed((doc.get("rules") or {}).get("isForSale")) is not False)

def role_weights(profile):
    g=profile["groups"]
    if "Artillery" in g:return {**{k:v/100 for k,v in g["Artillery"].items()},
                                **{k:v*g["Artillery"]["mobility"]/10000 for k,v in g["Mobility"].items()}}
    return {f:g["Categories"][group]*w/10000 for group in g["Categories"] for f,w in g[group].items()}

def alignment(item,weights,slot_categories):
    value=0.
    for effect in item.get("effects",[]):
        if effect["name"] not in EFFECTS or effect["type"] not in ("mul","aggregateMul"):continue
        attr,direction=EFFECTS[effect["name"]]
        raw=effect.get("specValue") if set(slot_categories)&set(item.get("categories",[])) else None
        raw=raw if raw is not None else effect.get("value")
        try:nums=[float(x) for x in (raw if isinstance(raw,list) else str(raw).split())]
        except (TypeError,ValueError):continue
        if not nums or any(not isfinite(x) or x<=0 for x in nums):continue
        # Minimum observed improvement, not a class-specific aggregate formula.
        delta=min((x-1)*direction for x in nums)
        value+=weights.get(attr,0)*delta
    return value

def compatible(a,b):
    return a["id"]!=b["id"] and not (a.get("family") and a.get("family")==b.get("family")) and not (
        set(a.get("conflicts",[]))&set(b.get("tags",[])) or set(b.get("conflicts",[]))&set(a.get("tags",[])))

def ammo_allocation(capacity,shots):
    """Published default portions, largest-remainder allocation; no imagined mix."""
    if type(capacity) is not int or capacity<=0 or not shots:return None
    portions=[observed((s.get("shot") or {}).get("defaultPortion")) for s in shots]
    if any(type(p) not in (int,float) or not isfinite(p) or p<0 for p in portions) or not sum(portions)>0:return None
    if len({s.get("shell_id") for s in shots})!=len(shots) or any(not compact_id(s.get("shell_id")) for s in shots):return None
    exact=[capacity*p/sum(portions) for p in portions];amounts=[floor(x) for x in exact]
    for i in sorted(range(len(shots)),key=lambda i:(-(exact[i]-amounts[i]),i))[:capacity-sum(amounts)]:amounts[i]+=1
    return [(s["shell_id"],n) for s,n in zip(shots,amounts) if n]

class SetupReference:
    def __init__(self,cache):
        self.cache=cache;self.generation=cache.identity();self.items={};self.contexts={};self.catalog=None
    def check(self):
        if self.cache.identity()!=self.generation:raise ValueError("Reference changed")
    def catalogue(self):
        self.check()
        if self.catalog is not None:return self.catalog
        saved=self.cache.get("setup_catalogue_v2","all")
        if saved is None:
            defs={r["name"]:children(r["definition"]) for r in self.cache.list("definition") if r["member"].endswith("optional_devices.xml")}
            result={"equipment":[],"consumables":[]}
            with self.cache.reference.read() as pack:
                for row in records(pack,"native_row_headers"):
                    cat=row["category"];mid=compact_id(row["identity"])
                    if cat not in result or not mid or not row["has_document"]:continue
                    doc=json.loads(pack.document(row["id"])[5]);item=item_from(doc,cat,mid)
                    if cat=="equipment":
                        d=defs.get(item["internal"])
                        if not d:continue
                        item["family"]=d.get("groupName") or item["internal"]
                        item["conflicts"]=words(children(d.get("incompatibleTags")).get("installed"))
                        item["shop"]=item["shop"] and not d.get("notInShop") and bool(money(item["base"])) and not any(k in (money(item["base"]) or {}) for k in ("equipCoin","bpcoin","eventCoin"))
                        item["effects"]=[{"type":k["name"],**children(k.get("data"))} for k in (d.get("kpi") or {}).get("children",[])]
                    elif item["internal"] not in NORMAL_CONSUMABLES and not (set(item["tags"]) & {"fuel","stimulator"} and not set(item["tags"]) & {"notForSale","notForRegularSlot","hideIfNotInShop"} and money(item["base"])):continue
                    result[cat].append(item)
                rules={r["id"]:json.loads(pack.value(r["parameters_json"])) for r in records(pack,"data_rules")}
            saved=self.cache.store_derived("setup_catalogue_v2","all",{"items":result,"rules":rules},self.generation)
        self.catalog=saved
        return saved
    def item(self,category,native,mid):
        k=(category,mid)
        if k not in self.items:
            rows=self.cache.native(native,mid)
            doc=rows[0] if len(rows)==1 else {}
            self.items[k]=item_from(doc,category,mid)
        return dict(self.items[k])
    def context(self,tank):
        self.check()
        if tank not in self.contexts:
            c=self.cache.get("compatibility",tank) or {}
            rows=self.cache.native("vehicle_context",tank)
            native=rows[0] if len(rows)==1 else {}
            fit=self.cache.get("fit_profile",c.get("fit_profile")) or {}
            self.contexts[tank]=(c,native,fit.get("entries",[]))
        return self.contexts[tank]
    def ammunition(self,native,modules):
        sig=signature(modules);matches=[]
        if sig is None:return None
        for group in native.get("turret_groups") or []:
            for t in group:
                if observed((t.get("turret") or {}).get("compactDescr"))!=sig[4]:continue
                for gun in t.get("guns") or []:
                    if observed(gun.get("compactDescr"))==sig[5]:matches.append(gun)
        if len(matches)!=1:return None
        g=matches[0];alloc=ammo_allocation(observed(g.get("maxAmmo")),g.get("shots"))
        return [{**self.item("ammunition","ammunition",mid),"count":n} for mid,n in alloc] if alloc else None

def fitting_sets(items,entries,slots,weights,*,mounted=None,allow_new=True,beam=20):
    """Bounded alternatives, retain occupied slots (no assumed demount cost)."""
    lookup={i["id"]:i for i in items};allowed={(r["slot"],r["item_id"]) for r in entries if r["category"]=="equipment" and r["allowed"]}
    choices=[(0.,[])]
    for slot in slots:
        index=slot["index"];categories=(slot.get("slot") or {}).get("categories",[])
        existing=mounted[index] if mounted is not None and index<len(mounted) else None
        if existing:
            mid=existing.get("id");item=lookup.get(mid,dict(id=mid,name=str(mid),category="equipment",count=1,shop=False))
            opts=[(alignment(item,weights,categories),{**item,"slot":index,"slot_categories":categories,"retained":True})]
        else:
            opts=[(0.,None)]
            if allow_new:
                opts.extend((alignment(i,weights,categories),{**i,"slot":index,"slot_categories":categories}) for i in items if (index,i["id"]) in allowed and alignment(i,weights,categories)>0)
        expanded=[(s+v,rows+([i] if i else [])) for s,rows in choices for v,i in opts if not i or all(compatible(i,j) for j in rows)]
        # Keep diverse cheap/owned alternatives as well as high-alignment ones.
        def price(rows):return sum((money(i.get("base")) or {}).get("credits",0) for i in rows)
        high=sorted(expanded,key=lambda x:(-x[0],-len(x[1]),price(x[1])))
        cheap=sorted(expanded,key=lambda x:(price(x[1]),-x[0],-len(x[1])))
        choices=list({tuple(i["id"] for i in r):(s,r) for s,r in high[:beam]+cheap[:beam]}.values())
    return sorted(choices,key=lambda x:(-x[0],-len(x[1])))

def consumable_sets(items,entries):
    allowed={(r["slot"],r["item_id"]) for r in entries if r["category"]=="consumables" and r["allowed"]}
    slots=sorted({s for s,i in allowed if any(x["id"]==i for x in items)})
    if not slots:return []
    opts=[[i for i in items if i["internal"] in NORMAL_CONSUMABLES and (s,i["id"]) in allowed] for s in slots]
    sets=[]
    for rows in product(*opts):
        families=[next((k for k in ("repairkit","medkit","extinguisher") if k in i["tags"]),None) for i in rows]
        if None in families or len(set(families))!=len(families):continue
        sets.append((sum("premium_equipment" in i["tags"] for i in rows),[{**i,"slot":s} for s,i in zip(slots,rows)]))
    return sorted(sets,key=lambda x:-x[0])

class SetupService:
    def __init__(self,cache,scorer):
        self.cache=cache;self.scorer=scorer;self.ref=SetupReference(cache)
    def calculate(self,tank,subrole,mode,settings,state=None):
        if mode not in ("Best","Available"):raise ValueError("Unknown setup mode")
        vehicle=self.cache.get("vehicle",tank)
        if not vehicle:raise ValueError("Unknown tank")
        if subrole=="Automatic":
            result=self.scorer.optimal(tank,"Upgraded")
            if not result:raise ValueError("No sufficiently covered role preview")
            subrole=result["subrole"]
        p=self.scorer.profiles.get(key(subrole));weights=role_weights(p)
        options=self.scorer.module_options(tank,key(subrole))
        if not options:raise ValueError("No sufficiently covered compatible module preview for this role")
        c,native,entries=self.ref.context(tank);cat=self.ref.catalogue();stock=(c.get("stock_context") or {}).get("stock_modules")
        slots=native.get("slots") or [];slots=[s for s in slots if type(s.get("index")) is int and not s.get("dynamic")]
        evidence=AccountEvidence(state,self.cache.reference.active["game_version"]);live=evidence.vehicle(tank)
        installed=installed_quantities(live);known_unowned=isinstance(live,dict) and live.get("inventory_id") is None
        owned=isinstance(live,dict) and live.get("inventory_id") is not None
        progress=(state or {}).get("progression") or {};route=progress.get("route") or [];step=route[0] if route and isinstance(route[0],dict) else {}
        active=bool(progress.get("target"));active_buffer=step.get("wallet_buffer");objective=step.get("credit_cost")
        # Until Section 08 supplies the route reserve, active-route spending is unknown.
        notes=["Module score is an upgraded historical preview; equipment ordering uses individual role-aligned effects, not a combined suitability formula.",
               "Ammunition uses the observed default gun mix. Crew planning is Section 07; food/fuel and full field-modification effects are not yet scored.",
               "Occupied equipment is retained in Available; no unverified demount or experimental upgrade is assumed."]
        if vehicle["researchable"] and cat["rules"].get("load",{}).get("suspension_load_restriction") is False:
            notes.append("Published researchable-vehicle rule excludes suspension load restrictions; historical component checks still are not live compatibility.")
        else:notes.append("Suspension load compatibility not verified.")
        if c.get("field_tree_candidates"):notes.append("Exact field-tree candidate(s) recorded; unlocked levels, choices and effects unverified.")
        else:notes.append("Field modification tree/choice not verified for this tank.")
        cs=consumable_sets(cat["items"]["consumables"],entries)
        special=[i["name"] for i in cat["items"]["consumables"] if i["internal"] not in NORMAL_CONSUMABLES and any(r["category"]=="consumables" and r["allowed"] and r["item_id"]==i["id"] for r in entries)]
        if special:notes.append("Stock-fit food/fuel alternatives (not included in priced basket; trade-off effects unverified): "+", ".join(special))
        fallback=None;partial=None;selected=None
        for option in options:
            sig=signature(option["modules"])
            if not sig:continue
            stock_fit=sig==signature(stock)
            available=mode=="Available"
            modules=[{**self.ref.item(category,native_cat,mid),"unlock":True} for (category,native_cat),mid in zip(MODULES,sig)]
            ammo=self.ref.ammunition(native,option["modules"])
            mounted=live.get("equipment") if available and owned else None
            allow_new=not available or stock_fit and (known_unowned or owned and isinstance(mounted,list) and len(mounted)==len(slots) and all(i is None or i.get("id") in {e["id"] for e in cat["items"]["equipment"]} for i in mounted))
            equipment=fitting_sets(cat["items"]["equipment"],entries,slots,weights,mounted=mounted,allow_new=allow_new)
            included={(cat,mid) for (cat,_),mid in zip(MODULES,signature(stock) or ())} if known_unowned else set()
            tank_item=[dict(id=tank,name=vehicle["name"],category="vehicle",count=1,base=vehicle["base_buy"],unlock=True)] if known_unowned else []
            for eq_score,eq in equipment or [(0,[])]:
                for con_score,con in cs or [(0,[])]:
                    items=tank_item+modules+(ammo or [])+eq+con
                    selected_buffer,buffer_quality=loadout_buffer(settings,evidence if available else AccountEvidence(),items) if ammo is not None and cs else (None,"unavailable")
                    limits=spending_limits(settings,evidence.resources().get("credits"),selected_buffer,
                                           active=active,active_buffer=active_buffer,objective_cost=objective)
                    priced=evaluate(items,evidence,settings,limits,installed=installed,included=included) if available else None
                    complete=bool(ammo is not None and cs and len(eq)==len(slots) and entries and (stock_fit or not slots))
                    basket_affordable=priced["affordable"] if priced else None
                    if available and (not (known_unowned or owned) or not complete):
                        if priced["affordable"] is True:priced["affordable"]=None
                        priced["unknown"].append("Ownership or complete fitting evidence unavailable")
                    result=dict(tank=vehicle,role=p["role"],subrole=p["name"],mode=mode,score=option["score"],coverage=option["coverage"],
                                items=items,priced=priced,buffer=selected_buffer,buffer_quality=buffer_quality,
                                stock_fit=stock_fit,complete=complete,notes=notes,watch_ids=list(dict.fromkeys([tank]+[i["id"] for i in items])),
                                slot_suggestions=[(i["slot"],i["categories"]) for i in eq if not i.get("slot_categories") and vehicle["tier"]>=6 and i.get("categories")])
                    if not available:return result
                    if fallback is None:fallback=result
                    if partial is None and basket_affordable is True:partial=result
                    if not evidence.resources() or not (known_unowned or owned):return fallback
                    if priced["affordable"] is True:
                        selected=result;break
                if selected:break
            if selected:break
        if selected:return selected
        if partial:
            partial["notes"]=partial["notes"]+["A partial basket fits the known budget; missing fitting/research information prevents a complete affordability claim."]
            return partial
        if fallback:return fallback
        raise ValueError("No documented configuration candidates")

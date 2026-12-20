"""Independent advisory setup engine. Static fit observations are not live
upgraded-fit proof; individual KPI ordering is not a stacked performance score.
"""
import json
from itertools import product
from math import floor, isfinite
from .compatibility import records, observed, compact_id
from .suitability import signature
from .crew import CrewService,crew_projection,training_budget,ideal_crew
from .configuration_rules import FieldTrees, vehicle_filter, kpis, project, merit, currency, numeric, field_budget, active_field_effects, configured_projection, configured_merit
from .playstyles import key
from .affordability import AccountEvidence, installed_quantities, evaluate, loadout_buffer, spending_limits, money, count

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
        self.cache=cache;self.generation=cache.identity();self.items={};self.contexts={};self.catalog=None;self.fields=None
    def check(self):
        if self.cache.identity()!=self.generation:raise ValueError("Reference changed")
    def catalogue(self):
        self.check()
        if self.catalog is not None:return self.catalog
        saved=self.cache.get("setup_catalogue_v8","all")
        if saved is None:
            defs={r["name"]:children(r["definition"]) for r in self.cache.list("definition") if r["member"].endswith(("optional_devices.xml","equipments.xml"))}
            result={"equipment":[],"consumables":[]}
            with self.cache.reference.read() as pack:
                for row in records(pack,"native_row_headers"):
                    cat=row["category"];mid=compact_id(row["identity"])
                    if cat not in result or not mid or not row["has_document"]:continue
                    doc=json.loads(pack.document(row["id"])[5]);item=item_from(doc,cat,mid)
                    if cat=="equipment":
                        d=defs.get(item["internal"])
                        if not d:continue
                        # Native equipment masses use kilograms, vehicle mass uses tonnes.
                        # Preserve unknown mass instead of silently substituting zero.
                        mass=numeric(observed((doc.get("descriptor") or {}).get("weight")))
                        if mass is None:mass=numeric(d.get("weight"))
                        # Complete native device script carries optional weight
                        # in kg; absent weight means no installed mass contribution.
                        raw_script=d.get("script")
                        if mass is None and isinstance(raw_script,dict):
                            script_weight=children(raw_script)
                            mass=numeric(script_weight["weight"]) if "weight" in script_weight else 0
                        item["weight_kg"]=mass if mass is not None and mass>=0 else None
                        item["family"]=d.get("groupName") or item["internal"]
                        item["conflicts"]=words(children(d.get("incompatibleTags")).get("installed"))
                        q=money(item["base"]) or {}
                        # Deluxe items have a separate bond exchange, not the
                        # standard credit shop. A reference price is an estimate;
                        # never treat a reward or upgrade descriptor as a sale.
                        item["bond_exchange"]=observed((doc.get("descriptor") or {}).get("isDeluxe")) is True and set(q)=={"crystal"}
                        item["shop"]=item["shop"] and bool(q) and (not d.get("notInShop") or item["bond_exchange"]) and not any(k in q for k in ("equipCoin","bpcoin","eventCoin"))
                        item["effects"]=kpis(d)
                        rule=pack.reference("external.equipment."+str(mid))
                        if rule and rule["value"].get("native_kpi"):
                            native_kpi=[e for e in rule["value"]["native_kpi"] if e["type"]!="aggregateMul"]
                            item["effects"]=native_kpi+[e for e in item["effects"] if e["type"]=="classMul"]
                        script=children(d.get("script"));upgrade=children(script.get("upgradeInfo"))
                        item["filter"]=d.get("vehicleFilter")
                        item["archetype"]=d.get("archetype")
                        item["upgrade"]={"next_id":upgrade.get("upgradedCompDescr"),"cost":currency(upgrade.get("price"))} if upgrade else None
                        item["level"]=observed((doc.get("descriptor") or {}).get("level"))
                        item["removable"]=d.get("removable") is True
                        item["script"]=d.get("script")
                    elif item["internal"] not in NORMAL_CONSUMABLES and not (set(item["tags"]) & {"fuel","stimulator"} and not set(item["tags"]) & {"notForSale","notForRegularSlot","hideIfNotInShop"} and money(item["base"])):continue
                    if cat=="consumables":
                        d=defs.get(item["internal"],{});item["effects"]=kpis(d);item["filter"]=d.get("vehicleFilter")
                        item["conflicts"]=words(children(d.get("incompatibleTags")).get("installed"))
                    result[cat].append(item)
                # UpgradeInfo is a transaction price, not the replacement item's
                # shop price. Bounty links use an exact compact ID; experimental
                # links also have an exact serialised archetype and native level.
                equipment=result["equipment"]
                by_id={i["id"]:i for i in equipment}
                for predecessor in equipment:
                    up=predecessor.get("upgrade")
                    if not up or not up.get("cost"):continue
                    nxt=by_id.get(up.get("next_id"))
                    if nxt is None and predecessor.get("archetype") and type(predecessor.get("level")) is int:
                        matches=[i for i in equipment if i.get("archetype")==predecessor["archetype"] and i.get("level")==predecessor["level"]+1 and str(i.get("internal","")).startswith("modernized")]
                        if len(matches)==1:nxt=matches[0]
                    if nxt and nxt.get("family")==predecessor.get("family"):
                        nxt.setdefault("upgrade_sources",[]).append({"id":predecessor["id"],"name":predecessor["name"],"cost":up["cost"]})
                rules={r["id"]:json.loads(pack.value(r["parameters_json"])) for r in records(pack,"data_rules")}
            saved=self.cache.store_derived("setup_catalogue_v8","all",{"items":result,"rules":rules},self.generation)
        self.catalog=saved
        return saved
    def item(self,category,native,mid):
        k=(category,mid)
        if k not in self.items:
            rows=self.cache.native(native,mid)
            doc=rows[0] if len(rows)==1 else {}
            self.items[k]=item_from(doc,category,mid)
        return dict(self.items[k])
    def field_plan(self,vehicle,c,weights,attrs):
        if self.fields is None:self.fields=FieldTrees(self.cache.list("definition"))
        candidates=c.get("field_tree_candidates") or []
        tree=self.cache.get("definition",candidates[0]) if len(candidates)==1 else None
        return self.fields.plan(vehicle,tree,weights,attrs)
    def context(self,tank):
        self.check()
        if tank not in self.contexts:
            c=self.cache.get("compatibility",tank) or {}
            rows=self.cache.native("vehicle_context",tank)
            native=rows[0] if len(rows)==1 else {}
            fit=self.cache.get("fit_profile",c.get("fit_profile")) or {}
            self.contexts[tank]=(c,native,fit.get("entries",[]))
        return self.contexts[tank]
    def ammunition(self,native,modules,weights=None,extra_capacity=0,actual_capacity=None):
        sig=signature(modules);matches=[]
        if sig is None:return []
        for group in native.get("turret_groups") or []:
            for t in group:
                if observed((t.get("turret") or {}).get("compactDescr"))!=sig[4]:continue
                for gun in t.get("guns") or []:
                    if observed(gun.get("compactDescr"))==sig[5]:matches.append(gun)
        if len(matches)!=1:return []
        g=matches[0];capacity=observed(g.get("maxAmmo"));shots=g.get("shots") or []
        if type(actual_capacity) is int and actual_capacity>0:capacity=actual_capacity
        elif type(capacity) is int:capacity+=extra_capacity
        alloc=ammo_allocation(capacity,shots)
        if not alloc:return []
        inventory={s["shell_id"]:self.item("ammunition","ammunition",s["shell_id"]) for s in shots}
        byid={s["shell_id"]:s for s in shots}
        def value(mid):
            sh=byid[mid]["shot"];pen=observed(sh.get("piercingPower"));speed=observed(sh.get("speed"))
            return (pen[-1] if isinstance(pen,list) and pen else None,speed)
        def utility(mid):
            pen,speed=value(mid)
            if numeric(pen) is None or numeric(speed) is None:return None
            pmax=max([numeric(value(i)[0]) or 1 for i in byid]);vmax=max([numeric(value(i)[1]) or 1 for i in byid])
            return (weights or {}).get("pen",0)*pen/pmax+(weights or {}).get("velocity",0)*speed/vmax
        def bundle(a):
            return [{**inventory[mid],"count":n,"shell_kind":observed(byid[mid]["shell"].get("kind"))} for mid,n in a if n>0]
        variants=[(0.,bundle(alloc))]
        # Preserve the published HE/special-purpose allotment, vary the main
        # anti-armour allocation in explicit 10% capacity increments. This is a
        # recommendation policy, not game data; budgets determine premium use.
        main=max(alloc,key=lambda x:x[1]);base=utility(main[0])
        if base is not None and observed(byid[main[0]]["shell"].get("kind")) not in ("HIGH_EXPLOSIVE","HIGH_EXPLOSIVE_STUN"):
            for mid in byid:
                u=utility(mid)
                if mid==main[0] or u is None or u<=base or observed(byid[mid]["shell"].get("kind")) in ("HIGH_EXPLOSIVE","HIGH_EXPLOSIVE_STUN"):continue
                for fraction in (0.1,0.2,0.3):
                    n=min(main[1]-1,max(1,round(capacity*fraction)))
                    if n<=0:continue
                    a=dict(alloc);a[main[0]]-=n;a[mid]=a.get(mid,0)+n
                    variants.append(((u-base)*n/capacity,bundle(a.items())))
        return sorted(variants,key=lambda x:-x[0])

def fitting_sets(items,entries,slots,weights,*,mounted=None,allow_new=True,beam=30,attrs=None,vehicle=None,upgraded=False,removal_quotes=None,mechanics=None,layout=None):
    """Bounded alternatives, retain occupied slots (no assumed demount cost)."""
    lookup={i["id"]:i for i in items};allowed={(r["slot"],r["item_id"]) for r in entries if r["category"]=="equipment" and r["allowed"]}
    choices=[(0.,[])]
    def benefit(i,categories):
        return configured_merit(attrs,[{**i,"slot_categories":categories}],weights,mechanics,layout) if attrs is not None and mechanics is not None and layout else merit(attrs,[{**i,"slot_categories":categories}],weights) if attrs is not None else alignment(i,weights,categories)
    utilities={}
    def utility(i,categories):
        cache_key=(i["id"],tuple(categories))
        if cache_key in utilities:return utilities[cache_key]
        # Include conditional/aggregate evidence in ordering only, separate from ordinary projection.
        residual={**i,"effects":[e for e in i.get("effects",[]) if e.get("type")=="aggregateMul"]}
        utilities[cache_key]=benefit(i,categories)+alignment(residual,weights,categories)
        return utilities[cache_key]
    for slot in slots:
        index=slot["index"];categories=(slot.get("slot") or {}).get("categories",[])
        existing=mounted[index] if mounted is not None and index<len(mounted) else None
        if existing:
            mid=existing.get("id");item=lookup.get(mid,dict(id=mid,name=str(mid),category="equipment",count=1,shop=False))
            opts=[(utility(item,categories),{**item,"slot":index,"slot_categories":categories,"retained":True})]
            removal=(removal_quotes or {}).get(index)
            if allow_new and (item.get("removable") or removal):
                opts.extend((utility(i,categories),{**i,"slot":index,"slot_categories":categories,"free_removal":mid if not removal else None,"remove_for_slot":removal}) for i in items if i["id"]!=mid and (index,i["id"]) in allowed and (not upgraded or vehicle_filter(i.get("filter"),vehicle) is True) and utility(i,categories)>utility(item,categories)+1e-9)
        else:
            opts=[(0.,None)]
            if allow_new:
                opts.extend((utility(i,categories),{**i,"slot":index,"slot_categories":categories}) for i in items if (index,i["id"]) in allowed and (not upgraded or vehicle_filter(i.get("filter"),vehicle) is True) and utility(i,categories)>0)
        expanded=[(s+v,rows+([i] if i else [])) for s,rows in choices for v,i in opts if not i or all(compatible(i,j) for j in rows)]
        # Keep diverse cheap/owned alternatives as well as high-alignment ones.
        def price(rows):return sum((money(i.get("base")) or {}).get("credits",0) for i in rows)
        high=sorted(expanded,key=lambda x:(-x[0],-len(x[1]),price(x[1])))
        cheap=sorted(expanded,key=lambda x:(price(x[1]),-x[0],-len(x[1])))
        choices=list({tuple(i["id"] for i in r):(s,r) for s,r in high[:beam]+cheap[:beam]}.values())
    return sorted(choices,key=lambda x:(-x[0],-len(x[1])))

def no_fit_slots(vehicle,compat,native,entries):
    """The published tier-I vehicle contexts have zero slots and no stock
    fit profile. Do not treat other absent fit observations as zero slots.
    """
    return bool(vehicle and vehicle.get("tier")==1 and native.get("slots")==[] and compat.get("fit_profile") is None and not entries)

def consumable_sets(items,entries,weights=None,attrs=None):
    allowed={(r["slot"],r["item_id"]) for r in entries if r["category"]=="consumables" and r["allowed"]}
    slots=sorted({s for s,i in allowed if any(x["id"]==i for x in items)})
    if not slots:return []
    opts=[[i for i in items if (s,i["id"]) in allowed] for s in slots]
    sets=[];seen=set()
    for rows in product(*opts):
        families=[next((k for k in ("repairkit","medkit","extinguisher","fuel","stimulator") if k in i["tags"]),None) for i in rows]
        if None in families or len(set(families))!=len(families):continue
        if len(slots)>=2 and not {"repairkit","medkit"}.issubset(families):continue
        identity=tuple(sorted(i["id"] for i in rows))
        if identity in seen:continue
        seen.add(identity)
        # Ordinary safety supplies are retained; the third slot compares mobility
        # KPI gains to the automatic extinguisher. Crew bonus awaits Section 07.
        base=sum("premium_equipment" in i["tags"] for i in rows)/1000
        score=base+merit(attrs or {},rows,weights or {})
        sets.append((score,[{**i,"slot":s} for s,i in zip(slots,rows)]))
    return sorted({tuple(sorted(i["id"] for i in rows)):(score,rows) for score,rows in sets}.values(),key=lambda x:-x[0])

def partial_loadout(candidate,evidence,settings,installed,precious):
    """When a complete basket is unaffordable, keep the full replenishment
    reserve and select a feasible subset of one coherent fitted candidate.
    Use exact depot quantities first; split ammunition into affordable counts.
    The result is a bounded best-feasible estimate, not a global optimum.
    """
    budget=candidate["priced"]["limits"];buffer=candidate["buffer"]
    if count(budget.get("credits")) is None or buffer is None:return None
    original=candidate["items"];chosen=[];unverified=[]
    actual_equipment=set(installed.get("equipment",{}));desired_equipment={i["id"] for i in original if i["category"]=="equipment"}
    def price(items):return evaluate(items,evidence,settings,budget,installed=installed,precious=precious)
    order={"vehicle":0,"chassis":0,"engine":0,"radio":0,"fuelTank":0,"turret":0,"gun":0,"ammunition":1,"consumables":2,"equipment":3}
    for item in sorted(original,key=lambda i:order.get(i["category"],4)):
        # Fixed current modules should never be purchased in this fallback.
        if order.get(item["category"],4)==0:
            if installed.get(item["category"],{}).get(item["id"],0)<item["count"]:return None
            chosen.append(item);continue
        # If a candidate would replace mounted equipment, do not apply
        # a partial equipment subset that could leave conflicts in other slots.
        # Retained-compatible candidates are independently considered.
        if item["category"]=="equipment" and actual_equipment-desired_equipment and item["id"] not in actual_equipment:continue
        trial=price(chosen+[item])
        if trial["affordable"] is True:chosen.append(item);continue
        if trial["unknown"]:unverified.extend(trial["unknown"])
        if item["category"]=="ammunition":
            low=0;high=item["count"]
            while low<high:
                mid=(low+high+1)//2
                if price(chosen+[{**item,"count":mid}])["affordable"] is True:low=mid
                else:high=mid-1
            if low:chosen.append({**item,"count":low})
    priced=price(chosen)
    if priced["affordable"] is not True:return None
    # Rank by battle-readiness first, then role-aligned coherent equipment.
    # Current installed items that are not selected are retained, not destroyed.
    totals=lambda c:sum(i["count"] for i in chosen if i["category"]==c)
    return {**candidate,"items":chosen,"priced":priced,"complete":False,"partial_target":True,
            "unverified_partial":list(dict.fromkeys(unverified)),
            "partial_rank":(totals("ammunition"),totals("consumables"),totals("equipment"),candidate.get("projected_score") or candidate["score"]),
            "notes":candidate["notes"]+["Partial role setup within the full-loadout reserve; unavailable improvements deferred."]}

class SetupService:
    def __init__(self,cache,scorer):
        self.cache=cache;self.scorer=scorer;self.ref=SetupReference(cache);self.crew=CrewService(cache,scorer.profiles)
    def calculate(self,tank,subrole,mode,settings,state=None,*,route_preparation=False,allowed_signature=None,minimum_buffer=None,precious=True,partial_target=False):
        if mode not in ("Best","Available"):raise ValueError("Unknown setup mode")
        vehicle=self.cache.get("vehicle",tank)
        if not vehicle:raise ValueError("Unknown tank")
        if subrole=="Automatic":
            result=self.scorer.optimal(tank,"Fully Configured" if self.scorer.available("Fully Configured") and vehicle.get("researchable") else "Upgraded")
            if not result:raise ValueError("No sufficiently covered role preview")
            subrole=result["subrole"]
        p=self.scorer.profiles.get(key(subrole));weights=role_weights(p)
        options=self.scorer.module_options(tank,key(subrole))
        if allowed_signature is not None:options=[o for o in options if signature(o["modules"])==allowed_signature]
        if not options:raise ValueError("No sufficiently covered compatible module preview for this role")
        projector=self.scorer.setup_projector(tank,key(subrole))
        c,native,entries=self.ref.context(tank);cat=self.ref.catalogue();stock=(c.get("stock_context") or {}).get("stock_modules")
        slots=native.get("slots") or [];slots=[s for s in slots if type(s.get("index")) is int and not s.get("dynamic")]
        evidence=AccountEvidence(state,self.cache.reference.active["game_version"]);live=evidence.vehicle(tank)
        crew_plan=self.crew.plan(tank,p["name"],state,settings)
        crew_effects,crew_unknown=crew_projection(self.crew.ref,tank,evidence) if mode=="Available" else ([],[])
        layout=self.crew.ref.layout(tank) or []
        crew_names={i:p["name"] for i,p in self.crew.ref.catalogue()["perks"].items()} if mode=="Best" else {}
        installed=installed_quantities(live);known_unowned=isinstance(live,dict) and live.get("inventory_id") is None
        owned=isinstance(live,dict) and live.get("inventory_id") is not None
        progress=(state or {}).get("progression") or {};route=progress.get("route") or [];step=route[0] if route and isinstance(route[0],dict) else {}
        active=bool(progress.get("target") and progress["target"].get("status")!="completed");active_buffer=step.get("wallet_buffer");objective=step.get("credit_cost")
        # Active route reserve is supplied by the progression engine; until its first verified calculation spending is unknown.
        notes=["Module score is a historical preview; ordinary supported equipment, crew and field KPIs are composed into a reference performance projection, not live combined-stat proof.",
               "Ammo compares observed penetration and velocity while preserving the reference special-purpose allocation; planner considers up to 30% replacement. Crew-level bonuses use an ordinary-stat estimate; special mechanisms and exact live stacking remain unverified.",
               "Available retains non-free-removable equipment unless a verified removal transaction is supplied. Depot bounty/experimental upgrades use captured upgrade prices and the exact native currency."]
        if vehicle["researchable"] and cat["rules"].get("load",{}).get("suspension_load_restriction") is False:
            notes.append("Published researchable-vehicle rule excludes suspension load restrictions; historical component checks still are not live compatibility.")
        else:notes.append("Suspension load compatibility not verified.")
        # Static field tree resolved from exact role tags or Tier XI file path.
        if vehicle["tier"]>=6:notes.append("Field modification plan and unlock costs shown separately; only captured live unlocked/purchased state is applied.")
        special=[i["name"] for i in cat["items"]["consumables"] if i["internal"] not in NORMAL_CONSUMABLES and any(r["category"]=="consumables" and r["allowed"] and r["item_id"]==i["id"] for r in entries)]
        if special:notes.append("Stock-fit food/fuel alternatives (ordinary crew-level estimate): "+", ".join(special))
        fallback=None;partial=None;selected=None;best_result=None;best_key=None;partial_candidates=[];retained_candidates=[]
        for option in options:
            sig=signature(option["modules"])
            if not sig:continue
            stock_fit=sig==signature(stock)
            available=mode=="Available"
            modules=[{**self.ref.item(category,native_cat,mid),"unlock":True} for (category,native_cat),mid in zip(MODULES,sig)]
            attrs=option["attrs"];field=self.ref.field_plan(vehicle,c,weights,attrs)
            mechanics=option.get("mechanics",{});clip=mechanics.get("clip") or []
            magazine=len(clip)==2 and type(clip[0]) is int and clip[0]>1 and not mechanics.get("special")
            if not available:
                reference_crew,crew_effects,crew_unknown=ideal_crew(self.crew.ref,layout,p,magazine)
                field_effects=field["effects"];field_unknown=[]
            else:
                reference_crew=None
                field_effects,field_unknown=active_field_effects(field,live)

            extra_ammo=sum(int(numeric(e.get("value")) or 0) for m in field["effects"] for e in m["effects"] if e.get("name")=="additionalShellAmmoCapacity" and e.get("type")=="add") if not available else 0
            actual_capacity=(live or {}).get("ammo_capacity") if available and owned and ((live.get("modules") or {}).get("gun") or {}).get("id")==sig[5] and ((live.get("modules") or {}).get("turret") or {}).get("id")==sig[4] else None
            ammo_choices=self.ref.ammunition(native,option["modules"],weights,extra_ammo,actual_capacity)
            cs=consumable_sets(cat["items"]["consumables"],entries,weights,attrs)
            zero_slots=no_fit_slots(vehicle,c,native,entries)
            if zero_slots:cs=[(0.,[])]
            mounted=live.get("equipment") if available and owned else None
            allow_new=not available or (known_unowned or owned and isinstance(mounted,list) and len(mounted)==len(slots) and all(i is None or i.get("id") in {e["id"] for e in cat["items"]["equipment"]} for i in mounted))
            # Actual mounted slot categories override stock observations for Available.
            fit_slots=slots
            if available and owned and isinstance(live.get("equipment_slots"),list):
                observed_slots=live["equipment_slots"]
                if len(observed_slots)==len(slots) and all(isinstance(x,dict) and x.get("index")==index and type(x.get("dynamic")) is bool and isinstance(x.get("slot"),dict) and isinstance(x["slot"].get("categories"),list) and all(isinstance(k,str) for k in x["slot"]["categories"]) for index,x in enumerate(observed_slots)):fit_slots=observed_slots
            if not available and field.get("slot"):
                # Only one extra category can be selected. Test that slot against
                # all four recorded category choices; never assign multiple new bonuses.
                empty_slots=[x for x in fit_slots if not (x.get("slot") or {}).get("categories")]
                slot_variants=[fit_slots]+[[{**x,"slot":{**(x.get("slot") or {}),"categories":[category]}} if x["index"]==empty_slots[0]["index"] else x for x in fit_slots] for category in ("firepower","mobility","survivability","stealth")] if empty_slots else [fit_slots]
            else:slot_variants=[fit_slots]
            equip_items=[{**i,"vehicle_class":vehicle["class"],"stationary":p["name"] in ("Passive Scout","Concealed Sniper","Defensive Fighter")} for i in cat["items"]["equipment"]]
            if not precious:
                equip_items=[{**i,"upgrade_sources":[u for u in i.get("upgrade_sources",[]) if "equipCoin" not in u.get("cost",{})]} for i in equip_items]
            removal_quotes={}
            if available and owned and hasattr(evidence,"removal_sources"):
                transfers={}
                for removal in evidence.removal_sources(tank):
                    if removal["destination"]:removal_quotes[removal["slot"]]=removal
                    elif precious:transfers.setdefault(removal["id"],[]).append(removal)
                equip_items=[{**i,"transfer_sources":transfers.get(i["id"],[])} for i in equip_items]
            if available and (known_unowned or owned) and evidence.resources():
                mounted_ids={i["id"] for i in (mounted or []) if i}
                def obtainable(i):
                    if i["id"] in mounted_ids or (evidence.depot("equipment",i["id"]) or 0)>0 or i.get("transfer_sources"):return True
                    if any((evidence.depot("equipment",u["id"]) or 0)>0 for u in i.get("upgrade_sources",[])):return True
                    if not i["shop"]:return False
                    quote,_=evidence.quote(i["id"],i["base"])
                    if not quote:return False
                    if quote.get("gold",0)>max(0,evidence.resources().get("gold",0)-settings["gold_buffer"]) or quote.get("gold",0) and not settings["gold_enabled"]:return False
                    if quote.get("crystal",0)>evidence.resources().get("bonds",0):return False
                    return True
                equip_items=[i for i in equip_items if obtainable(i)]
            equipment=[a for variant in slot_variants for a in fitting_sets(equip_items,entries,variant,weights,mounted=mounted,allow_new=allow_new,attrs=attrs,vehicle=vehicle,upgraded=not stock_fit,removal_quotes=removal_quotes,mechanics=mechanics,layout=layout)]
            equipment.sort(key=lambda a:-a[0])
            included={(cat,mid) for (cat,_),mid in zip(MODULES,signature(stock) or ())} if known_unowned else set()
            tank_item=[dict(id=tank,name=vehicle["name"],category="vehicle",count=1,base=vehicle["base_buy"],unlock=True)] if known_unowned else []
            for eq_score,eq in equipment or [(0,[])]:
                for con_score,con in cs or [(0,[])]:
                  projected,unsupported=configured_projection(attrs,eq+con+field_effects+crew_effects,mechanics,layout)
                  potential=projector(option,projected)
                  for ammo_score,ammo in ammo_choices or [(0,None)]:
                    items=tank_item+modules+(ammo or [])+eq+con
                    selected_buffer,buffer_quality=loadout_buffer(settings,evidence if available else AccountEvidence(),items) if ammo is not None and cs else (None,"unavailable")
                    if minimum_buffer is not None and selected_buffer is not None:selected_buffer=max(selected_buffer,minimum_buffer)
                    limits=spending_limits(settings,evidence.resources().get("credits"),selected_buffer,
                                           active=active,active_buffer=active_buffer,objective_cost=objective)
                    priced=evaluate(items,evidence,settings,limits,installed=installed,included=included,precious=precious) if available else None
                    complete=bool(ammo is not None and cs and len(eq)==len(slots) and (entries or zero_slots) and (stock_fit or all(i.get("retained") or vehicle_filter(i.get("filter"),vehicle) is True for i in eq)))
                    basket_affordable=priced["affordable"] if priced else None
                    priceable=complete or (route_preparation and ammo is not None and cs and (entries or zero_slots) and (stock_fit or all(i.get("retained") or vehicle_filter(i.get("filter"),vehicle) is True for i in eq)) and allow_new)
                    if available and (not (known_unowned or owned) or not priceable):
                        if priced["affordable"] is True:priced["affordable"]=None
                        priced["unknown"].append("Ownership or complete fitting evidence unavailable")
                    result=dict(tank=vehicle,role=p["role"],subrole=p["name"],mode=mode,score=option["score"],coverage=option["coverage"],
                                items=items,priced=priced,buffer=selected_buffer,buffer_quality=buffer_quality,
                                stock_fit=stock_fit,complete=complete,notes=notes,field_plan=field,watch_ids=list(dict.fromkeys([tank]+[i["id"] for i in items])),
                                slot_suggestions=[(i["slot"],i["slot_categories"]) for i in eq if i.get("slot_categories") and not any(s["index"]==i["slot"] and (s.get("slot") or {}).get("categories") for s in slots) and field.get("slot") and not available])
                    result["projected_attrs"]=projected;result["unsupported_effects"]=unsupported+crew_unknown+field_unknown
                    result["crew_plan"]=crew_plan
                    result["reference_crew"]=reference_crew
                    result["reference_perk_names"]=crew_names
                    # Evaluate equipment + consumable + field effects as one profile
                    # estimate against the same module reference. Account restrictions
                    # affect choice, not scoring weights.
                    result["projected_score"]=potential
                    rank=(priceable if route_preparation else complete,potential if potential is not None else option["score"],eq_score+con_score+ammo_score)
                    if not available:
                        if best_key is None or rank>best_key:best_key=rank;best_result=result
                        continue
                    if fallback is None:fallback=result
                    if partial_target and priceable and selected_buffer is not None and count(evidence.resources().get("credits")) is not None:
                        # Only keep a bounded diverse set of role-ranked coherent baskets.
                        partial_candidates.append((rank,result))
                        partial_candidates.sort(key=lambda a:a[0],reverse=True)
                        partial_candidates=partial_candidates[:16]
                        if set(installed.get("equipment",{}))<={i["id"] for i in items if i["category"]=="equipment"}:
                            retained_candidates.append((rank,result))
                            retained_candidates.sort(key=lambda a:a[0],reverse=True)
                            retained_candidates=retained_candidates[:8]
                    if partial is None and basket_affordable is True:partial=result
                    if not evidence.resources() or not (known_unowned or owned):return fallback
                    if priced["affordable"] is True and (best_key is None or rank>best_key):
                        best_key=rank;selected=result
                  # Price only alternatives that can materially compete; no early
                  # claim of global optimum over untested equipment combinations.

        if best_result:return best_result
        if selected:
            budget=selected["priced"]
            combat=(live or {}).get("xp");free=budget.get("free_xp_available")
            # Optional field choices must not consume XP reserved by the active
            # route; route preparation itself prioritises mandatory loadout and
            # crew and leaves field work for the final checklist.
            if active:
                reserved=[r for r in route if r.get("kind")=="research" and not r.get("forecast")]
                if type(combat) is int:combat=max(0,combat-sum(r.get("combat_xp",0) or 0 for r in reserved if r.get("tank_id")==tank))
                if type(free) is int:free=max(0,free-sum(r.get("free_xp",0) or 0 for r in reserved))
            actual=field_budget(selected["field_plan"],live,budget["limits"].get("credits"),combat,free,budget["total"].get("credits",0))
            if route_preparation and actual["status"]=="known_state":actual={**actual,"status":"deferred_optional"}
            selected["field_budget"]=actual
            if actual["status"]=="known_state" and actual["credits"]:
                budget["total"]["credits"]=budget["total"].get("credits",0)+actual["credits"]
            selected["crew_budget"]=training_budget(crew_plan,budget,evidence,settings)
            return selected
        if partial_target and partial_candidates:
            choices=[]
            for rank,candidate in partial_candidates+retained_candidates:
                result=partial_loadout(candidate,evidence,settings,installed,precious)
                if result is not None:choices.append((result["partial_rank"],result))
            if choices:return max(choices,key=lambda x:x[0])[1]
        if partial:
            partial["notes"]=partial["notes"]+["A partial basket fits the known budget; missing fitting/research information prevents a complete affordability claim."]
            return partial
        if fallback:return fallback
        raise ValueError("No documented configuration candidates")

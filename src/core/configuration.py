"""Factual configuration, fitting definitions and necessary provision costs."""
import json,sqlite3,time
from itertools import product
from math import floor, isfinite
from .compatibility import records, observed, compact_id
from .module_facts import signature,obj,ModuleFacts
from .module_selection import select_modules,gun_ammo_match,shell_type
from .loadout_selection import choose_build,build_order,family,dominates,measured_rows,resolve_equipment_ids
from .configuration_rules import configured_projection,field_budget,field_observation,active_field_effects
from .crew import CrewService,training_budget
from .configuration_rules import FieldTrees, kpis, currency, numeric
from .official_roles import resolve
from .field_advice import recommend_fields,apply_choice,choice_label
from .affordability import AccountEvidence, installed_quantities, evaluate, loadout_buffer, spending_limits, money, count

MODULES=(("chassis","chassis"),("engine","engines"),("radio","radios"),("fuelTank","fuelTanks"),("turret","turrets"),("gun","guns"))
NORMAL_CONSUMABLES={"handExtinguishers","autoExtinguishers","smallMedkit","largeMedkit","smallRepairkit","largeRepairkit"}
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
    def field_plan(self,vehicle,c):
        if self.fields is None:self.fields=FieldTrees(self.cache.list("definition"))
        candidates=c.get("field_tree_candidates") or []
        tree=self.cache.get("definition",candidates[0]) if len(candidates)==1 else None
        return self.fields.plan(vehicle,tree)
    def context(self,tank):
        self.check()
        if tank not in self.contexts:
            c=self.cache.get("compatibility",tank) or {}
            rows=self.cache.native("vehicle_context",tank)
            native=rows[0] if len(rows)==1 else {}
            fit=self.cache.get("fit_profile",c.get("fit_profile")) or {}
            self.contexts[tank]=(c,native,fit.get("entries",[]))
        return self.contexts[tank]
    def ammunition(self,native,modules,extra_capacity=0,actual_capacity=None):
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
        return [{**inventory[mid],"count":n,"shell_kind":observed(byid[mid]["shell"].get("kind"))} for mid,n in alloc if n>0]

def no_fit_slots(vehicle,compat,native,entries):
    """The published tier-I vehicle contexts have zero slots and no stock
    fit profile. Do not treat other absent fit observations as zero slots.
    """
    return bool(vehicle and vehicle.get("tier")==1 and native.get("slots")==[] and compat.get("fit_profile") is None and not entries)

def consumable_sets(items,entries):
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
        sets.append([{**i,"slot":s} for s,i in zip(slots,rows)])
    return sets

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
    # Preserve reserve and current compatible equipment.
    # Current installed items that are not selected are retained, not destroyed.
    return {**candidate,"items":chosen,"priced":priced,"complete":False,"partial_target":True,
            "unverified_partial":list(dict.fromkeys(unverified)),
            "notes":candidate["notes"]+["Partial necessary setup within the full-loadout reserve; unavailable improvements deferred."]}

def mounted_signature(row):
    m=obj(obj(row).get('modules'));a=tuple(obj(m.get(k)).get('id') for k,_ in MODULES)
    return a if all(type(i) is int and i>0 for i in a) else None

def as_modules(sig):
    return {'chassis':sig[0],'engine':sig[1],'radio':sig[2],'fuelTank':sig[3],'turrets':[[sig[4],sig[5]]]}

def necessary_supplies(ref,tank,sig,e,settings):
    """Documented ammunition and cheapest compatible ordinary supplies.
    Preserve complete existing compatible ammo and prefer installed consumables.
    """
    if not sig:return [],None
    c,native,entries=ref.context(tank);cat=ref.catalogue();row=e.vehicle(tank)
    shells=ref.ammunition(native,as_modules(sig),actual_capacity=obj(row).get('ammo_capacity') if mounted_signature(row)==sig else None)
    if not shells:return [],None
    actual=installed_quantities(row)
    if mounted_signature(row)==sig and isinstance(obj(row).get('ammunition'),list):
        current=actual.get('ammunition',{})
        context=next((g for group in native.get('turret_groups',[]) for t in group if obj(t.get('turret')).get('compactDescr',{}).get('value')==sig[4] for g in t.get('guns',[]) if obj(g.get('compactDescr')).get('value')==sig[5]),None)
        legal={s['shell_id'] for s in obj(context).get('shots',[]) if 'shell_id' in s}
        if current and set(current)<=legal and sum(current.values())==sum(x['count'] for x in shells):
            shells=[{**ref.item('ammunition','ammunition',i),'count':n} for i,n in current.items() if n>0]
    ordinary=[i for i in cat['items']['consumables'] if i['internal'] in NORMAL_CONSUMABLES]
    sets=consumable_sets(ordinary,entries)
    if not sets:
        if no_fit_slots(ref.cache.get('vehicle',tank),c,native,entries):return shells,loadout_buffer(settings,e,shells)[0]
        return shells,None
    def priority(rows):
        return (0 if any('repairkit' in i['tags'] for i in rows) else 1,
                sum(i['id'] not in actual.get('consumables',{}) for i in rows),
                sum((money(i['base']) or {}).get('credits',10**9) for i in rows),
                0 if any(i['internal']=='smallRepairkit' for i in rows) else 1)
    items=shells+min(sets,key=priority)
    return items,loadout_buffer(settings,e,items)[0]

def slot_categories(native,live):
    rows=(live or {}).get("equipment_slots") or native.get("slots") or []
    return {x["index"]:obj(x.get("slot")).get("categories",[]) for x in rows if type(x.get("index")) is int}

def equipment_transactions(build,e,tank,live,installed,precious):
    """Use existing installed/depot gear; replace only with verified removal
    transactions. An already mounted equivalent/better family is not bought again."""
    selected={i["id"] for i in build};held=installed.get("equipment",{})
    sources=e.removal_sources(tank)
    removals=[q for q in sources if q["destination"] and q["id"] not in selected]
    if set(held)-selected != {q["id"] for q in removals}:return None
    actual=(live or {}).get("equipment") or []
    # If mounted gear would move slots, require a verified removal quote;
    # avoid asserting free rearrangement. Prefer its actual slot.
    for i in build:
        if i["id"] in held and (i["slot"]>=len(actual) or obj(actual[i["slot"]]).get("id")!=i["id"]):return None
    dest=[dict(i) for i in build]
    for q in removals:
        target=next((i for i in dest if i["slot"]==q["slot"]),None)
        if not target:return None
        target["remove_for_slot"]=q
    if precious:
        for i in dest:i["transfer_sources"]=[q for q in sources if not q["destination"] and q["id"]==i["id"]]
    return dest

def observed_ammo(ref,native,sig,pro,capacity):
    if not pro or gun_ammo_match(native,pro)!=sig[-1]:return None
    guns=[g for group in native.get("turret_groups",[]) for t in group if observed(obj(t.get("turret")).get("compactDescr"))==sig[4] for g in t.get("guns",[]) if observed(g.get("compactDescr"))==sig[5]]
    if len(guns)!=1:return None
    shots=guns[0].get("shots",[]);ammo=pro["ammo"]
    if len(shots)!=len(ammo) or sum(a["count"] for a in ammo)!=capacity:return None
    if [shell_type(observed(obj(s.get("shell")).get("kind"))) for s in shots]!=[shell_type(a["type"]) for a in ammo]:return None
    return [{**ref.item("ammunition","ammunition",s["shell_id"]),"count":a["count"]} for s,a in zip(shots,ammo) if a["count"]>0]

def observed_fields(plan,table):
    """Accept exact native choice identifiers only; reject ambiguous or
    unmapped rows and never invent a field modification from its position."""
    pairs=[s for s in plan["steps"] if s["type"]=="pair_modification"]
    lookup={}
    for s in pairs:
        for c in s.get("choices",[]):
            for key in set((c["name"],c.get("image"),c.get("label"),choice_label(c))):
                if key:lookup.setdefault(key,[]).append((s,c))
    candidates=[]
    for row in measured_rows(table):
        keys=row.get("item_keys") or row["items"]
        matches=[]
        for index,(key,label) in enumerate(zip(keys,row["items"])):
            if index in row.get("disabled_indices",[]):continue
            found=lookup.get(key,[]) or lookup.get(label,[])
            if len(found)==1:
                step,choice=found[0]
                matches.append((step,{**choice,"display_name":label} if label!=key else choice))
        if not matches or len({s["id"] for s,c in matches})!=len(matches):continue
        candidates.append((row,keys,matches))
    candidates.sort(key=lambda x:len(x[1])!=len(x[2]))
    for row,keys,matches in candidates:
        for step,choice in matches:
            apply_choice(plan,step,choice,"Tomato.gg observed combination")
        return {**row,"matched_choices":len(matches),"unmapped_choices":len(keys)-len(matches)}
    return None

class SetupService:
    """Factual configuration and affordability foundation for Sections 03/04."""
    def __init__(self,cache,statistics=None):
        self.cache=cache;self.ref=SetupReference(cache);self.crew=CrewService(cache,statistics);self.facts=ModuleFacts(cache);self.statistics=statistics
    def evidence(self,tank,kind):
        if self.statistics is None:return None
        try:return self.statistics.get(tank,kind)
        except (ValueError,OSError,sqlite3.Error):return None
    def recommended_module_sets(self,tank,current,policy):
        if policy=="Minimal":return []
        v=self.cache.get("vehicle",tank)
        if not v:return []
        ev=self.evidence(tank,"pro-loadouts");pro=ev.data if ev else None
        match=gun_ammo_match(self.ref.context(tank)[1],pro)
        return select_modules(v,self.facts.options(tank),current,policy,match)
    def calculate(self,tank,mode,settings,state=None,*,route_preparation=False,allowed_signature=None,minimum_buffer=None,precious=True,partial_target=False,policy=None):
        if mode not in ("Best","Available"):raise ValueError("Unknown setup mode")
        vehicle=self.cache.get("vehicle",tank)
        if not vehicle:raise ValueError("Unknown tank")
        official=resolve(vehicle)
        c,native,entries=self.ref.context(tank)
        e=AccountEvidence(state,self.cache.reference.active["game_version"])
        live=e.vehicle(tank);mounted=mounted_signature(live)
        stock=signature(obj(c.get("automatic_defaults")).get("stock"))
        sig=allowed_signature or mounted or stock
        if not sig:raise ValueError("No observed module configuration")
        module_choice=None
        if allowed_signature and allowed_signature not in (mounted,stock) and not any(signature(x["modules"])==allowed_signature for x in self.facts.options(tank)):
            raise ValueError("Unverified module configuration")
        if mode=="Best" and not allowed_signature:
            choices=self.recommended_module_sets(tank,sig,"Best")
            if choices:module_choice=choices[0];sig=signature(module_choice["modules"])
        analytics=self.evidence(tank,"loadouts")
        pro_evidence=self.evidence(tank,"pro-loadouts")
        tables=(analytics.data or {}).get("tables",{}) if analytics and policy!="Minimal" else {}
        pro=(pro_evidence.data or {}) if pro_evidence else {}
        notes=[]
        for name,ev in (("Loadout analytics",analytics),("Public player build",pro_evidence)):
            age=(" · "+str(max(0,int((time.time()-ev.retrieved_at)/3600)))+"h since retrieval") if ev and ev.retrieved_at is not None else ""
            notes.append(name+": "+(ev.status if ev else "unavailable")+age)
        quality="reference or live prices"
        known_unowned=isinstance(live,dict) and "inventory_id" in live and live["inventory_id"] is None
        owned=isinstance(live,dict) and live.get("inventory_id") is not None
        included={(k,mid) for (k,_),mid in zip(MODULES,stock or ())} if known_unowned else set()
        vehicle_items=[dict(id=tank,name=vehicle["name"],category="vehicle",count=1,base=vehicle["base_buy"],unlock=True)] if known_unowned else []
        installed=installed_quantities(live)
        progress=(state or {}).get("progression") or {};route=progress.get("route") or [];step=route[0] if route else {}
        active=bool(progress.get("target") and progress["target"].get("status")!="completed") and not route_preparation
        def price_basket(items):
            buffer=loadout_buffer(settings,e,items)[0]
            if buffer is not None and minimum_buffer is not None:buffer=max(buffer,minimum_buffer)
            limits=spending_limits(settings,e.resources().get("credits"),buffer,active=active,active_buffer=step.get("wallet_buffer"),objective_cost=step.get("credit_cost"))
            priced=evaluate(items,e,settings,limits,installed=installed,included=included,precious=precious)
            if not (known_unowned or owned) or (owned and not mounted) or buffer is None:
                priced["affordable"]=None
                priced["unknown"].append("Ownership, mounted configuration or reserve not established; no purchase recommendation.")
            return buffer,priced
        def baseline(sig):
            supply,_=necessary_supplies(self.ref,tank,sig,e,settings)
            mods=[{**self.ref.item(k,n,mid),"unlock":bool(mounted and mid!=mounted[j] and (k,mid) not in included)} for j,((k,n),mid) in enumerate(zip(MODULES,sig))]
            return vehicle_items+mods+supply
        items=baseline(sig)
        # Available selects an affordable researched improvement, never
        # treats a forecast research purchase as a live actionable mount.
        if mode=="Available" and not allowed_signature and mounted and owned and policy!="Minimal":
            for candidate in self.recommended_module_sets(tank,sig,"Available"):
                alt=signature(candidate["modules"])
                if any(a!=b and e.unlocked(a) is not True for a,b in zip(alt,mounted)):continue
                trial=baseline(alt)
                if price_basket(trial)[1]["affordable"] is True:
                    sig=alt;items=trial;module_choice=candidate;break
        cat=self.ref.catalogue()["items"]
        slots=slot_categories(native,live)
        eq_items=cat["equipment"]
        held=installed.get("equipment",{})
        if mode=="Available" and policy=="Optimal":
            # Ordinary purchases only; stronger already-held equipment is
            # eligible, but no new variant spending on intermediate tanks.
            eq_items=[i for i in eq_items if i.get("categories") or i["id"] in held or (e.depot("equipment",i["id"]) or 0)>0]
        if mode=="Available" and not precious:
            eq_items=[i for i in eq_items if not str(i.get("internal","")).startswith("modernized") or i["id"] in held or (e.depot("equipment",i["id"]) or 0)>0]
        equipment_table=tables.get("Equipment (In-game)")
        preview_row,preview_builds=choose_build(equipment_table,eq_items,entries,vehicle,slots,"equipment")
        # Stock fit evidence cannot establish a rammer on a different gun.
        # Keep the statistical recommendation visible, but conditional.
        nonstock=bool(stock and sig[-1]!=stock[-1])
        if nonstock:
            eq_items=[i for i in eq_items if family(i)!="tankRammer"]
        eqrow,builds=choose_build(equipment_table,eq_items,entries,vehicle,slots,"equipment") if nonstock else (preview_row,preview_builds)
        equipment_preview=[]
        preview_best=[]
        if preview_row and preview_builds:
            preview_best=next(build_order(preview_builds))
            equipment_preview=[{**i,"fit_status":"Verify gun compatibility" if nonstock and family(i)=="tankRammer" else "Reference fit"} for i in preview_best]
        equipment_source="Tomato.gg loadout analytics" if preview_row else None
        if not preview_row and pro.get("equipment"):
            # A public player build is evidence of a build, NOT aggregate usage.
            from .loadout_selection import fitted_combinations
            observed=dict(items=pro["equipment"],item_keys=pro.get("equipment_keys") or pro["equipment"])
            raw=list(fitted_combinations(observed,cat["equipment"],entries,vehicle,slots,"equipment"))
            if raw:
                equipment_preview=[{**i,"fit_status":"Verify gun compatibility" if nonstock and family(i)=="tankRammer" else "Reference fit"} for i in next(build_order(raw))]
                equipment_source="Single public player build; usage and adjusted WR unavailable"
        equipment_issue=None
        if not equipment_preview:
            equipment_issue=("Measured combinations could not be matched to verified compatible equipment." if equipment_table else "Equipment analytics unavailable; no verified public build.")
        elif not eqrow or eqrow!=preview_row:
            notes.append("Preferred equipment build shown separately; current module fit or spending rules may defer installation.")
        selected_equipment=[]
        if eqrow:
            notes.append("Observed equipment families: "+", ".join(eqrow["items"])+f" — {eqrow['usage_pct']}% usage, {eqrow['adjusted_wr_pp']:+g} pp adjusted WR"+(" (non-positive fallback)" if eqrow["adjusted_wr_pp"]<=0 else ""))
            if mode=="Best":selected_equipment=preview_best if builds is preview_builds else next(build_order(builds))
            else:
                ordered=list(build_order(builds))
                held=installed.get("equipment",{})
                def reuse(b):return (-sum(i["id"] in held or (e.depot("equipment",i["id"]) or 0)>0 for i in b),sum(i["id"] not in held for i in b))
                ordered.sort(key=reuse)
                for build in ordered:
                    # Do not consume target-only experimental components on an intermediate.
                    if not precious and any(str(i.get("internal","")).startswith("modernized") and i["id"] not in held and not (e.depot("equipment",i["id"]) or 0) for i in build):continue
                    if any(family(old)==family(i) and (dominates(old,i) or not dominates(i,old)) and old["id"]!=i["id"] for i in build for old in cat["equipment"] if old["id"] in held):continue
                    tx=equipment_transactions(build,e,tank,live,installed,precious)
                    if tx and price_basket(items+tx)[1]["affordable"] is True:
                        selected_equipment=tx;break
                if not selected_equipment and not held:
                    for i in ordered[0]:
                        trial=selected_equipment+[i]
                        if price_basket(items+trial)[1]["affordable"] is True:selected_equipment=trial
                if len(selected_equipment)!=len(eqrow["items"]):notes.append("Observed combination not fully affordable or removal/compatibility evidence unavailable; remaining items deferred.")
        else:notes.append("No actionable compatible measured equipment combination; no optional purchase inferred.")
        if mode=="Available" and not selected_equipment:
            for i in cat["equipment"]:
                if i["id"] in installed.get("equipment",{}):
                    slot=next((j for j,x in enumerate(obj(live).get("equipment") or []) if obj(x).get("id")==i["id"]),None)
                    selected_equipment.append({**i,"slot":slot,"slot_categories":slots.get(slot,[]),"vehicle_class":vehicle.get("class")})
        # Provision policy: observed ammo belongs only to matching equipment
        # families and uniquely identified gun, never a different pro build.
        ammo=[i for i in items if i["category"]=="ammunition"]
        pro_families=pro.get("equipment_keys") or pro.get("equipment",[])
        by_internal={i["internal"]:family(i) for i in cat["equipment"]}
        pro_families=[by_internal.get(k,k) for k in pro_families]
        if policy!="Optimal" and eqrow and set(pro_families)==set(eqrow.get("item_keys") or eqrow["items"]) and len(selected_equipment)==len(eqrow["items"]):
            alt=observed_ammo(self.ref,native,sig,pro,sum(i["count"] for i in ammo))
            if alt:
                trial=[i for i in items if i["category"]!="ammunition"]+alt
                if mode=="Best" or price_basket(trial+selected_equipment)[1]["affordable"] is True:
                    items=trial;notes.append("Ammunition from matching public player build (not aggregate popularity).")
        conitems=cat["consumables"]
        if mode=="Available" and policy=="Optimal":
            conitems=[i for i in conitems if i["internal"] in NORMAL_CONSUMABLES or i["id"] in installed.get("consumables",{})]
        conrow,conbuilds=choose_build(tables.get("Consumables (In-game)"),conitems,entries,vehicle,{},"consumables")
        if conrow:
            for b in conbuilds:
                trial=[i for i in items if i["category"]!="consumables"]+b
                if mode=="Best" or price_basket(trial+selected_equipment)[1]["affordable"] is True:
                    items=trial;notes.append(f"Observed consumables: {conrow['usage_pct']}% usage, {conrow['adjusted_wr_pp']:+g} pp adjusted WR.");break
        items+=selected_equipment
        buffer,priced=price_basket(items)
        if mode=="Best":priced=None
        field=self.ref.field_plan(vehicle,c)
        fieldrow=observed_fields(field,tables.get("Field Mods (In-game)"))
        if fieldrow:notes.append(f"Observed field combination: {fieldrow['usage_pct']}% usage, {fieldrow['adjusted_wr_pp']:+g} pp adjusted WR; {fieldrow['matched_choices']} mapped, {fieldrow['unmapped_choices']} deferred.")
        elif field["steps"]:notes.append("Exact statistical field choices unavailable; native role characteristics used where supported.")
        if policy!="Minimal":recommend_fields(field,vehicle)
        seen=field_observation(field,live)
        for field_step in field.get("steps",[]):
            if seen is None:field_step["unlock_status"]="Unlock status unknown"
            elif field_step["id"] not in seen[0]:field_step["unlock_status"]="Locked"
            elif field_step.get("choice") and seen[1].get(str(field_step["id"]))==field_step["choice"]["name"]:field_step["unlock_status"]="Selected"
            else:field_step["unlock_status"]="Unlocked"
        fb=None
        if mode=="Available" and priced and priced["affordable"] is True and fieldrow and policy not in ("Minimal","Optimal"):
            combat=count(obj(e.section("combat_xp")).get(str(tank)))
            if combat is not None and field_observation(field,live) is not None:
                fb=field_budget(field,live,priced["limits"]["credits"],combat,priced["free_xp_available"],priced["total"].get("credits",0))
        if module_choice:notes.append("Role improvements: "+", ".join(module_choice["improvements"])+"; trade-offs: "+(", ".join(module_choice["tradeoffs"]) or "none observed")+".")
        # Preserve the factual projection; forecast, not a verified server combination.
        projection=None;unsupported=[]
        if selected_equipment or module_choice:
            fact=next((o for o in self.facts.options(tank) if signature(o["modules"])==sig),None)
            if fact:
                field_effects=field["effects"] if mode=="Best" else active_field_effects(field,live)[0]
                projection,unsupported=configured_projection(fact["attrs"],selected_equipment+[i for i in items if i["category"]=="consumables"]+field_effects,fact["mechanics"],self.crew.ref.layout(tank) or [])
        current_configuration={}
        native_categories=dict(MODULES,ammunition="ammunition",equipment="equipment",consumables="consumables")
        catalogue_names={(i["category"],i["id"]):i["name"] for group in cat.values() for i in group}
        for category,quantities in installed.items():
            current_configuration[category]=[]
            for mid,amount in quantities.items():
                name=catalogue_names.get((category,mid))
                if name is None:name=self.ref.item(category,native_categories[category],mid)["name"]
                current_configuration[category].append({"id":mid,"name":name,"count":amount})
        result=dict(current_configuration=current_configuration,current_configuration_quality="Live observation" if e.live else "Cached observation",tank=vehicle,official_role=official.role or official.vehicle_class,mode=mode,items=items,priced=priced,buffer=buffer,buffer_quality=quality,stock_fit=sig==stock,
                    complete=False,notes=notes,watch_ids=[i["id"] for i in items],crew_plan=self.crew.plan(tank,state,settings),field_plan=field,field_budget=fb,
                    recommendation_status="evidence_available" if analytics and analytics.data else "evidence_unavailable",module_choice=module_choice,module_signature=sig,equipment_evidence=eqrow,equipment_preview=equipment_preview,equipment_preview_evidence=preview_row,equipment_source=equipment_source,equipment_issue=equipment_issue,field_evidence=fieldrow,projection=projection,projection_unknown=unsupported)
        if partial_target and priced and priced["affordable"] is not True:
            partial=partial_loadout(result,e,settings,installed,precious)
            if partial:return partial
        return result

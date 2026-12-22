"""Factual configuration, fitting definitions and necessary provision costs."""
import json
from itertools import product
from math import floor, isfinite
from .compatibility import records, observed, compact_id
from .module_facts import signature,obj
from .crew import CrewService,training_budget
from .configuration_rules import FieldTrees, kpis, currency, numeric
from .official_roles import resolve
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

class SetupService:
    """Factual configuration and affordability foundation for Sections 03/04."""
    def __init__(self,cache):
        self.cache=cache;self.ref=SetupReference(cache);self.crew=CrewService(cache)
    def recommended_module_sets(self,tank,current,policy):
        """03A supplies evidence-backed improving module sets. No invented choices."""
        return []
    def calculate(self,tank,mode,settings,state=None,*,route_preparation=False,allowed_signature=None,minimum_buffer=None,precious=True,partial_target=False):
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
        if allowed_signature and allowed_signature not in (mounted,stock):raise ValueError("Unverified module configuration")
        supplies,buffer=necessary_supplies(self.ref,tank,sig,e,settings)
        quality="reference or live prices"
        if buffer is not None and minimum_buffer is not None:buffer=max(buffer,minimum_buffer)
        module_items=[self.ref.item(k,n,mid) for (k,n),mid in zip(MODULES,sig)]
        known_unowned=isinstance(live,dict) and "inventory_id" in live and live["inventory_id"] is None
        owned=isinstance(live,dict) and live.get("inventory_id") is not None
        included={(k,mid) for (k,_),mid in zip(MODULES,stock or ())} if known_unowned else set()
        vehicle_items=[dict(id=tank,name=vehicle["name"],category="vehicle",count=1,base=vehicle["base_buy"],unlock=True)] if known_unowned else []
        items=vehicle_items+module_items+supplies
        installed=installed_quantities(live)
        progress=(state or {}).get("progression") or {};route=progress.get("route") or [];step=route[0] if route else {}
        active=bool(progress.get("target") and progress["target"].get("status")!="completed") and not route_preparation
        limits=spending_limits(settings,e.resources().get("credits"),buffer,active=active,active_buffer=step.get("wallet_buffer"),objective_cost=step.get("credit_cost"))
        priced=evaluate(items,e,settings,limits,installed=installed,included=included,precious=precious) if mode=="Available" else None
        if priced and (not (known_unowned or owned) or (owned and not mounted) or buffer is None):
            priced["affordable"]=None
            priced["unknown"].append("Ownership, mounted configuration or reserve not established; no purchase recommendation.")
        notes=["Observed mounted modules (or published stock when unavailable).",
               "Optional module, equipment, field and perk recommendations await Sections 03 and 04. No optional purchases inferred."]
        result=dict(tank=vehicle,official_role=official.role or official.vehicle_class,mode=mode,items=items,priced=priced,buffer=buffer,buffer_quality=quality,stock_fit=sig==stock,
                    complete=False,notes=notes,watch_ids=[i["id"] for i in items],crew_plan=self.crew.plan(tank,state,settings),field_plan=self.ref.field_plan(vehicle,c),
                    recommendation_status="awaiting_empirical_configuration")
        if partial_target and priced and priced["affordable"] is not True:
            partial=partial_loadout(result,e,settings,installed,precious)
            if partial:return partial
        return result

"""Advisory account-aware resource arithmetic. No purchases or game writes.

Based on Full inventory's separate currency/quote/quantity semantics. A missing
price or quantity is not zero; saved/reference observations are estimates only.
"""
from collections import Counter
from .foundation import wallet_buffer

CURRENCIES=("credits","gold","crystal","eventCoin","bpcoin","equipCoin")
MODULE_CATEGORIES={"chassis":"CHASSIS","engine":"ENGINE","radio":"RADIO","fuelTank":"FUEL_TANK","turret":"TURRET","gun":"GUN"}
DEPOT_CATEGORIES={"ammunition":"SHELL","equipment":"OPTIONALDEVICE","consumables":"EQUIPMENT",**MODULE_CATEGORIES}
PRECIOUS=frozenset(("blueprints","crew_books","experimental_components","demount_kits"))

def count(value):
    return value if type(value) is int and 0<=value<=9007199254740991 else None

def money(value):
    """Keep only explicit non-negative currencies; no invented exchange rates.
    Zero-only shop records cannot establish a purchasable item.
    """
    if not isinstance(value,dict) or any(k not in CURRENCIES or (v is not None and count(v) is None) for k,v in value.items()):return None
    clean={k:v for k,v in value.items() if v is not None and v>0}
    return clean or None

def precious_allowed(resource,*,standalone=False,target=False,target_crew=False):
    if resource not in PRECIOUS:raise ValueError("Unknown precious resource")
    return bool(standalone or target or resource=="crew_books" and target_crew)

def spending_limits(settings,wallet,selected_buffer,*,active=False,active_buffer=None,objective_cost=None,protect_objective=True):
    """Higher buffer, not sum; protect accumulated immediate funds, not all route.
    Unknown active reserve or immediate cost blocks a positive spending claim.
    """
    values=(wallet,selected_buffer)
    if any(count(v) is None for v in values) or active and count(active_buffer) is None:
        return {"buffer":None,"objective_reserved":None,"credits":None}
    reserve=max(selected_buffer,active_buffer) if active else selected_buffer
    available=max(0,wallet-reserve)
    if active and protect_objective:
        if count(objective_cost) is None:return {"buffer":reserve,"objective_reserved":None,"credits":None}
        objective=min(available,objective_cost)
    else:objective=0
    return {"buffer":reserve,"objective_reserved":objective,"credits":max(0,available-objective)}

class AccountEvidence:
    """Consume the account transaction's normalized data and source quality.
    A partial domain may contain valid item-specific values, but a missing
    observation cannot prove zero stock, an unlock, or a purchasable item.
    """
    def __init__(self,state=None,patch=None):
        self.state=state or {};self.sections=self.state.get("sections") or {}
        self.quality=(self.sections.get("sync_quality") or {}).get("data") or {}
        self.patch=patch
        self.live=bool(self.state.get("live") and self.quality.get("game_version")==patch)
    def section(self,name):
        record=self.sections.get(name) or {};quality=(self.quality.get("sections") or {}).get(name)
        if not quality or quality.get("status") not in ("ok","partial") or quality.get("sampled_at")!=record.get("synced_at"):
            return None
        # At connection, reject samples beyond the intended cadence plus grace.
        age=(self.quality.get("heartbeat_at") or 0)-(record.get("synced_at") or 0)
        limit=85 if name in ("garage","configuration","depot","crew","barracks","research","ownership","discounts","other_resources") else 20
        if self.live and not -5<=age<=limit:return None
        return record.get("data")
    def resources(self):
        record=self.sections.get("resources") or {}
        if record.get("synced_at")!=self.quality.get("resource_at"):return {}
        if self.live and (self.quality.get("heartbeat_at") or 0)-(record.get("synced_at") or 0)>20:return {}
        return {k:v for k,v in (record.get("data") or {}).items() if k in self.quality.get("resource_fields",[]) and count(v) is not None}
    def vehicle(self,tank):
        p=self.section("priority_configuration")
        if isinstance(p,dict) and str(tank) in p:
            row=p[str(tank)]
            if isinstance(row,dict) and row.get("tank_id")==tank:return row
        # General configuration is known only with a current ownership check.
        ownership=self.section("ownership")
        general=self.section("configuration")
        if not isinstance(ownership,dict) or not isinstance(general,dict):return None
        matches=[r for r in general.get("rows",[]) if r.get("tank_id")==tank and r.get("inventory_id") in ownership.get("inventory_ids",[])]
        return matches[0] if len(matches)==1 else None
    def depot(self,category,item):
        s=self.section("depot")
        values=s.get(DEPOT_CATEGORIES.get(category,category)) if isinstance(s,dict) else None
        if not isinstance(values,dict):return None
        if str(item) not in values and (self.quality.get("sections") or {}).get("depot",{}).get("status")!="ok":return None
        return count(values.get(str(item),0))
    def unlocked(self,item):
        r=self.section("research")
        if not isinstance(r,dict) or not isinstance(r.get("unlocked_item_ids"),list) or not isinstance(r.get("initial_unlocks"),list):return None
        return item in r["unlocked_item_ids"] or item in r["initial_unlocks"]
    def quote(self,item,base=None,*,vehicle=False):
        rows=self.section("priority_prices")
        row=rows.get(str(item)) if isinstance(rows,dict) else None
        if isinstance(row,dict) and row.get("intCD")==item:
            # Personal discount price, when observed as a positive price, overrides.
            cost=money(row.get("personal_discount_price")) if vehicle else None
            cost=cost or money(row.get("buy"))
            if cost:return cost,"live" if self.live else "cached"
        cost=money(base)
        return (cost,"reference") if cost else (None,"unavailable")

def installed_quantities(vehicle):
    """Only the selected tank's observed installed items, never steal from others."""
    if not isinstance(vehicle,dict):return {}
    result={}
    for category in ("equipment","consumables","ammunition"):
        rows=vehicle.get(category)
        if not isinstance(rows,list):continue
        amounts=Counter();valid=True
        for item in rows:
            if item is None:continue
            n=count(item.get("count")) if category=="ammunition" else 1
            if n is None or count(item.get("id")) is None:valid=False;break
            amounts[item["id"]]+=n
        if valid:result[category]=dict(amounts)
    modules=vehicle.get("modules")
    if isinstance(modules,dict):
        for k in MODULE_CATEGORIES:
            item=modules.get(k)
            if isinstance(item,dict) and count(item.get("id")) is not None:result[k]={item["id"]:1}
    return result

def evaluate(items,evidence,settings,limits,*,installed=None,included=None):
    """Price a whole bundle, consuming each installed/depot unit at most once.
    Each item: id/category/count/base/name/shop; included marks stock delivered
    with a separately priced tank purchase. Unknown ownership is conservative.
    """
    installed={k:dict(v) for k,v in (installed or {}).items()}
    included=set(included or ());stock={};total=Counter();rows=[];unknown=[];blocked=[]
    estimates=not evidence.live
    for item in items:
        category=item["category"];mid=item["id"];qty=count(item["count"])
        if qty is None or qty<=0:raise ValueError("Invalid proposed quantity")
        held=installed.get(category,{})
        mounted=min(qty,held.get(mid,0));held[mid]=held.get(mid,0)-mounted
        need=qty-mounted
        delivered=min(need,1) if (category,mid) in included else 0;need-=delivered
        if delivered:included.discard((category,mid))
        key=(category,mid)
        if key not in stock:stock[key]=0 if category=="vehicle" else evidence.depot(category,mid)
        depot=stock[key]
        used=min(need,depot or 0)
        if depot is not None:stock[key]-=used
        buy=need-used
        transaction=None
        # When the desired tier cannot be mounted from stock, price the exact
        # upgrade action on a held predecessor before proposing acquisition.
        # A predecessor is consumed only once; no hypothetical direct shop buy.
        if buy==1 and category=="equipment" and item.get("upgrade_sources"):
            for upgrade in item["upgrade_sources"]:
                source_id=upgrade["id"];source_key=("equipment",source_id)
                if source_key not in stock:stock[source_key]=evidence.depot("equipment",source_id)
                q=money(upgrade["cost"])
                if q and (stock[source_key] or 0)>0:
                    stock[source_key]-=1
                    transaction={"source":source_id,"name":upgrade["name"],"cost":q}
                    break
        quote,source=evidence.quote(mid,item.get("base"),vehicle=category=="vehicle")
        if transaction:quote,source=transaction["cost"],"reference_upgrade"
        reasons=[]
        if buy and not transaction and item.get("shop") is False:reasons.append("Not a verified direct shop purchase")
        if buy and item.get("unlock") and evidence.unlocked(mid) is not True:reasons.append("Research/unlock not verified")
        if buy and depot is None and not transaction:unknown.append(item["name"]+": depot stock unknown")
        if buy and quote is None:unknown.append(item["name"]+": quote unavailable")
        if buy and source!="live":estimates=True
        cost={k:v*buy for k,v in (quote or {}).items()} if buy else {}
        for k,v in cost.items():total[k]+=v
        blocked.extend(item["name"]+": "+reason for reason in reasons)
        rows.append({**item,"mounted":mounted,"included":delivered,"depot":used,"purchase":buy,"unit_quote":quote,
                     "price_source":source,"cost":cost if not buy or quote else None,"reasons":reasons,"upgrade":transaction})
    resources=evidence.resources()
    # The XML upgrade transaction and the connector wallet use the same raw
    # equipCoin currency. No conversion or interpretation as a different balance.
    other=evidence.section("other_resources") if hasattr(evidence,"section") else None
    component_balance=count((other or {}).get("equipCoin"))
    available={"credits":limits.get("credits"),"gold":max(0,resources["gold"]-settings["gold_buffer"]) if settings["gold_enabled"] and "gold" in resources else 0 if not settings["gold_enabled"] else None,
               "crystal":resources.get("bonds"),"eventCoin":0,"bpcoin":0,"equipCoin":component_balance if any(r.get("upgrade") for r in rows) else 0}
    for k,v in total.items():
        balance=available.get(k)
        if balance is None:unknown.append(k+": available balance or reserve unavailable")
        elif balance<v:blocked.append(k+": insufficient permitted balance")
    remaining_xp=max(0,resources["free_xp"]-settings["free_xp_buffer"]) if settings["free_xp_enabled"] and "free_xp" in resources else 0 if not settings["free_xp_enabled"] else None
    return {"rows":rows,"total":dict(total),"limits":limits,"free_xp_available":remaining_xp,
            "unknown":list(dict.fromkeys(unknown)),"blocked":list(dict.fromkeys(blocked)),
            "affordable":False if blocked else None if unknown else True,
            "quality":"estimate" if estimates else "live_quote"}

def replenishment(evidence,items):
    """Full ammo + full consumables, even if depot/installed items cover purchases."""
    amount=0;sources=set()
    for item in items:
        if item["category"] not in ("ammunition","consumables"):continue
        q,src=evidence.quote(item["id"],item.get("base"));sources.add(src)
        if q is None or set(q)!={"credits"}:return None,"unavailable"
        amount+=q["credits"]*item["count"]
    return amount,"live_quote" if sources=={"live"} else "estimate"

def loadout_buffer(settings,evidence,items):
    amount,quality=replenishment(evidence,items)
    return (wallet_buffer(settings["wallet_base"],settings["wallet_multiplier"],amount,0),quality) if amount is not None else (None,quality)

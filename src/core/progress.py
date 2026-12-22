"""Progress-tab presentation and evidence-sensitive, manual setup deltas.

The research route remains the sole objective authority. Advice never purchases,
advances or replaces it and never spends resources reserved for that objective.
"""
import sqlite3
from .affordability import count, evaluate, installed_quantities, spending_limits
from .progression import RouteEvidence, mounted_signature,effective_policy
from .crew import merged_members, perk_slots

def number(n):
    return f"{n:,}" if count(n) is not None else "unknown"

def currencies(cost):
    return ", ".join(number(v)+" "+("bonds" if k=="crystal" else k)
                     for k,v in (cost or {}).items() if v)

def brief_step(row):
    title=row.get("description","Verify step")
    if row.get("kind")=="research":
        xp=row.get("xp_cost")
        if xp is None:xp=row.get("remaining_xp")
        title+=" — "+number(xp)+" XP"
    elif row.get("credit_cost"):
        title+=" — "+number(row["credit_cost"])+" credits"
    extra=currencies({k:v for k,v in (row.get("cost") or {}).items() if k!="credits"})
    if extra:title+=" — "+extra
    if row.get("conditional"):title+=" — verify in game"
    if row.get("forecast"):title+=" — forecast"
    return title

def objective_text(row,*,cached=False):
    title=row.get("description","Verify step")
    lines=[title]
    if row.get("kind")=="research":
        need=count(row.get("xp_cost"));combat=count(row.get("combat_xp"))
        free=count(row.get("free_xp"));remaining=count(row.get("remaining_xp"))
        if need is not None:
            lines.append("Combat XP "+number(combat)+" / "+number(need))
            if free:lines.append("Permitted Free XP allocated: "+number(free))
            lines.append(number(remaining)+" XP remaining" if remaining is None or remaining>0 else "XP requirement met — research in game.")
        else:lines.append(number(remaining)+" XP remaining")
    else:
        cost=count(row.get("credit_cost"));available=count(row.get("spending_credits"))
        if cost:
            lines.append("Spending credits "+number(available)+" / "+number(cost))
            if count(row.get("preparation_cost")) and row["preparation_cost"]>0:
                lines.append("Includes preparation: "+number(row["preparation_cost"])+" credits")
            lines.append("Protected wallet reserve: "+number(row.get("wallet_buffer"))+" credits")
        elif row.get("cost") is None and row.get("kind")!="verify":
            lines.append("Cost or availability not verified.")
        extra=currencies({k:v for k,v in (row.get("cost") or {}).items() if k!="credits"})
        if extra:lines.append("Also requires "+extra)
    if row.get("conditional") or row.get("forecast"):lines.append("Verify this requirement in game.")
    if cached:lines.append("Cached objective — reconnect to confirm.")
    return "\n".join(lines)

def latest_objective(row,evidence,settings):
    """Refresh the displayed resource metric immediately while the full path
    recalculation runs. The route itself still comes only from the solver."""
    r=dict(row);kind=r.get("kind");tid=r.get("tank_id");mid=r.get("item_id")
    if not evidence.live:return r
    if kind=="research":
        if evidence.unlocked(mid) is True:
            r.update(description="Research detected — updating route",kind="verify",cost={},credit_cost=0)
            return r
        need=count(r.get("xp_cost"));combat=count(evidence.xp.get(tid))
        if need is not None:
            r["combat_xp"]=min(need,combat) if combat is not None else None
            balance=count(evidence.resources().get("free_xp"))
            free=max(0,balance-settings["free_xp_buffer"]) if settings["free_xp_enabled"] and balance is not None else 0
            r["free_xp"]=min(max(0,need-combat),free) if combat is not None else 0
            r["remaining_xp"]=max(0,need-combat-r["free_xp"]) if combat is not None else None
    elif kind=="purchase_tank" and evidence.owns(tid) is True:
        r["description"]="Tank acquired — updating route"
        r["credit_cost"]=0
    elif kind in ("load","mount","mount_module"):
        held=installed_quantities(evidence.vehicle(tid))
        if type(mid) is int and held.get(r.get("category"),{}).get(mid,0)>=r.get("quantity",1):
            r["description"]="Configuration change detected — updating route"
    credit=count(evidence.resources().get("credits"));buf=count(r.get("wallet_buffer"))
    r["spending_credits"]=max(0,credit-buf) if credit is not None and buf is not None else None
    return r

def current_tank(state,evidence):
    """An owned route source, not whatever is selected in the game garage.
    A future purchase objective is not proof that its tank is already owned.
    """
    p=state.get("progression") or {};t=p.get("target") or {};rows=p.get("route") or []
    if t.get("status")=="completed":return t.get("tank_id")
    row=rows[0] if rows else {}
    candidates=[row.get("tank_id"),row.get("crew_source_tank_id"),
                t.get("current_tank_id"),t.get("crew_source")]
    for i in candidates:
        if type(i) is int and evidence.owns(i) is True:return i
    return None

class ProgressAdvice:
    def __init__(self,route_service):
        self.route=route_service

    def calculate(self,state,settings,crew_advice=()):
        p=state.get("progression") or {};target=p.get("target") or {};rows=p.get("route") or []
        e=RouteEvidence(state,self.route.cache.reference.active["game_version"])
        tid=current_tank(state,e)
        result={"status":"unavailable","tank_id":tid,"recommendations":[],"item_ids":[],"crew_ids":[]}
        if not target or target.get("status")=="completed":
            result["status"]="inactive";return result
        if not e.live:return result
        result["status"]="partial"
        out=result["recommendations"];seen=set()
        def add(row):
            identity=row["key"]
            if identity not in seen:seen.add(identity);out.append(row)
        for a in crew_advice:
            if a.get("kind")!="perk" or type(a.get("crew_id")) is not int:continue
            identity="perk:%s:%s:%s"%(a["crew_id"],a.get("role"),a.get("perk"))
            add({"key":identity,"kind":"perk","crew_id":a["crew_id"],"text":a["text"]})
        result["crew_ids"]=list(dict.fromkeys(a["crew_id"] for a in out))
        if tid is None or not rows:return result
        actual=e.vehicle(tid);sig=mounted_signature(actual)
        if not sig or not all(isinstance(actual.get(k),list) for k in ("ammunition","consumables","equipment")):return result
        vehicle=self.route.cache.get("vehicle",tid)
        if not vehicle:return result
        # Do not price speculative future modules; only the exact mounted gun.
        supplies,buffer=self.route.supplies(tid,sig,e,settings)
        if buffer is None or not supplies:return result
        result["status"]="live"
        policy=effective_policy(settings,vehicle.get("tier",1),tid==target.get("tank_id"))
        # Source evidence is cache-only during account refresh; the route
        # demand coordinator owns network access. Exact mounted configuration
        # plus protected immediate-objective spend constrain recommendations.
        setup=None
        if policy!="Minimal" and hasattr(self.route,"setup"):
            try:
                setup=self.route.setup.calculate(tid,"Available",settings,state,allowed_signature=sig,
                    minimum_buffer=buffer,precious=tid==target.get("tank_id"),policy=policy)
            except (ValueError,KeyError,TypeError,OSError,sqlite3.Error):
                result["evidence_status"]="evidence_unavailable"
        if setup:
            result["evidence_status"]=setup.get("recommendation_status","evidence_unavailable")
            if setup.get("priced",{}).get("affordable") is True:
                supplies=[i for i in setup["items"] if i["category"] in ("ammunition","consumables","equipment")]
                buffer=setup["buffer"]
        members=merged_members(e)
        slots=actual.get("crew_slots")
        if not isinstance(slots,list) or any(
            not isinstance(slot,dict) or slot.get("crew_id") is not None and (
                str(slot["crew_id"]) not in members or any(
                    p["status"] in ("Unknown","Unavailable","Slots unknown","Further slots unknown")
                    for p in perk_slots(members[str(slot["crew_id"])])))
            for slot in (slots or [])):
            result["status"]="partial"
        first=rows[0];held=installed_quantities(actual)
        result["item_ids"]=list(dict.fromkeys(i["id"] for i in supplies))
        limits=spending_limits(settings,e.resources().get("credits"),buffer,active=True,
                               active_buffer=first.get("wallet_buffer"),
                               objective_cost=first.get("credit_cost"))
        missing=[i for i in supplies if held.get(i["category"],{}).get(i["id"],0)<i["count"]]
        # Price the complete supply delta jointly, not each line in isolation.
        # Reserve the immediate objective, unless the same purchase is already
        # that objective; route advice below labels that rather than double-spends.
        priced=setup["priced"] if setup and setup.get("priced",{}).get("affordable") is True else evaluate(supplies,e,settings,limits,installed=held,precious=False)
        route_keys={(r.get("category"),r.get("item_id")) for r in rows
                    if r.get("tank_id")==tid and not r.get("forecast") and r.get("kind") in ("load","mount","buy_supply")}
        for i in missing:
            cat=i["category"];mid=i["id"];have=held.get(cat,{}).get(mid,0)
            if cat=="equipment" and (cat,mid) not in route_keys and (not setup or setup.get("priced",{}).get("affordable") is not True):continue
            if (cat,mid) in route_keys:
                note="included in research path"
            elif priced["affordable"] is True:
                note=("affordable" if priced["quality"]=="live_quote" else "estimated affordable")+" after objective and wallet reserves"
            elif priced["affordable"] is False:
                note="not currently affordable within protected funds"
            else:note="verify stock, cost or reserve before spending"
            add({"key":f"supply:{tid}:{cat}:{mid}","kind":cat,"tank_id":tid,"item_id":mid,
                 "text":f"{i['name']}: {have}/{i['count']} "+("mounted" if cat=="equipment" else "loaded")+f" — {note}."})
        # A role-improving purchase may become newly actionable when the wallet
        # or depot changes. The route solver has already applied policy, exact
        # mounted fitting and joint basket limits. Only the verified immediate
        # action is surfaced; never advise a speculative downstream purchase.
        if first.get("tank_id")==tid and first.get("mandatory") is False and first.get("affordable") is True and not first.get("forecast") and first.get("kind") in ("purchase_module","mount_module","buy_supply","mount","demount","research"):
            mid=first.get("item_id")
            add({"key":f"upgrade:{tid}:{first['kind']}:{mid}","kind":"upgrade","tank_id":tid,"item_id":mid,
                 "text":"Affordable role improvement (current objective): "+brief_step(first)})
            if type(mid) is int:result["item_ids"].append(mid)
        result["item_ids"]=list(dict.fromkeys(result["item_ids"]))
        if result.get("evidence_status")=="evidence_unavailable":result["status"]="partial"
        return result

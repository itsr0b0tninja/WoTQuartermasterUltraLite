"""Presentation-only projection of verified service results; no spending decisions."""
from collections import defaultdict
from ..core.progress import brief_step
from ..core.affordability import money


def route_sections(rows, vehicles):
    """Chronological grouping, including repeated visits to a tank."""
    sections=[]
    by_id={v["id"]:v for v in vehicles}
    visits=defaultdict(int)
    last=None
    for i,row in enumerate(rows):
        tank=row.get("tank_id")
        group=(tank,row.get("tank_name","Unknown tank"))
        if group!=last:
            v=by_id.get(tank,{})
            role=row.get("official_role")
            if not role and v:
                from ..core.official_roles import resolve
                try:
                    official=resolve(v)
                    role=official.role or (official.vehicle_class+" (class only)" if official.status=="class-only" else "Role unavailable")
                except ValueError:role="Role unavailable"
            title=" · ".join(str(x) for x in (group[1],f"Tier {v['tier']}" if v.get("tier") else "",role) if x)
            visits[group]+=1
            sections.append(((group,visits[group]),title,[],i==0))
            last=group
        status="Optional" if row.get("mandatory") is False else "Required" if row.get("mandatory") is True else "Verify"
        if i==0:status="Current · "+status
        if row.get("conditional") or row.get("forecast"):qual="Forecast / verify"
        elif row.get("affordable") is True:qual="Ready"
        elif row.get("affordable") is False:qual="Resources needed"
        else:qual="Not verified"
        sections[-1][2].append((status,brief_step(row),qual))
    return sections


def objective_meter(bar,row):
    """Only show known denominators and observed permitted resources."""
    need=row.get("xp_cost") if row.get("kind")=="research" else row.get("credit_cost")
    current=row.get("combat_xp") if row.get("kind")=="research" else row.get("spending_credits")
    resource="XP" if row.get("kind")=="research" else "credits"
    if resource=="XP" and type(current) is int and type(row.get("free_xp")) is int:
        current+=row["free_xp"]
    if row.get("kind")=="verify" or type(need) is not int or need<=0 or type(current) is not int or current<0:
        bar.hide();return
    # Fixed scale avoids Qt's signed 32 bit integer range for wallet values.
    bar.setRange(0,1000);bar.setValue(min(1000,current*1000//need))
    bar.setFormat(f"{current:,} / {need:,} {resource}")
    bar.setAccessibleName(f"Objective progress: {current:,} of {need:,} {resource}")
    bar.show()


def advice_sections(rows):
    groups={}
    labels={"perk":"Crew perks","equipment":"Equipment","ammunition":"Ammunition","consumables":"Consumables","upgrade":"Modules and route upgrades"}
    for r in rows:
        if r.get("text"):
            k=labels.get(r.get("kind"),"Other changes")
            groups.setdefault(k,[]).append(("Action",r["text"],""))
    return [(k,k,v,True) for k,v in groups.items()]


def crew_sections(plan,show_books):
    out=[]
    for member in plan.get("members",[]):
        name=member.get("name") or ("Recruit" if member.get("origin")=="recruit" else "Unassigned / unverified")
        rows=[("Assignment",name,member.get("origin","") + (" · Retrain" if member.get("retrain") else ""))]
        for option in member.get("training_options",[]):
            rows.append(("Training",f"{option['credits']:,} credits + {option['gold']:,} gold",option["quality"]+" · verify eligibility"))
        for group in member.get("perks",[]):
            for p in group["selected"]+group["recommended"]:
                details=p["status"]+(f" · {p['level']}%" if p.get("level") is not None else "")
                if "usage_pct" in p:details+=f" · {p['usage_pct']}% usage"
                rows.append((group["role"]+(" (bonus)" if group["bonus"] else ""),p["name"],details))
            if group.get("alternatives"):
                rows.append(("Future priorities",", ".join(p["name"] for p in group["alternatives"]),"Beyond observed slots"))
        out.append((("crew",member["slot"]),f"Seat {member['slot']+1} · {member['role']} · {name}",rows,True))
    if show_books and plan.get("books"):
        out.append(("books","Target crew book candidates",[(b["name"],", ".join(b["names"]),f"{b['stock']} available · {b['xp']:,} XP each") for b in plan["books"]]+[("Verify","Alternatives share stock; confirm eligibility in game.","")],False))
    return out


def coins(value):
    if value is None:return "Unknown"
    return ", ".join(f"{v:,} { {'crystal':'bonds'}.get(k,k) }" for k,v in value.items()) or "0"


CATEGORY={"vehicle":"Tank acquisition","chassis":"Modules","engine":"Modules","radio":"Modules","fuelTank":"Modules","turret":"Modules","gun":"Modules","equipment":"Equipment","ammunition":"Ammunition","consumables":"Consumables"}
MODULE_NAMES={"chassis":"Suspension","engine":"Engine","radio":"Radio","fuelTank":"Fuel tank","turret":"Turret","gun":"Gun"}


def configuration_sections(result):
    priced=result.get("priced")
    rows=priced["rows"] if priced else result.get("items",[])
    current=result.get("current_configuration",{})
    grouped={}
    for r in rows:
        cat=r["category"];group=CATEGORY.get(cat,cat)
        entries=grouped.setdefault(group,[])
        n=r.get("count",1)
        name=r["name"]+ (f" ×{n}" if n!=1 else "")
        prefix=MODULE_NAMES.get(cat,"")
        if r.get("slot") is not None:prefix=f"Slot {r['slot']+1}"
        if prefix:name=prefix+" · "+name
        if r.get("slot_categories"):name+=" ("+", ".join(r["slot_categories"])+")"
        if priced:
            status=[]
            if r.get("mounted"):status.append(f"Mounted {r['mounted']}")
            if r.get("included"):status.append(f"Included {r['included']}")
            if r.get("depot"):status.append(f"Depot {r['depot']}")
            if r.get("purchase"):status.append(f"Buy {r['purchase']}")
            if r.get("reasons"):status.append("Verify / deferred")
            right=coins(r.get("cost"))+" · "+r.get("price_source","unverified")
            if r.get("reasons"):right+="\n"+"; ".join(r["reasons"])
            entries.append((" / ".join(status) or "Verify",name,right))
            for removal in r.get("removals",[]):
                entries.append(("Demount",removal["name"],"1 kit" if removal["kits"] else coins(removal["fee"])))
            if r.get("upgrade"):entries.append(("Upgrade",r["upgrade"]["name"],coins(r["upgrade"]["cost"])))
        else:
            unit=money(r.get("base"))
            quote=coins({k:v*n for k,v in unit.items()}) if unit else "Price unavailable"
            entries.append(("Recommended",name,quote+" reference · not assessed" if unit else quote))
    for cat,items in current.items():
        group=CATEGORY.get(cat,cat)
        if group=="Tank acquisition":continue
        entries=grouped.setdefault(group,[])
        detail=", ".join(i["name"]+(f" ×{i['count']}" if i["count"]!=1 else "") for i in items) or "None observed"
        entries.insert(0,("Current", (MODULE_NAMES.get(cat,"")+": " if cat in MODULE_NAMES else "")+detail,result.get("current_configuration_quality","Observed")))
    return [(k,k,v,True) for k,v in grouped.items()]

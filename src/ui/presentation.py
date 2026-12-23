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
    preview=result.get("equipment_preview",[])
    if preview or result.get("equipment_issue"):
        entries=grouped.setdefault("Equipment",[])
        evidence=result.get("equipment_preview_evidence")
        if evidence:
            entries.append(("Build evidence",f"{evidence['usage_pct']:g}% usage · {evidence['adjusted_wr_pp']:+g} pp adjusted WR",f"{evidence['battles']:,} battles"))
        elif result.get("equipment_source"):entries.append(("Build evidence",result["equipment_source"],""))
        selected={r["id"] for r in rows if r["category"]=="equipment"}
        for i in preview:
            if i["id"] in selected and i["fit_status"]=="Reference fit":continue
            entries.append(("Recommended" if result.get("mode")=="Best" else "Preferred",f"Slot {i['slot']+1} · {i['name']}",i["fit_status"] if i["fit_status"]!="Reference fit" else "Reference preview · not currently selected"))
        if result.get("equipment_issue"):entries.append(("Unavailable",result["equipment_issue"],"No build invented"))
    return [(k,k,v,True) for k,v in grouped.items()]

# These are readable descriptions of native characteristics, not invented
# localised in-game names. Exact observed names take precedence.
FIELD_EFFECTS={
 "vehicleEnginePower":"engine power","vehicleStrength":"hit points",
 "vehicleAllGroundRotationSpeed":"hull traverse speed","vehicleTurretOrCuttingRotationSpeed":"turret traverse speed",
 "vehicleTurretRotationSpeed":"turret traverse speed","vehicleSpeedGain":"acceleration",
 "vehicleGunShotFullDispersion":"gun dispersion","vehicleGunAimSpeed":"aiming time",
 "vehicleGunReloadTime":"reload time","vehicleCircularVisionRadius":"view range",
 "vehicleGunShotDispersionChassisMovement":"dispersion on movement",
 "vehicleGunShotDispersionChassisRotation":"dispersion on hull traverse",
 "vehicleGunShotDispersionTurretRotation":"dispersion on turret traverse",
 "vehicleGunShotDispersionWhileGunDamaged":"dispersion with damaged gun",
 "vehicleGunShotDispersionAfterShot":"dispersion after firing",
 "vehicleChassisStrength":"track durability","vehicleChassisRepairSpeed":"track repair speed",
 "vehicleBackwardMaxSpeed":"reverse speed","vehicleForwardMaxSpeed":"forward speed",
 "vehicleCamouflage":"concealment","vehicleInvisibilityAfterShot":"concealment after firing",
 "vehPenaltyForDamagedEngine":"damaged engine penalty","vehPenaltyForDamagedAmmorack":"damaged ammo rack penalty",
 "crewStunDuration":"stun duration","crewRepeatedStunDuration":"repeated stun duration",
 "vehicleHEShellDamageResistance":"HE damage received","vehicleRamDamageResistance":"ramming damage received",
 "crewHitChance":"crew protection from injuries",
 "temperatureGunCoolingDelay":"gun cooling delay","temperatureGunCoolingPerSec":"gun cooling rate",
}
def field_effect(e):
    from ..core.configuration_rules import numeric
    v=numeric(e.get("value"));name=FIELD_EFFECTS.get(e.get("name"))
    if name is None or v is None:return "Additional effect not translated"
    if e.get("type") in ("mul","classMul"):
        return f"{(v-1)*100:+.3g}{' percentage points' if e.get('name')=='vehicleCamouflage' else '%'} {name}"
    if e.get("type")=="add" and e.get("name") in ("vehicleForwardMaxSpeed","vehicleBackwardMaxSpeed"):
        return f"{v:+g} km/h {name}"
    return f"{v:+g} {name}" if e.get("type")=="add" else "Additional effect not translated"

def field_sections(result):
    field=result.get("field_plan") or {}
    if field.get("status") in (None,"not_applicable"):return []
    rows=[]
    if field.get("status")=="unavailable":
        return [("Unavailable","Field-modification tree not available in reference database","")]
    if field.get("xp") is not None:
        rows.append(("Full plan",f"{field['xp']:,} XP + {field['credits']:,} credits","From zero · separate from equipment basket"))
    if any(s.get("unlock_status")=="Unlock status unknown" for s in field.get("steps",[])):
        rows.append(("Verify","Unlock and paid-choice status not reported by connector","Recommendations apply even before unlocking"))
    features={"shells_consumables_switch":"Alternative ammunition and consumable configuration",
              "opt_dev_boosters_switch":"Alternative equipment and directives configuration",
              "roleSlot":"Second equipment slot specialisation"}
    for step in field.get("steps",[]):
        level=step.get("level")
        prefix=f"Level {level}" if level is not None else "Field upgrade"
        cost=coins(step.get("cost"))
        unlock=step.get("unlock_status","Unlock status unknown")
        choice=step.get("choice")
        if step["type"]=="pair_modification":
            if choice:
                side=next((i+1 for i,c in enumerate(step.get("choices",[])) if c["name"]==choice["name"]),None)
                # Source labels are only used if actually observed. Otherwise
                # describe the exact side and effects, rather than guess a name.
                from ..core.field_advice import choice_label
                title=choice.get("display_name") or choice_label(choice) or f"Option {side} (in-game choice)"
                status="Recommended" if unlock!="Selected" else "Selected"
                detail="; ".join(field_effect(e) for e in choice["effects"])
                rows.append((status,f"{prefix} · {title}\n{detail}",f"{unlock} · {coins(choice['cost'])}\n{step.get('recommendation_source','Reference evidence')}"))
            else:
                rows.append(("Verify",f"{prefix} · No supported preference","Compare the available choices in game"))
                from ..core.field_advice import choice_label
                for i,c in enumerate(step.get("choices",[]),1):
                    rows.append(("",(choice_label(c) or f"Option {i}")+" · "+"; ".join(field_effect(e) for e in c["effects"]),coins(c.get("cost"))))
        else:
            effects="; ".join(field_effect(e) for e in step.get("effects",[]))
            title=features.get(step["name"],"Automatic improvement" if effects else "Additional field upgrade")
            rows.append(("Unlock",f"{prefix} · {title}"+("\n"+effects if effects else ""),f"{unlock} · {cost}"))
    if field.get("unknown"):rows.append(("Verify","Some reference definitions or effects are incomplete",""))
    budget=result.get("field_budget") or {}
    if budget.get("status") in ("known_state","from_zero_forecast"):
        rows.append(("Forecast",f"{budget['credits']:,} credits · {budget['combat_xp']:,} combat XP · {budget['free_xp']:,} free XP","Separate optional field spending"))
    elif budget.get("status")=="deferred_optional":rows.append(("Deferred","Field improvements follow required loadout and crew preparation",""))
    for slot,categories in result.get("slot_suggestions",[]):
        rows.append(("Suggested",f"Slot {slot+1}: "+", ".join(categories),"Requires slot specialisation unlock"))
    return rows

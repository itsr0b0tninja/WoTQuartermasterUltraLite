"""Read-only extraction from the public, rendered Tomato.gg page.

No calls to private endpoints, no account access, no Patreon-only content.
Keep sample populations and observed row identifiers separate.
"""
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit, quote
import json

class EvidenceUnavailable(ValueError):
    pass

TABS = {"stats": "Stats", "loadouts": "Loadout Analytics", "pro-loadouts": "Pro Loadouts"}
SOURCE = "https://tomato.gg"
DOM_SCRIPT = r"""(() => {
 const txt=e=>e?.innerText?.trim()||"", leaf=(root,label)=>[...root.querySelectorAll("*")].find(e=>!e.children.length&&e.textContent.trim()===label);
 const main=document.querySelector("main")||document.body;
 const card=(label,selector)=>{let e=leaf(main,label);for(let i=0;e&&i<6;i++,e=e.parentElement)if(e.querySelector(selector))return e;return null;};
 const selected=main.querySelector('[role=tab][aria-selected=true]');
 const result={url:location.href,tank:txt(main.querySelector("h1")),tab:txt(selected),region:[...main.querySelectorAll("button[aria-pressed=true]")].map(txt).filter(x=>["EU","NA","ASIA"].includes(x))};
 if(result.tab==="Stats"){
   const c=leaf(main,"52–56% players")||leaf(main,"52-56% players");
   const period=[...main.querySelectorAll("[role=radio],input[type=radio]")].filter(e=>e.getAttribute("aria-checked")==="true"||e.checked).map(e=>[...new Set(txt(e).split("\n").map(x=>x.trim()).filter(Boolean))].join(" "));
   result.ranking={cohort:txt(c?.parentElement),period,fixed_period:!!leaf(main,"Recent 30 Day Stats"),summary:txt(main).slice(0,2500),body:txt(main).split("\n").filter(x=>/Updated|Battles|Tank Curves/.test(x)).slice(0,24)};
 }
 if(result.tab==="Loadout Analytics"){
   result.analytics={};
   for(const label of ["Equipment (In-game)","Field Mods (In-game)","Consumables (In-game)"]){
     const c=card(label,"table"),t=c?.querySelector("table");
     if(!t)continue;
     result.analytics[label]={header:txt(c.firstElementChild),headers:[...t.querySelectorAll("thead th")].map(txt),
       rows:[...t.querySelectorAll("tbody tr")].filter(e=>e.getClientRects().length).map(row=>[...row.querySelectorAll("td")].map(td=>({text:txt(td),images:[...td.querySelectorAll("img")].map(i=>i.alt).filter(Boolean),image_paths:[...td.querySelectorAll("img")].filter(i=>i.alt).map(i=>i.getAttribute("src"))})))};
   }
   const crew=card("Crew Skills (Garage)","section");
   result.crew=crew?[...crew.querySelectorAll("section")].map(s=>{
     const h=s.querySelector("header");
     return {header:txt(h),roles:[...h?.querySelectorAll("img")||[]].map(i=>(i.getAttribute("src")||"").split("/").pop()?.replace(".webp","")),
       perks:[...s.querySelectorAll('img[src*="/crew-skills/"]')].map(img=>{let e=img.parentElement;for(let i=0;e&&e!==s&&i<5;i++,e=e.parentElement){if(e.querySelectorAll('img[src*="/crew-skills/"]').length===1&&txt(e).split("\n").length===2&&/%$/.test(txt(e)))return {id:img.alt,text:txt(e)};}return null;}).filter(Boolean)};
   }):[];
   result.crew_header=txt(crew?.firstElementChild);
 }
 if(result.tab==="Pro Loadouts"){
   const b=[...main.querySelectorAll("button")].find(x=>x.textContent.trim()==="Try in Specs");
   const c=b?.parentElement?.parentElement;
   if(c&&c.getClientRects().length&&!/unlock this feature/i.test(txt(c))&&leaf(c,"AMMO")){
     const section=label=>leaf(c,label)?.parentElement;
     const ammo=section("AMMO");
     result.pro={ammo:[...ammo?.querySelectorAll('img[src*="/shells/"]')||[]].map(i=>({type:i.alt,count:txt(i.parentElement.querySelector(".count"))})),
       equipment:[...section("EQUIPMENT")?.querySelectorAll("img")||[]].map(i=>i.alt),
       equipment_paths:[...section("EQUIPMENT")?.querySelectorAll("img")||[]].map(i=>i.getAttribute("src")),
       consumables:[...section("CONSUMABLES")?.querySelectorAll("img")||[]].map(i=>i.alt),
       specs:[...c.querySelectorAll("dt")].map(e=>({label:txt(e),value:txt(e.nextElementSibling)}))};
   }
 }
 return JSON.stringify(result);
})()"""

def tank_url(tank_id, slug, tab):
    if type(tank_id) is not int or tank_id <= 0 or tab not in TABS:
        raise ValueError("Invalid tank request")
    if not isinstance(slug,str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,100}",slug):
        raise ValueError("Invalid verified tank slug")
    return f"{SOURCE}/tanks/{tank_id}/{quote(slug)}/EU?tab={tab}"

def percent(value, low=-100, high=100):
    if not isinstance(value,str) or not re.fullmatch(r"[+\-−]?\d+(?:\.\d+)?\s*%",value.strip()):
        raise EvidenceUnavailable("Missing or malformed percentage")
    n=float(value.replace("−","-").replace("%","").strip())
    if not low<=n<=high: raise EvidenceUnavailable("Percentage out of range")
    return n

def count(value):
    if not isinstance(value,str) or not re.fullmatch(r"\d+|\d{1,3}(?:,\d{3})+",value.strip()):
        raise EvidenceUnavailable("Missing or malformed count")
    return int(value.replace(",",""))

def parse_snapshot(snapshot,tank_id,tab):
    """Reject wrong identity/region/tab; never make a missing rank a zero."""
    if isinstance(snapshot,str):
        try: snapshot=json.loads(snapshot)
        except (ValueError,TypeError) as e: raise EvidenceUnavailable("Invalid DOM payload") from e
    if not isinstance(snapshot,dict): raise EvidenceUnavailable("Missing DOM payload")
    u=urlsplit(snapshot.get("url",""))
    if u.scheme!="https" or u.hostname!="tomato.gg" or not re.fullmatch(fr"/tanks/{tank_id}/[^/]+/EU/?",u.path):
        raise EvidenceUnavailable("Wrong tank or region")
    if snapshot.get("tab")!=TABS[tab] or not snapshot.get("tank") or snapshot.get("region")!=["EU"]:
        raise EvidenceUnavailable("Wrong or unready page")
    result={"tank_id":tank_id,"tank_name":snapshot["tank"],"region":"EU","source_url":snapshot["url"],"retrieved_at":datetime.now(timezone.utc).isoformat()}
    if tab=="stats":
        r=snapshot.get("ranking",{}); cohort=r.get("cohort","")
        m=re.fullmatch(r"52[–-]56% players\s+([+\-−]?\d+(?:\.\d+)?\s*%)",cohort)
        if not m or not ("Recent 30 Days" in r.get("period",[]) or r.get("fixed_period") is True):
            raise EvidenceUnavailable("30-day 52–56% differential unavailable")
        overall=re.search(r"Updated [^\n]+\n([\d,]+)\nBattles",r.get("summary",""))
        result.update(overall_30_day_battles=count(overall[1]) if overall else None,differential_pp=percent(m[1]),period_days=30,cohort="52–56%",cohort_players=None,cohort_battles=None,source_labels=r.get("body",[]))
    elif tab=="loadouts":
        tables={}; gaps=[]
        for name in ("Equipment (In-game)","Field Mods (In-game)","Consumables (In-game)"):
            t=snapshot.get("analytics",{}).get(name)
            if not t: gaps.append(name);continue
            try:
                h=t["headers"]; i=h.index("Usage"); j=h.index("Battles"); k=h.index("Adjusted WR ±"); images=h.index("")
                rows=[]
                for row in t["rows"]:
                    if len(row)!=len(h): raise EvidenceUnavailable("Column mismatch")
                    items=row[images]["images"]
                    if not items or not all(isinstance(x,str) and x for x in items): raise EvidenceUnavailable("Unidentified combination")
                    entry={"items":items,"usage_pct":percent(row[i]["text"],0,100),"battles":count(row[j]["text"]),"adjusted_wr_pp":percent(row[k]["text"])}
                    paths=row[images].get("image_paths",[])
                    if len(paths)==len(items) and all(isinstance(p,str) and re.fullmatch(r"/(?:equipment|field-mods)/[A-Za-z0-9_]+\.webp",p) for p in paths):
                        entry["item_keys"]=[p.rsplit("/",1)[-1].removesuffix(".webp").removesuffix("_disabled") for p in paths]
                        if name=="Field Mods (In-game)":entry["disabled_indices"]=[i for i,p in enumerate(paths) if p.endswith("_disabled.webp")]
                    rows.append(entry)
                if not rows: raise EvidenceUnavailable("No measured rows")
                tables[name]={"sample_label":t["header"],"rows":rows,"coverage":"displayed rows only"}
            except (ValueError,KeyError,TypeError,IndexError):
                gaps.append(name)
        crew=[]
        for seat in snapshot.get("crew",[]):
            h=seat.get("header","").splitlines()
            if len(h)!=2 or h[-1]!="All" or not seat.get("roles"): continue
            perks=[]
            for perk in seat.get("perks",[]):
                lines=perk.get("text","").splitlines()
                try:
                    if len(lines)!=2 or not perk["id"]: continue
                    perks.append({"id":perk["id"],"name":lines[0],"usage_pct":percent(lines[1],0,100)})
                except (KeyError,ValueError):continue
            if perks: crew.append({"seat":h[0],"roles":seat["roles"],"perks":perks})
        if not crew:gaps.append("Crew Skills (Garage)")
        if not tables and not crew:raise EvidenceUnavailable("No public analytics")
        result.update(tables=tables,crew=crew,crew_sample_label=snapshot.get("crew_header"),gaps=gaps)
    else:
        p=snapshot.get("pro")
        if not p:raise EvidenceUnavailable("No free player build")
        try:
            ammo=[{"type":x["type"],"count":count(x["count"])} for x in p["ammo"]]
            if not ammo or not all(x["type"] for x in ammo):raise EvidenceUnavailable("No identified ammo")
        except (ValueError,KeyError,TypeError) as e:raise EvidenceUnavailable("Incomplete ammo evidence") from e
        result.update(ammo=ammo,equipment=p["equipment"],consumables=p["consumables"],specs=p["specs"],population="single publicly available player build")
        paths=p.get("equipment_paths",[])
        if len(paths)==len(p["equipment"]) and all(isinstance(x,str) and re.fullmatch(r"/equipment/[A-Za-z0-9_]+\.webp",x) for x in paths):
            result["equipment_keys"]=[x.rsplit("/",1)[-1].removesuffix(".webp") for x in paths]
    return result

"""Field-modification advice from native physical effects, not suitability scores."""
from .configuration_rules import numeric,MAP
from .module_selection import ROLE_ATTRIBUTES
from .official_roles import resolve

# Additional physical attributes not currently included in module projections.
# Values are (characteristics, lower is better). No summed weights.
EXTRA={
 "vehicleSpeedGain":(("terrain","power"),False),
 "vehicleChassisStrength":(("track_strength",),False),
 "vehicleChassisRepairSpeed":(("track_repair",),False),
 "vehPenaltyForDamagedEngine":(("reliability",),True),
 "vehPenaltyForDamagedAmmorack":(("reliability",),True),
 "vehicleGunShotDispersionWhileGunDamaged":(("reliability",),True),
 "vehicleGunShotDispersionAfterShot":(("gun_recovery",),True),
 "vehicleHEShellDamageResistance":(("survival",),True),
 "vehicleRamDamageResistance":(("survival",),True),
 "crewHitChance":(("survival",),False),
 "crewStunDuration":(("survival",),True),
 "crewRepeatedStunDuration":(("survival",),True),
}
# Exact common pair labels cross-checked against published tank trees:
# wotgarage.net/china/10/4145/121, /ussr/10/7169/is-7,
# /ussr/10/20225/object-268-version-4, /ussr/10/19201/t-100-lt,
# /france/10/11841/bat-chatillon-155-58.
# No guessed labels for unverified Tier XI or role-specific pairs.
PAIR_NAMES={
 "role_mediumTank_pair_1":("Module Durability Increase","Light-Alloy Mounting Points"),
 "role_mediumTank_pair_2":("Suspension Arm Tuning","Improved Sight"),
 "role_mediumTank_pair_3":("Turbocharger Tuning","Anti-Reflective Headlights Coating"),
 "role_MT_universal_pair_4":("Heavy-Gauge Nozzles","Sensitive Optics"),
 "role_MT_universal_pair_5":("Reinforced Support Rollers","Lightweight Support Rollers"),
 "role_heavyTank_pair_1":("All-Terrain Suspension","Lightweight Suspension"),
 "role_heavyTank_pair_3":("Sound Insulation","Periscope Electric Drive"),
 "role_ATSPG_pair_1":("Reinforced Suspension","Lightweight Suspension"),
 "role_ATSPG_pair_3":("Ejector Tuning","Right-Angle Periscope"),
 "role_lightTank_pair_1":("Valves Tuning (Setup 1)","Valves Tuning (Setup 2)"),
 "role_lightTank_pair_2":("Loading Mechanism Tuning","Aiming Mechanism Tuning"),
 "role_lightTank_pair_3":("Reinforced Spalling Protection","Lightweight Spalling Protection"),
 "role_SPG_pair_1":("Suspension Tweaking","Engine Tweaking"),
 "role_SPG_pair_2":("Hunter S Suite","Hunter C Suite"),
 "role_SPG_pair_3":("Hydraulics Tuning (Setup 1)","Hydraulics Tuning (Setup 2)"),
 "role_SPG_pair_4":("Loading Mechanism Tuning","Aiming Mechanism Tuning"),
}
def choice_label(choice):
    name=choice["name"]
    pair,sep,side=name.rpartition("_")
    if side in ("1","2") and pair in PAIR_NAMES:return PAIR_NAMES[pair][int(side)-1]
    if pair in ("role_heavyTank_pair_2","role_ATSPG_pair_2"):
        return {"improvedScope":"Parallax Adjustment","improvedAimingHandling":"Aiming Gears Lapping"}.get(choice.get("image"))
    return None

def direction(effect):
    name=effect.get("name");m=MAP.get(name);x=EXTRA.get(name)
    v=numeric(effect.get("value"));typ=effect.get("type")
    if v is None or typ not in ("mul","add"):return (),0
    if x:keys,lower=x
    elif m:
        keys=m[0];lower=name in ("vehicleGunReloadTime","vehicleGunAimSpeed") or "Dispersion" in name
    else:return (),0
    delta=v-(1 if typ=="mul" else 0)
    return keys, (1 if delta>0 else -1 if delta<0 else 0)*(-1 if lower else 1)

def recommend_fields(plan,vehicle):
    tag=resolve(vehicle).tag
    keys=ROLE_ATTRIBUTES.get(tag,())
    if not keys:return
    # The role's existing priorities come first. Secondary tradeoffs concern
    # ordinary mobility, gun handling and survivability; no numeric score.
    if vehicle.get("class","").lower() in ("heavytank","at-spg"):
        secondary=("survival","track_repair","track_strength","reliability","traverse","guntraverse","bloomm","bloomh","bloomt","reverse","firecamo","gun_recovery")
    else:
        secondary=("traverse","guntraverse","bloomm","bloomh","bloomt","reverse","speed","still","moving","view","track_repair","track_strength","reliability","survival","firecamo","gun_recovery")
    priorities=tuple(dict.fromkeys(keys+secondary+("accuracy","aim","dpm","hp","power","view","still","moving","speed","terrain")))
    for step in plan.get("steps",[]):
        if step.get("type")!="pair_modification" or step.get("choice") or len(step.get("choices",[]))!=2:continue
        choices=step["choices"]
        def signs(c,k):
            return {sign for e in c["effects"] for attrs,sign in [direction(e)] if k in attrs and sign}
        for k in priorities:
            a,b=(signs(c,k) for c in choices)
            if a=={1} and b=={-1}:choice=choices[0]
            elif b=={1} and a=={-1}:choice=choices[1]
            else:continue
            apply_choice(plan,step,choice,"Official-role characteristics")
            break

def apply_choice(plan,step,choice,source):
    step["choice"]=choice;step["effects"]=choice["effects"];step["recommendation_source"]=source
    if plan["credits"] is not None:plan["credits"]+=choice["cost"].get("credits",0)
    if plan["xp"] is not None:plan["xp"]+=choice["cost"].get("xp",0)
    plan["effects"].append({"effects":choice["effects"],"source":"field","vehicle_class":plan.get("vehicle_class")})

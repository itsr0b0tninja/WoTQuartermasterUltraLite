"""Versioned static projections of actual QMPACK evidence.

The pack remains authoritative. This is not another game-catalogue project,
a scorer, nor a claim that historical stock observations prove upgraded fits.
"""
from collections import defaultdict
import json
from .database import encode, decode
from .qmpack import PackError

CACHE_VERSION = 2
NATIONS = ("USSR","Germany","USA","China","France","UK","Japan","Czechoslovakia","Sweden","Poland","Italy")
CLASSES = {"lighttank","mediumtank","heavytank","at-spg","spg"}
NATIVE_CATEGORIES = {"vehicles","vehicle_context","chassis","turrets","guns","engines","radios",
                     "fuelTanks","fuel_tanks","ammunition","equipment","consumables","crew_perks","crew_books"}


def records(pack, section):
    """Stream the existing verified Lite reader's blocks, once per selected section."""
    s = pack.sections["data", section]
    for block in pack._blocks(s):
        for row in pack._decode(s, block):
            yield dict(zip(s.columns, row))


def observed(x):
    return x.get("value") if isinstance(x, dict) and x.get("status") in ("observed","file_reconciled") else None


def positive(x):
    return type(x) is int and x > 0


def compact_id(x):
    if positive(x):
        return x
    if isinstance(x, str) and x.isascii() and x.isdecimal() and 0 < int(x) <= 0xffffffff:
        return int(x)
    return None


def eligible(vehicle, vehicle_targets):
    """Full suitability's ordinary vehicle filter plus explicit tech-tree evidence."""
    if not (type(vehicle["tier"]) is int and 1 <= vehicle["tier"] <= 11 and
            str(vehicle["class"]).lower() in CLASSES and
            all(vehicle[k] is False for k in ("premium","secret","collectible"))):
        return False
    price = vehicle["base_buy"]
    if not (isinstance(price, dict) and type(price.get("credits")) is int and price["credits"] >= 0 and
            all(value in (None, 0) for key, value in price.items() if key != "credits")):
        return False
    # Tier I is the root of each national tree; others require an observed
    # incoming research link from a vehicle (not just a module identity).
    return vehicle["tier"] == 1 or vehicle["id"] in vehicle_targets


def projection(pack):
    """Return compact rows; no live-account data, no guessed compatibility."""
    headers = {}
    identities = defaultdict(list)
    for row in records(pack, "native_row_headers"):
        if row["category"] in NATIVE_CATEGORIES and row["has_document"]:
            headers[row["id"]] = row
            identities[(row["category"], row["identity"])].append(row["id"])
    selected = {rid: ("identity","base_buy") if r["category"] == "vehicles" else ("stock_modules","slots")
                for rid, r in headers.items() if r["category"] in ("vehicles","vehicle_context")}
    parts = defaultdict(dict)
    fallbacks = {}
    needed = set()
    for row in records(pack, "native_document_parts"):
        rid = row["row_id"]
        if rid in selected:
            key = json.loads(row["key_json"])
            if key in selected[rid]:
                parts[rid][key] = row["value_id"]
                needed.add(row["value_id"])
    for row in records(pack, "native_document_fallback"):
        if row["row_id"] in selected and row["row_id"] not in parts:
            fallbacks[row["row_id"]] = row["value_id"]
            needed.add(row["value_id"])

    by_vehicle = {}
    def entry(vid):
        return by_vehicle.setdefault(vid, {"modules":[],"configurations":[],"research_edges":[],
                    "crew_evidence":[],"stock_context":None,"fit_profile":None,"automatic_defaults":None,
                    "field_tree_candidates":[]})

    configs, edges, defaults = [], [], []
    for row in records(pack, "module_links"):
        if positive(row["vehicle_id"]) and positive(row["module_id"]):
            entry(row["vehicle_id"])["modules"].append({k:row[k] for k in ("category","module_id","context","native_row")})
    for row in records(pack, "data_config_records"):
        if positive(row["vehicle_id"]):
            configs.append(row)
            needed.update(row[k] for k in ("modules_json","weight_json","load_limit_json") if type(row[k]) is int)
    for row in records(pack, "data_research_edges"):
        if row["status"] == "observed_tuple" and positive(row["vehicle_id"]) and positive(row["target"]):
            edges.append(row)
            if type(row["prerequisites_json"]) is int:
                needed.add(row["prerequisites_json"])
    for row in records(pack, "data_automatic_defaults"):
        if row["status"] == "stock_default_rule_applied_extra_fake_turrets_not_observed":
            defaults.append(row)
            needed.update(row[k] for k in ("ids_json","stock_json") if type(row[k]) is int)
    fits = defaultdict(list)
    for row in records(pack, "fit_profile_entries"):
        if positive(row["profile_id"]) and positive(row["item_id"]) and row["allowed"] in (0,1):
            fits[row["profile_id"]].append({k: row[k] for k in ("item_id","category","slot","allowed","reason")})
    for row in records(pack, "fit_vehicle_profiles"):
        if positive(row["vehicle_id"]) and row["profile_id"] in fits:
            entry(row["vehicle_id"])["fit_profile"] = row["profile_id"]

    # Crew evidence is tied to vehicle-native -> file-record links, not guessed from class.
    crew_files = defaultdict(set)
    for row in records(pack, "identity_links"):
        rid = row["native_row"]
        if rid in headers and headers[rid]["category"] == "vehicles":
            vid = compact_id(headers[rid]["identity"])
            if vid:
                crew_files[row["file_record"]].add(vid)
    crew_fields = []
    tag_fields = []
    for row in records(pack, "data_file_fields"):
        if row["record_id"] in crew_files and row["field"] in ("crew","tags") and row["status"] == "file_value":
            (crew_fields if row["field"]=="crew" else tag_fields).append(row)
            if type(row["value_json"]) is int:
                needed.add(row["value_json"])

    definitions = []
    for row in records(pack, "data_definitions"):
        if (row["area"] in ("crew_perks","equipment","consumables","directives") or
                row["area"] == "field_modifications" and "/post_progression/" in row["member"]):
            definitions.append(row)
            if type(row["definition_json"]) is int:
                needed.add(row["definition_json"])

    # Read value IDs in a single batch; only requested keys are retained.
    values = {}
    for row in records(pack, "value_pool"):
        if row["id"] in needed:
            raw = row["value"] if row["value"] != "" else pack.value(row["id"])
            values[row["id"]] = json.loads(raw) if raw else None
    # Missing or undecodable source is not fabricated.
    def val(v):
        return values.get(v) if type(v) is int else json.loads(v) if isinstance(v,str) else None

    vehicle_ids = {compact_id(r["identity"]) for r in headers.values() if r["category"] == "vehicles"}
    targets = set()
    for row in edges:
        prereq = val(row["prerequisites_json"])
        if isinstance(prereq, list) and all(positive(n) for n in prereq) and type(row["xp"]) is int and row["xp"] >= 0:
            edge = {"target":row["target"],"xp":row["xp"],"requires":prereq,"status":row["status"],
                    "native_row":row["native_row"],"ordinal":row["ordinal"]}
            entry(row["vehicle_id"])["research_edges"].append(edge)
            if row["target"] in vehicle_ids and row["vehicle_id"] in vehicle_ids and row["target"] != row["vehicle_id"]:
                targets.add(row["target"])
    for row in configs:
        entry(row["vehicle_id"])["configurations"].append({
            "modules":val(row["modules_json"]),"native_row":row["native_row"],"legality":row["legality"],
            "weight":val(row["weight_json"]),"load_limit":val(row["load_limit_json"]),"weight_status":row["weight_status"]})
    for row in defaults:
        entry(row["vehicle_id"])["automatic_defaults"] = {
            "ids":val(row["ids_json"]),"stock":val(row["stock_json"]),"status":row["status"]}
    for row in crew_fields:
        for vid in crew_files[row["record_id"]]:
            entry(vid)["crew_evidence"].append({"file_record":row["record_id"],"path":row["path"],
                                                "definition":val(row["value_json"]),"status":row["status"]})

    # Exact vehicle-file tags and actual tree member paths, never the advisor sub-role.
    game_tags=defaultdict(set)
    for row in tag_fields:
        tags=val(row["value_json"])
        if isinstance(tags,str):
            for vid in crew_files[row["record_id"]]:game_tags[vid].update(tags.split())
    tree_candidates = defaultdict(list)
    for row in definitions:
        if "/veh_skill_configs/" in row["member"] and row["member"].endswith("_tree.xml"):
            tree_candidates[row["member"].rsplit("/",1)[-1].removesuffix("_tree.xml")].append(row["id"])
        elif row["member"].endswith("/post_progression/trees.xml") and row["name"].startswith("role_"):
            tree_candidates[row["name"]].append(row["id"])
        yield "definition", str(row["id"]), {k:row[k] for k in ("id","area","name","local_id","member","path","sha256")} | {
            "definition":val(row["definition_json"])}
    for (category, key), ids in identities.items():
        yield "native:"+category, key, ids
    for rid, row in headers.items():
        category = row["category"]
        vid = compact_id(row["identity"])
        if not vid or category not in ("vehicles","vehicle_context"):
            continue
        # Ambiguous duplicate native rows are not silently selected.
        if len(identities[(category,row["identity"])]) != 1:
            continue
        doc = val(fallbacks[rid]) if rid in fallbacks else {k:val(v) for k,v in parts.get(rid,{}).items()}
        if not isinstance(doc, dict):
            continue
        if category == "vehicle_context":
            entry(vid)["stock_context"] = {k:doc.get(k) for k in ("stock_modules","slots")}
            continue
        ident = doc.get("identity")
        if not isinstance(ident, dict) or observed(ident.get("intCD")) != vid:
            continue
        internal = observed(ident.get("name"))
        name = observed(ident.get("userName")) or internal or str(vid)
        nation = observed(ident.get("nationID"))
        vehicle = dict(id=vid,name=name,internal=internal,
                       nation=NATIONS[nation] if type(nation) is int and 0 <= nation < len(NATIONS) else None,
                       tier=observed(ident.get("level")), **{"class":observed(ident.get("type"))},
                       premium=observed(ident.get("isPremium")), secret=observed(ident.get("isSecret")),
                       collectible=observed(ident.get("isCollectible")), base_buy=doc.get("base_buy"),
                       native_row=rid, quality="published_reference")
        vehicle["researchable"] = eligible(vehicle, targets)
        tags=sorted(game_tags[vid]);vehicle["game_tags"]=tags
        roles=[t for t in tags if t.startswith("role_")]
        tree_key=internal.split(":")[-1] if isinstance(internal,str) and vehicle["tier"]==11 else roles[0] if vehicle["tier"] in (6,7,8,9,10) and len(roles)==1 else None
        if tree_key:entry(vid)["field_tree_candidates"] = tree_candidates.get(tree_key, [])
        yield "vehicle", str(vid), vehicle
    for vid, data in by_vehicle.items():
        yield "compatibility", str(vid), data
    for pid, rows in fits.items():
        yield "fit_profile", str(pid), {"quality":"historical_stock_observation","entries":rows}


class CompatibilityCache:
    def __init__(self, db, reference):
        self.db, self.reference = db, reference

    def identity(self):
        m = self.reference.active
        if not m or self.reference.active_stamp != self.reference.stamp(m):
            raise ValueError("No verified reference generation")
        return encode([m["game_version"],m["revision"],m["sha256"],CACHE_VERSION])

    def ensure(self):
        identity = self.identity()
        with self.db.transaction(write=False) as conn:
            meta = conn.execute("SELECT identity,row_count FROM reference_generation WHERE singleton=1").fetchone()
            if meta and meta["identity"] == identity and meta["row_count"] > 0 and meta["row_count"] == conn.execute("SELECT COUNT(*) FROM reference_cache").fetchone()[0]:
                return False
        # Build outside the SQLite writer transaction so preference/account
        # writes stay available during the expensive decompression pass. The
        # compact encoded projections are held only until the atomic swap.
        with self.reference.read() as pack:
            staged = [(kind,key,encode(value)) for kind,key,value in projection(pack)]
        if not staged:
            raise PackError("No compatibility records")
        if self.identity() != identity:
            raise ValueError("Reference generation changed during extraction")
        with self.db.transaction() as conn:
            if self.identity() != identity:
                raise ValueError("Reference generation changed before cache swap")
            conn.execute("DELETE FROM reference_cache")
            conn.executemany("INSERT INTO reference_cache VALUES (?,?,?)", staged)
            if self.identity() != identity:
                raise ValueError("Reference generation changed during cache swap")
            conn.execute("INSERT OR REPLACE INTO reference_generation VALUES (1,?,?)", (identity,len(staged)))
        return True

    def _check(self, conn):
        identity = self.identity()
        row = conn.execute("SELECT identity FROM reference_generation WHERE singleton=1").fetchone()
        if not row or row["identity"] != identity:
            raise ValueError("Compatibility cache not available for this reference generation")
        return identity

    def get(self, kind, key):
        with self.db.transaction(write=False) as conn:
            self._check(conn)
            row = conn.execute("SELECT payload FROM reference_cache WHERE kind=? AND item_key=?", (kind,str(key))).fetchone()
            return decode(row["payload"]) if row else None

    def list(self, kind):
        with self.db.transaction(write=False) as conn:
            self._check(conn)
            return [decode(row["payload"]) for row in conn.execute("SELECT payload FROM reference_cache WHERE kind=? ORDER BY item_key",(kind,))]

    def vehicles(self, *, researchable=False, nation=None, tiers=None):
        values = [v for v in self.list("vehicle") if (not researchable or v["researchable"]) and
                  (nation is None or v["nation"] == nation) and (tiers is None or v["tier"] in tiers)]
        return sorted(values,key=lambda v:(str(v["name"]).casefold(),v["id"]))

    def native(self, category, identity):
        """Detailed definitions/context stay in the authoritative read-only pack."""
        with self.reference.read() as p:
            return [json.loads(row[5]) for row in p.native_records(category,str(identity)) if row[5]]

    def store_derived(self,kind,key,payload,generation):
        """Atomically store a static projection under the current generation."""
        with self.db.transaction() as conn:
            if self._check(conn)!=generation:raise ValueError("Reference generation changed")
            inserted=conn.execute("INSERT OR IGNORE INTO reference_cache VALUES (?,?,?)",
                                  (kind,str(key),encode(payload))).rowcount
            if inserted:conn.execute("UPDATE reference_generation SET row_count=row_count+1 WHERE singleton=1")
        return payload

    def shell_contexts(self, tank):
        """Lazy generation-scoped exact turret/gun ammunition observations.

        Cache a normalized projection only, avoiding inflation of all vehicle
        contexts at startup. Separate turret groups and secondary guns are kept.
        """
        with self.db.transaction(write=False) as conn:
            generation = self._check(conn)
            saved = conn.execute("SELECT payload FROM reference_cache WHERE kind='shell_contexts' AND item_key=?", (str(tank),)).fetchone()
            if saved:
                return decode(saved["payload"])
        native = self.native("vehicle_context",tank)
        contexts = []
        if len(native) == 1 and native[0].get("vehicle_id") == tank:
            for gi, group in enumerate(native[0].get("turret_groups") or []):
                if not isinstance(group,list):
                    continue
                for ti, item in enumerate(group):
                    if not isinstance(item,dict):
                        continue
                    turret = observed((item.get("turret") or {}).get("compactDescr"))
                    if not positive(turret):
                        continue
                    for slot in ("guns","secondary_guns"):
                        for gun in item.get(slot) or []:
                            if not isinstance(gun,dict):
                                continue
                            gid = observed(gun.get("compactDescr"))
                            shots = gun.get("shots")
                            if positive(gid) and isinstance(shots,list):
                                contexts.append({"group":gi,"turret_index":ti,"turret":turret,"gun":gid,
                                    "slot":slot,"shell_ids":[s["shell_id"] for s in shots if isinstance(s,dict) and positive(s.get("shell_id"))]})
        result = {"quality":"published_context_observation" if contexts else "unavailable","contexts":contexts}
        with self.db.transaction() as conn:
            if self._check(conn) != generation:
                raise ValueError("Reference generation changed during shell extraction")
            inserted = conn.execute("INSERT OR IGNORE INTO reference_cache VALUES (?,?,?)",
                                    ("shell_contexts",str(tank),encode(result))).rowcount
            if inserted:
                conn.execute("UPDATE reference_generation SET row_count=row_count+1 WHERE singleton=1")
        return result

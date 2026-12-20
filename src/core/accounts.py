"""Isolated SQLite account profiles using Lite's region + hashed identifier contract.

apply_report is the boundary for *already validated* connector reports; live
transport and complete game-field validation belong to Section 04.
"""
from __future__ import annotations
import math
import re
from .database import encode, decode

KEY = re.compile(r"(eu|na|asia)-[a-f0-9]{24}\Z")
RESOURCE_FIELDS = ("credits", "gold", "bonds", "free_xp", "premium", "premium_expiry")
# Names of internal persistence domains, not proposed connector wire fields.
DOMAINS = frozenset(("garage", "research", "combat_xp", "crew", "barracks", "depot",
                     "configuration", "prices", "discounts", "other_resources", "ownership",
                     "priority_configuration", "priority_crew", "priority_prices", "sync_quality"))
MAX_PROFILES = 128
MAX_PAYLOAD = 16 * 1024 * 1024


def require(condition, message):
    if not condition:
        raise ValueError(message)


def valid_timestamp(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 253402300799


def account_key(region, hashed_id):
    require(isinstance(region, str) and isinstance(hashed_id, str), "Invalid account identity")
    key = region + "-" + hashed_id
    require(KEY.fullmatch(key), "Invalid region or hashed account identifier")
    return key


def validate_resources(data):
    """Retain Lite's exact resource envelope and nullable fields."""
    require(isinstance(data, dict) and set(data) == set(RESOURCE_FIELDS), "Invalid resource envelope")
    for field, value in data.items():
        limit = 253402300799 if field == "premium_expiry" else 9007199254740991
        require(value is None or (type(value) is bool if field == "premium" else
                                  type(value) is int and 0 <= value <= limit), "Invalid resource value")
    require(data["premium"] is True or data["premium_expiry"] is None, "Unexpected premium expiry")


def bounded_json(value):
    raw = encode(value)
    require(len(raw.encode("utf-8")) <= MAX_PAYLOAD, "Account state payload exceeds storage limit")
    return raw


def active_key(conn):
    row = conn.execute("SELECT active_account FROM app_state WHERE singleton=1").fetchone()
    return row["active_account"]


def section_rows(conn, key):
    return {row["section"]: {"data": decode(row["payload"]), "synced_at": row["synced_at"]}
            for row in conn.execute("SELECT * FROM account_sections WHERE account_key=?", (key,))}


def write_section(conn, key, name, payload, stamp):
    conn.execute("""INSERT INTO account_sections VALUES (?, ?, ?, ?)
                    ON CONFLICT(account_key,section) DO UPDATE SET
                    payload=excluded.payload,synced_at=excluded.synced_at""",
                 (key, name, bounded_json(payload), stamp))


class Accounts:
    def __init__(self, database, logger):
        self.db = database
        self.log = logger
        # Cached data is never declared live merely because it persisted across restart.
        self.live = False
        self.connected = False
        self.fresh = set()
        self.fresh_resources = set()
        self.last_heartbeat = None
        self.last_key = None

    def summaries(self):
        with self.db.transaction(write=False) as conn:
            return [dict(row) for row in conn.execute(
                "SELECT account_key,region,username,last_sync FROM accounts ORDER BY region,username,account_key")]

    def view(self):
        """One consistent account-specific snapshot; no shared mutable references."""
        with self.db.transaction(write=False) as conn:
            key = active_key(conn)
            if key is None:
                return None
            row = conn.execute("SELECT * FROM accounts WHERE account_key=?", (key,)).fetchone()
            state = dict(row)
            sections = section_rows(conn, key)
            progress = conn.execute("SELECT target,route,recommendations FROM progression WHERE account_key=?", (key,)).fetchone()
            state.update(sections=sections, progression={k: decode(progress[k]) for k in progress.keys()} if progress else None,
                         live=bool(self.live and key == self.last_key),
                         fresh=sorted(self.fresh) if self.live and key == self.last_key else [],
                         fresh_resources=sorted(self.fresh_resources) if self.live and key == self.last_key else [])
            return state

    def disconnect(self, *, connected=False):
        """A non-garage or failed transport state must not expose data as fresh."""
        self.connected = connected
        self.live = False
        self.fresh.clear()
        self.fresh_resources.clear()

    def select(self, key):
        require(not self.connected and not self.live, "Saved accounts may be selected only while disconnected")
        require(isinstance(key, str) and KEY.fullmatch(key), "Invalid account identity")
        with self.db.transaction() as conn:
            require(conn.execute("SELECT 1 FROM accounts WHERE account_key=?", (key,)).fetchone(), "Unknown account")
            conn.execute("UPDATE app_state SET active_account=? WHERE singleton=1", (key,))
        self.log.info("ACCOUNT_OFFLINE_SELECTED")

    def apply_report(self, report, *, sections=None, section_times=None, resource_at=None):
        """Adopt validated Lite-style identity/resources and normalized domain snapshots.

        `sections` is an internal adapter argument (domain -> complete payload).
        An omitted domain is not refreshed. None means unavailable, not an empty
        inventory. The future connector must validate its actual field contracts.
        Malformed or stale reports cannot switch accounts or overwrite saved state.
        """
        require(isinstance(report, dict), "Invalid connector report")
        if report.get("state") != "Connected":
            self.disconnect()
            return False
        try:
            key = account_key(report.get("region"), report.get("account"))
            hb = report.get("heartbeat")
            require(valid_timestamp(hb), "Invalid heartbeat")
            name = report.get("username")
            require(name is None or isinstance(name, str) and 0 < len(name) <= 64 and name.isprintable() and bool(name.strip()),
                    "Invalid account username")
            resource_values = report.get("resources")
            if resource_values is not None:
                validate_resources(resource_values)
            require(sections is None or isinstance(sections, dict) and set(sections) <= DOMAINS,
                    "Unknown account storage domain")
            require(section_times is None or isinstance(section_times,dict) and set(section_times) <= set(sections or {}), "Invalid domain timestamps")
            for stamp in (section_times or {}).values():
                require(valid_timestamp(stamp) and stamp <= hb+5, "Invalid domain timestamp")
            if resource_at is not None:
                require(valid_timestamp(resource_at) and resource_at <= hb+5,"Invalid resource timestamp")
            if sections is not None:
                for payload in sections.values():
                    require(payload is None or isinstance(payload, (dict, list)), "Invalid domain payload")
            if self.last_heartbeat is not None and (hb < self.last_heartbeat or
                    (hb == self.last_heartbeat and key != self.last_key)):
                return False
            fresh, fresh_fields = set(), set()
            with self.db.transaction() as conn:
                old = conn.execute("SELECT * FROM accounts WHERE account_key=?", (key,)).fetchone()
                if old and hb < old["last_sync"]:
                    return False
                previous = active_key(conn)
                if old is None:
                    require(conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] < MAX_PROFILES,
                            "Account profile limit reached")
                    conn.execute("INSERT INTO accounts VALUES (?, ?, ?, ?, ?)", (key, report["region"], name, hb, hb))
                else:
                    conn.execute("UPDATE accounts SET username=COALESCE(?,username),last_sync=? WHERE account_key=?",
                                 (name, hb, key))
                if resource_values is not None:
                    # Unknown fields retain previous cached values but are not marked fresh.
                    existing = conn.execute("SELECT payload FROM account_sections WHERE account_key=? AND section='resources'", (key,)).fetchone()
                    resources = decode(existing["payload"]) if existing else dict.fromkeys(RESOURCE_FIELDS)
                    for field, value in resource_values.items():
                        if value is not None or field == "premium_expiry" and resource_values["premium"] is False:
                            resources[field] = value
                            fresh_fields.add(field)
                    if resources["premium"] is not True:
                        resources["premium_expiry"] = None
                    if fresh_fields:
                        write_section(conn, key, "resources", resources, resource_at if resource_at is not None else hb)
                        if len(fresh_fields) == len(RESOURCE_FIELDS):
                            fresh.add("resources")
                for name_, payload in (sections or {}).items():
                    if payload is not None:
                        prior = conn.execute("SELECT synced_at FROM account_sections WHERE account_key=? AND section=?", (key,name_)).fetchone()
                        if section_times is not None and prior and (section_times or {}).get(name_,hb) < prior["synced_at"]:
                            continue
                        write_section(conn, key, name_, payload, (section_times or {}).get(name_,hb))
                        fresh.add(name_)
                conn.execute("UPDATE app_state SET active_account=? WHERE singleton=1", (key,))
            self.connected = self.live = True
            self.last_key, self.last_heartbeat = key, hb
            self.fresh, self.fresh_resources = fresh, fresh_fields
            if old is None:
                self.log.info("ACCOUNT_PROFILE_CREATED")
            elif previous != key:
                self.log.info("ACCOUNT_PROFILE_LOADED")
            return True
        except (ValueError, TypeError, OverflowError):
            self.disconnect(connected=True)
            self.log.warning("ACCOUNT_REPORT_REJECTED")
            raise
        except Exception:
            self.disconnect(connected=True)
            self.log.warning("ACCOUNT_STORAGE_FAILED")
            raise

    def save_progression(self, expected_key, target, route, recommendations):
        """Atomically persist one active route, requiring the caller's account identity.

        Target is a normalized object produced after confirmation (later sections).
        This storage method is not a target-selection or recommendation engine.
        """
        require(isinstance(expected_key, str) and KEY.fullmatch(expected_key), "Invalid account identity")
        require(isinstance(target, dict) and bool(target), "Missing active target")
        require(isinstance(route, list) and isinstance(recommendations, list), "Invalid route or advice")
        with self.db.transaction() as conn:
            require(active_key(conn) == expected_key, "Active account changed")
            conn.execute("""INSERT INTO progression VALUES (?, ?, ?, ?)
                            ON CONFLICT(account_key) DO UPDATE SET target=excluded.target,
                            route=excluded.route,recommendations=excluded.recommendations""",
                         (expected_key, bounded_json(target), bounded_json(route), bounded_json(recommendations)))
        self.log.info("PROGRESSION_SAVED")

    def save_route(self, expected_key, expected_target, expected_route, result):
        """Fence asynchronous planning against account, target and prior route."""
        with self.db.transaction() as conn:
            require(active_key(conn)==expected_key,"Active account changed")
            row=conn.execute("SELECT target,route FROM progression WHERE account_key=?",(expected_key,)).fetchone()
            require(row is not None and decode(row[0])==expected_target and decode(row[1])==expected_route,"Active progression changed")
            target=dict(expected_target)
            target["status"]=result["status"]
            if type(result.get("current_tank_id")) is int:target["current_tank_id"]=result["current_tank_id"]
            target["route_meta"]={k:v for k,v in result.items() if k!="steps"}
            source=next((r["crew_source_tank_id"] for r in result["steps"] if type(r.get("crew_source_tank_id")) is int and r["crew_source_tank_id"]!=target["tank_id"]),None)
            if source:target["crew_source"]=source
            elif not target.get("crew_source"):
                source=next((r["crew_source_tank_id"] for r in reversed(expected_route) if type(r.get("crew_source_tank_id")) is int and r["crew_source_tank_id"]!=target["tank_id"]),None)
                if source:target["crew_source"]=source
            conn.execute("UPDATE progression SET target=?,route=? WHERE account_key=?",(bounded_json(target),bounded_json(result["steps"]),expected_key))
        return target

    def save_recommendations(self, expected_key, expected_target, expected_route, recommendations):
        """Persist current advice only, never a historical event list."""
        require(isinstance(recommendations,list),"Invalid recommendations")
        with self.db.transaction() as conn:
            require(active_key(conn)==expected_key,"Active account changed")
            row=conn.execute("SELECT target,route,recommendations FROM progression WHERE account_key=?",(expected_key,)).fetchone()
            require(row is not None and decode(row[0])==expected_target and decode(row[1])==expected_route,"Active progression changed")
            if decode(row[2])==recommendations:return False
            conn.execute("UPDATE progression SET recommendations=? WHERE account_key=?",(bounded_json(recommendations),expected_key))
        self.log.info("PROGRESS_RECOMMENDATIONS_CHANGED count=%s",len(recommendations))
        return True

    def save_crew_binding(self, expected_key, expected_target, binding):
        """Identity/target fenced update; preserve route and recommendations."""
        require(isinstance(expected_key,str) and KEY.fullmatch(expected_key),"Invalid account identity")
        require(isinstance(binding,dict) and all(isinstance(k,str) and k.isdigit() and type(v) is int and v>0 for k,v in binding.items()),"Invalid crew binding")
        with self.db.transaction() as conn:
            require(active_key(conn)==expected_key,"Active account changed")
            row=conn.execute("SELECT target FROM progression WHERE account_key=?",(expected_key,)).fetchone()
            require(row is not None and decode(row[0])==expected_target,"Active target changed")
            target=dict(expected_target);target["crew_binding"]=binding
            conn.execute("UPDATE progression SET target=? WHERE account_key=?",(bounded_json(target),expected_key))
        return target

    def clear_progression(self, expected_key):
        require(isinstance(expected_key, str) and KEY.fullmatch(expected_key), "Invalid account identity")
        with self.db.transaction() as conn:
            require(active_key(conn) == expected_key, "Active account changed")
            conn.execute("DELETE FROM progression WHERE account_key=?", (expected_key,))
        self.log.info("PROGRESSION_CLEARED")

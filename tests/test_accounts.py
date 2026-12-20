from contextlib import closing
import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path

from src.core.accounts import Accounts, account_key, RESOURCE_FIELDS
from src.core.database import Database
from src.core.foundation import Settings, DEFAULTS

A = "eu-" + "a" * 24
B = "na-" + "a" * 24  # same hash, distinct regions must never collide
C = "eu-" + "b" * 24


def report(key=A, stamp=100, username="Pilot", credits=1000, **changes):
    region, hashed = key.split("-")
    value = {"state": "Connected", "region": region, "account": hashed,
             "heartbeat": stamp, "username": username,
             "resources": dict.fromkeys(RESOURCE_FIELDS) | {"credits": credits}}
    return value | changes


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Database(self.temp.name)
        self.log = logging.getLogger("account-tests")
        self.accounts = Accounts(self.db, self.log)

    def tearDown(self):
        self.temp.cleanup()

    def test_identity_format(self):
        self.assertEqual(account_key("eu", "a" * 24), A)
        for region, hashed in (("other", "a" * 24), ("eu", "12345"), ("eu", "A" * 24), ("eu", 123)):
            with self.assertRaises(ValueError):
                account_key(region, hashed)

    def test_empty_database_and_foreign_keys(self):
        self.assertIsNone(self.accounts.view())
        self.assertEqual(self.accounts.summaries(), [])
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db.transaction() as conn:
                conn.execute("INSERT INTO progression VALUES (?,?,?,?)", (A, "{}", "[]", "[]"))

    def test_switch_and_restart_isolation(self):
        domains = ("garage", "research", "combat_xp", "crew", "barracks", "depot",
                   "configuration", "prices", "discounts", "other_resources")
        a_sections = {name: {"owner": "a", "domain": name} for name in domains}
        b_sections = {name: {"owner": "b", "domain": name} for name in domains}
        self.assertTrue(self.accounts.apply_report(report(), sections=a_sections))
        self.accounts.save_progression(A, {"name": "Tank A"}, [{"action": "research"}], [{"advice": "A"}])
        self.accounts.apply_report(report(B, 101, "Pilot", 2000), sections=b_sections)
        self.assertIsNone(self.accounts.view()["progression"])
        self.assertEqual(self.accounts.view()["sections"]["resources"]["data"]["credits"], 2000)
        self.accounts.save_progression(B, {"name": "Tank B"}, [{"action": "buy"}], [{"advice": "B"}])
        self.accounts.apply_report(report(A, 102, "Pilot renamed", 1500))
        state = self.accounts.view()
        self.assertEqual(state["username"], "Pilot renamed")
        self.assertEqual(state["progression"]["target"]["name"], "Tank A")
        self.assertEqual(state["progression"]["recommendations"], [{"advice": "A"}])
        for name in domains:
            self.assertEqual(state["sections"][name]["data"], a_sections[name])
        self.assertEqual(state["sections"]["resources"]["data"]["credits"], 1500)
        with self.assertRaises(ValueError):
            self.accounts.save_progression(B, {"name": "Wrong"}, [], [])
        # Reopening starts offline even if the previously saved report was connected.
        reopened = Accounts(Database(self.temp.name), self.log)
        self.assertFalse(reopened.view()["live"])
        self.assertEqual(reopened.view()["fresh"], [])
        self.assertEqual(reopened.view()["account_key"], A)
        reopened.select(B)
        state = reopened.view()
        self.assertEqual(state["progression"]["target"]["name"], "Tank B")
        self.assertEqual(state["progression"]["recommendations"], [{"advice": "B"}])
        for name in domains:
            self.assertEqual(state["sections"][name]["data"], b_sections[name])
        self.assertEqual(state["sections"]["resources"]["data"]["credits"], 2000)
        reopened.clear_progression(B)
        reopened.select(A)
        self.assertEqual(reopened.view()["progression"]["target"]["name"], "Tank A")

    def test_crew_binding_fenced_and_preserves_route(self):
        self.accounts.apply_report(report(A))
        t={"tank_id":58961,"subrole":"Passive Scout"}
        self.accounts.save_progression(A,t,[{"tank_id":1}],[{"advice":"keep"}])
        updated=self.accounts.save_crew_binding(A,t,{"0":123})
        self.assertEqual(updated["crew_binding"],{"0":123})
        self.assertEqual(self.accounts.view()["progression"]["route"],[{"tank_id":1}])
        with self.assertRaises(ValueError):self.accounts.save_crew_binding(A,t,{"0":456})
        self.accounts.apply_report(report(B,101))
        with self.assertRaises(ValueError):self.accounts.save_crew_binding(A,updated,{"0":456})
        self.assertIsNone(self.accounts.view()["progression"])

    def test_route_fenced_and_preserves_advice(self):
        self.accounts.apply_report(report(A))
        t={"tank_id":2,"subrole":"Active Scout","crew_binding":{"0":7}}
        self.accounts.save_progression(A,t,[],[{"advice":"keep"}])
        result={"status":"active","steps":[{"tank_id":1,"crew_source_tank_id":1}],"remaining_xp":100}
        updated=self.accounts.save_route(A,t,[],result)
        self.assertEqual(updated["crew_source"],1)
        self.assertEqual(updated["crew_binding"],{"0":7})
        self.assertEqual(self.accounts.view()["progression"]["recommendations"],[{"advice":"keep"}])
        with self.assertRaises(ValueError):self.accounts.save_route(A,t,[],result)
        self.accounts.apply_report(report(B,101))
        with self.assertRaises(ValueError):self.accounts.save_route(A,updated,result["steps"],result)
        self.assertIsNone(self.accounts.view()["progression"])

    def test_offline_switch_restriction_and_stale_report(self):
        self.accounts.apply_report(report())
        self.accounts.apply_report(report(B, 101))
        with self.assertRaises(ValueError):
            self.accounts.select(A)
        self.assertFalse(self.accounts.apply_report(report(A, 99)))
        self.assertEqual(self.accounts.view()["account_key"], B)
        self.assertFalse(self.accounts.apply_report(report(A, 101)))
        self.accounts.apply_report({"state": "Disconnected"})
        self.assertFalse(self.accounts.view()["live"])
        self.accounts.select(A)
        with self.assertRaises(ValueError):
            self.accounts.select(C)
        new = Accounts(Database(self.temp.name), self.log)
        self.assertFalse(new.apply_report(report(A, 90, credits=99)))
        self.assertEqual(new.view()["sections"]["resources"]["data"]["credits"], 1000)

    def test_partial_unavailable_resources_and_domains(self):
        first = dict.fromkeys(RESOURCE_FIELDS) | {"credits": 100, "gold": 4, "premium": True, "premium_expiry": 300}
        self.accounts.apply_report(report(resources=first), sections={"garage": [1, 2]})
        self.assertIn("garage", self.accounts.view()["fresh"])
        second = dict.fromkeys(RESOURCE_FIELDS) | {"credits": 0, "premium": False}
        self.accounts.apply_report(report(stamp=101, resources=second), sections={"garage": None})
        state = self.accounts.view()
        self.assertEqual(state["sections"]["resources"]["data"]["credits"], 0)
        self.assertEqual(state["sections"]["resources"]["data"]["gold"], 4)
        self.assertIsNone(state["sections"]["resources"]["data"]["premium_expiry"])
        self.assertNotIn("gold", state["fresh_resources"])
        self.assertNotIn("garage", state["fresh"])
        self.assertEqual(state["sections"]["garage"]["data"], [1, 2])
        self.accounts.apply_report(report(stamp=102, resources=None), sections={"garage": []})
        self.assertIn("garage", self.accounts.view()["fresh"])
        self.assertEqual(self.accounts.view()["sections"]["garage"]["data"], [])

    def test_invalid_payload_and_transaction_rollback(self):
        self.accounts.apply_report(report())
        self.accounts.save_progression(A, {"name": "A"}, [], [])
        before = self.accounts.view()
        # Error occurs after attempted account insert and resource write, both must roll back.
        with self.assertRaises(ValueError):
            self.accounts.apply_report(report(B, 101), sections={"garage": {"bad": float("nan")}})
        self.assertEqual(len(self.accounts.summaries()), 1)
        self.assertEqual(self.accounts.view()["account_key"], A)
        self.assertEqual(self.accounts.view()["sections"], before["sections"])
        self.assertFalse(self.accounts.view()["live"])
        with self.assertRaises(ValueError):
            self.accounts.apply_report(report(B, 102, credits=-1))
        self.assertEqual(len(self.accounts.summaries()), 1)
        with self.assertRaises(ValueError):
            self.accounts.save_progression(A, {"name": "Bad"}, [float("nan")], [])
        self.assertEqual(self.accounts.view()["progression"]["target"]["name"], "A")

    def test_returned_data_is_independent_and_single_route(self):
        self.accounts.apply_report(report(), sections={"garage": [1]})
        snapshot = self.accounts.view()
        snapshot["sections"]["garage"]["data"].append(2)
        self.assertEqual(self.accounts.view()["sections"]["garage"]["data"], [1])
        self.accounts.save_progression(A, {"name": "old"}, [], [])
        self.accounts.save_progression(A, {"name": "new"}, [], [])
        with self.db.transaction(write=False) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM progression").fetchone()[0], 1)
        self.assertEqual(self.accounts.view()["progression"]["target"]["name"], "new")

    def test_shared_preferences_and_migration(self):
        path = Path(self.temp.name) / "ultralite-settings.ini"
        original = "[Preferences]\nspending=Full\nwallet_base=750000\ngold_enabled=true\n[Window]\ngeometry=saved\n"
        path.write_text(original, encoding="utf-8")
        prefs = Settings(self.temp.name, self.db)
        self.assertEqual(prefs.values["spending"], "Full")
        self.assertEqual(prefs.geometry, "saved")
        self.assertTrue(prefs.values["gold_enabled"])
        self.assertEqual(path.read_text(), original)
        self.accounts.apply_report(report())
        prefs.save({"wallet_base": 123})
        self.accounts.apply_report(report(B, 101))
        loaded = Settings(self.temp.name)
        self.assertEqual(loaded.values["wallet_base"], 123)
        path.write_text("[Preferences]\nwallet_base=999", encoding="utf-8")
        self.assertEqual(Settings(self.temp.name).values["wallet_base"], 123)
        loaded.save(reset=True)
        self.assertEqual(Settings(self.temp.name).values, DEFAULTS)

    def test_unrecognised_database_retained(self):
        with self.db.transaction() as conn:
            conn.execute("PRAGMA user_version=99")
        with self.assertRaises(ValueError):
            Database(self.temp.name)
        with closing(sqlite3.connect(self.db.path)) as conn, conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 99)

    def test_invalid_legacy_recovery_preserves_original(self):
        path = Path(self.temp.name) / "ultralite-settings.ini"
        path.write_text("[bad")
        prefs = Settings(self.temp.name, self.db)
        self.assertTrue(prefs.warning)
        self.assertIsNone(self.db.preferences()[0])
        prefs.save(reset=True)
        self.assertEqual(path.read_text(), "[bad")
        self.assertEqual(self.db.preferences()[0], DEFAULTS)

    def test_invalid_database_preferences_can_reset(self):
        prefs = Settings(self.temp.name, self.db)
        with self.db.transaction() as conn:
            conn.execute("UPDATE app_state SET preferences=? WHERE singleton=1", ("invalid-json",))
        prefs = Settings(self.temp.name, self.db)
        self.assertTrue(prefs.warning)
        prefs.save(reset=True)
        self.assertEqual(Settings(self.temp.name).values, DEFAULTS)

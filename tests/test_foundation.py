import tempfile
import unittest
from pathlib import Path

from src.core.foundation import (DEFAULTS, Settings, validate, effective_policy, crew_transfer_allowed,
                                 wallet_buffer, rules, ROLES)


class FoundationTests(unittest.TestCase):
    def test_defaults_and_validation(self):
        self.assertEqual(DEFAULTS, dict(spending="Optimal", wallet_base=500000,
            wallet_multiplier=5, free_xp_enabled=False, free_xp_buffer=0,
            gold_enabled=False, gold_buffer=0, crew_movement=True))
        for key, value in (("wallet_base", -1), ("gold_buffer", True),
                           ("crew_movement", 1), ("spending", "Other"), ("unknown", 1)):
            with self.assertRaises(ValueError):
                validate(key, value)

    def test_settings_roundtrip_reset_and_invalid_write(self):
        with tempfile.TemporaryDirectory() as root:
            prefs = Settings(root)
            prefs.save({"spending": "Full", "gold_enabled": True, "wallet_base": 12}, "geometry")
            loaded = Settings(root)
            self.assertEqual(loaded.values["wallet_base"], 12)
            self.assertTrue(loaded.values["gold_enabled"])
            self.assertEqual(loaded.geometry, "geometry")
            original = loaded.path.read_bytes()
            with self.assertRaises(ValueError):
                loaded.save({"wallet_base": -10})
            self.assertEqual(loaded.path.read_bytes(), original)
            loaded.save(reset=True)
            self.assertEqual(Settings(root).values, DEFAULTS)

    def test_corrupt_settings_preserved_until_reset(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "ultralite-settings.ini"
            path.write_text("[broken", encoding="utf-8")
            prefs = Settings(root)
            self.assertTrue(prefs.warning)
            self.assertEqual(prefs.values, DEFAULTS)
            with self.assertRaises(ValueError):
                prefs.save({"spending": "Full"})
            self.assertEqual(path.read_text(), "[broken")
            prefs.save(reset=True)
            self.assertFalse(Settings(root).warning)

    def test_policy_wallet_and_rules(self):
        for policy in ("Minimal", "Optimal", "Full"):
            for tier in range(1, 12):
                self.assertEqual(effective_policy(policy, tier), "Minimal" if tier <= 5 else policy)
                self.assertEqual(effective_policy(policy, tier, target=True), "Available")
        self.assertFalse(crew_transfer_allowed(True, 5, 6))
        self.assertFalse(crew_transfer_allowed(True, 6, 5))
        self.assertFalse(crew_transfer_allowed(False, 6, 7))
        self.assertTrue(crew_transfer_allowed(True, 6, 7))
        self.assertEqual(wallet_buffer(500000, 5, 25000, 9000), 670000)
        self.assertEqual(sum(map(len, ROLES.values())), 10)
        text = str(rules(DEFAULTS | {"wallet_base": 9000, "gold_enabled": True}))
        self.assertIn("9,000", text)
        self.assertIn("Gold: On", text)
        self.assertIn("5s", text)
        self.assertIn("60s", text)

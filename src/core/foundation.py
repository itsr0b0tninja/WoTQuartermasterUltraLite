"""Portable, independent Ultra Lite foundation, adapted from Lite's INI and log patterns."""
from __future__ import annotations
import configparser
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys
from .database import Database

PRODUCT = "WoTQuartermasterUltraLite"
VERSION = "1.0.0-dev"
PRIORITY_SECONDS = 5
GENERAL_SECONDS = 60
POLICIES = ("Minimal", "Optimal", "Full")
ROLES = {
    "Scout": ("Passive Scout", "Active Scout"),
    "Mobile Fighter": ("Combat Scout", "Flanker"),
    "Fire Support": ("General Support", "Concealed Sniper"),
    "Frontline Fighter": ("Brawler", "Defensive Fighter"),
    "Artillery Support": ("Bombardment", "Suppression"),
}
DEFAULTS = {
    "spending": "Optimal",
    "wallet_base": 500_000,
    "wallet_multiplier": 5,
    "free_xp_enabled": False,
    "free_xp_buffer": 0,
    "gold_enabled": False,
    "gold_buffer": 0,
    "crew_movement": True,
}
# QSpinBox accepts signed 32-bit integers. All limits are UI/storage limits, not game rules.
MAX_NUMBER = 2_147_483_647


def default_root():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "UltraLiteData"
    return Path(__file__).resolve().parents[2] / "portable-ultralite"


def validate(key, value):
    if key not in DEFAULTS:
        raise ValueError(f"Unknown preference: {key}")
    default = DEFAULTS[key]
    if type(value) is not type(default):
        raise ValueError(f"Incorrect type for {key}")
    if key == "spending" and value not in POLICIES:
        raise ValueError("Unknown spending policy")
    if type(value) is int and not 0 <= value <= MAX_NUMBER:
        raise ValueError(f"{key} must be a non-negative whole number within range")
    return value


def effective_policy(selected, tier, target=False):
    validate("spending", selected)
    if not 1 <= tier <= 11:
        raise ValueError("Invalid tier")
    return "Available" if target else ("Minimal" if tier <= 5 else selected)


def crew_transfer_allowed(enabled, source_tier, destination_tier):
    return bool(enabled and source_tier >= 6 and destination_tier >= 6)


def wallet_buffer(base, multiplier, ammunition_cost, consumables_cost):
    # Core formula only; account-aware loadout and affordability calculations belong to Section 06.
    if any(type(n) is not int or n < 0 for n in (base, multiplier, ammunition_cost, consumables_cost)):
        raise ValueError("Wallet inputs must be non-negative whole numbers")
    return base + multiplier * (ammunition_cost + consumables_cost)


class Settings:
    """Shared SQLite preferences, with a one-time, non-destructive Section 01 INI migration."""
    def __init__(self, root, database=None):
        self.root = Path(root)
        self.db = database or Database(self.root)
        self.path = self.root / "ultralite-settings.ini"  # legacy migration input only
        self.values = DEFAULTS.copy()
        self.geometry = ""
        self.warning = ""
        try:
            saved, geometry = self.db.preferences()
        except (ValueError, TypeError):
            self.warning = "Stored preferences unreadable. Defaults in use. Restore defaults to replace."
            return
        if saved is not None:
            try:
                if not isinstance(saved, dict) or not isinstance(geometry, str):
                    raise ValueError("Invalid stored preferences")
                self.values = DEFAULTS | {key: validate(key, value) for key, value in saved.items()}
                self.geometry = geometry
            except (ValueError, TypeError):
                self.warning = "Stored preferences unreadable. Defaults in use. Restore defaults to replace."
            return
        if self.path.exists():
            try:
                parser = configparser.ConfigParser(interpolation=None)
                with self.path.open(encoding="utf-8") as file:
                    parser.read_file(file)
                section = parser["Preferences"]
                values = DEFAULTS.copy()
                for key, default in DEFAULTS.items():
                    if key not in section:
                        continue
                    raw = section.getboolean(key) if type(default) is bool else section.getint(key) if type(default) is int else section[key]
                    values[key] = validate(key, raw)
                self.values = values
                self.geometry = parser.get("Window", "geometry", fallback="")
            except (OSError, KeyError, ValueError, UnicodeError, configparser.Error):
                self.warning = "Legacy settings unreadable. Defaults in use; original retained. Restore defaults to continue."
                return
        # Commit validated migrated preferences and geometry together. Keep the
        # legacy file unchanged; a non-null DB preference row is the migration marker.
        self.db.save_preferences(self.values, self.geometry)

    def save(self, changes=None, geometry=None, *, reset=False):
        values = DEFAULTS.copy() if reset else self.values.copy()
        for key, value in (changes or {}).items():
            values[key] = validate(key, value)
        if self.warning and not reset:
            raise ValueError(self.warning)
        geom = self.geometry if geometry is None else geometry
        if not isinstance(geom, str):
            raise ValueError("Invalid window geometry")
        self.db.save_preferences(values, geom)
        self.values, self.geometry, self.warning = values, geom, ""


def setup_logging(root):
    path = Path(root) / "ultralite.log"
    logger = logging.getLogger(PRODUCT)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    return logger


def rules(values):
    fxp = "On" if values["free_xp_enabled"] else "Off"
    gold = "On" if values["gold_enabled"] else "Off"
    crew = "enabled" if values["crew_movement"] else "disabled"
    return (
        ("Progression", f"Selected policy: {values['spending']}. Tiers I–V always use Minimal for intermediates; no crew transfers. Minimal: necessary progression only. Optimal: upgrades improving the tank's own optimal-role score. Full: fully optimise intermediates for their own roles without unnecessary inferior purchases. All policies skip redundant steps, protect reserves and keep research, purchase and mounting distinct."),
        ("Final target", "Prepare the final tank as well as currently possible for its intended role, regardless of tier or spending policy. Completion does not wait for future training, field modifications or unavailable equipment; export remaining improvements as a priority-ordered TXT checklist."),
        ("Crew", f"Crew movement is {crew}. Transfers only from and to tier VI or above, when enabled. Plan named, compatible crew for final-target requirements; intermediate tanks retain their own optimal roles. Recommend compatible barracks crew or recruitment only when needed."),
        ("Precious resources", "During progression, reserve blueprints, experimental components and demounting kits for the final target. Crew books may be used on individually designated target-bound crew even on intermediate tanks; not transient crew. Standalone Available Tank Setup may use these resources on its deliberately selected tank, subject to affordability. Recognise existing benefits."),
        ("Wallet protection", f"Reserve = {values['wallet_base']:,} credits + {values['wallet_multiplier']} × (full ammunition + consumables loadout cost). Spending cannot exceed the balance above this reserve. Include destination preparation without double-counting owned supplies. Standalone Available uses the higher of the active and selected tank buffers, not their sum, plus funds accumulated for the immediate objective up to its cost."),
        ("Other resources", f"Free XP: {fxp}, protected buffer {values['free_xp_buffer']:,} XP. Gold: {gold}, protected buffer {values['gold_buffer']:,}. When enabled only use amounts above buffers; when off recommend none. Credits within protected reserve rules; combat XP as required; existing bonds allowed; use suitable depot inventory before purchases."),
        ("Calculator and setup", "Suitability depends on tank characteristics, not wallet, garage, class preference or tier. Use matchmaking-relative comparison; each intermediate uses its own best role. Preview or standalone setup never replaces active progression; explicit target confirmation is required."),
        ("Connector", f"Garage-only polling: {PRIORITY_SECONDS}s progression/selected tank and outstanding-action data; {GENERAL_SECONDS}s other account data. Immediate priority refresh after garage cache synchronises. No polling during battle; manual sync only in garage. Cached and unavailable data must be clearly marked."),
        ("Accounts and safety", "Isolate account resources, garage, research, crew, recommendations and active routes. Share reference data, compatibility/score caches, weights and general settings. One active target per account. No credentials, Wargaming API, battle history, real-money recommendations or automatic in-game actions."),
    )

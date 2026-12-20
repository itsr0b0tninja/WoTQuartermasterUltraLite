import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from src.core.foundation import Settings, setup_logging, DEFAULTS
from src.ui.window import Window, PAGES
from src.ui.widgets import SearchDropdown


class UITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.settings = Settings(self.root.name)
        self.log = setup_logging(self.root.name)
        self.window = Window(self.settings, self.log)
        self.window.show_restored()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.app.processEvents()
        for handler in list(self.log.handlers):
            self.log.removeHandler(handler)
            handler.close()
        self.root.cleanup()

    def test_navigation_and_unavailable_services(self):
        w = self.window
        self.assertEqual(tuple(w.pages), PAGES)
        self.assertIs(w.stack.currentWidget(), w.pages["Progress"])
        for name in PAGES:
            w.buttons[name].click()
            self.assertIs(w.stack.currentWidget(), w.pages[name])
            self.assertTrue(w.buttons[name].isChecked())
        self.assertFalse(w.calculate.isEnabled())
        self.assertFalse(w.confirm_target.isEnabled())
        self.assertFalse(w.sync_button.isEnabled())
        self.assertFalse(w.configure.isEnabled())
        self.assertIn("Offline", w.connection_header.text())

    def test_controls_rules_and_geometry(self):
        w = self.window
        w.controls["wallet_base"].setValue(12345)
        w.controls["gold_enabled"].setChecked(True)
        self.assertIn("12,345", w.rules_view.toPlainText())
        self.assertIn("Gold: On", w.rules_view.toPlainText())
        self.assertTrue(w.rules_view.isReadOnly())
        self.assertEqual(Settings(self.root.name).values["wallet_base"], 12345)
        w.update_settings({}, reset=True)
        self.assertEqual(self.settings.values, DEFAULTS)
        w.resize(720, 500)
        self.app.processEvents()
        self.assertGreaterEqual(w.width(), 680)
        w.close()
        self.assertTrue(Settings(self.root.name).geometry)

    def test_calculator_and_setup_inputs(self):
        w = self.window
        self.assertEqual([n for n, c in w.tiers.items() if c.isChecked()], list(range(6, 12)))
        self.assertEqual(w.calc_config.currentText(), "Fully Configured")
        w.calc_role.setCurrentText("Artillery Support")
        self.assertEqual(w.calc_subrole.itemText(1), "Suppression")
        w.by_tank.setChecked(True)
        self.assertEqual(w.calc_modes.currentIndex(), 1)
        w.setup_role.setCurrentText("Frontline Fighter")
        self.assertEqual(w.setup_subrole.itemText(1), "Defensive Fighter")

    def test_search_dropdown(self):
        dropdown = SearchDropdown()
        dropdown.set_options([("AMX 13 105", 1), ("ELC EVEN 90", 2), ("AMX 12 t", 3)])
        dropdown.search.setText("13 1")
        self.assertEqual(dropdown.list.count(), 1)
        dropdown._choose(dropdown.list.item(0))
        self.assertEqual(dropdown.current_data(), 1)
        dropdown.search.clear()
        self.assertEqual(dropdown.list.count(), 3)
        dropdown.search.setText("aMx")
        self.assertEqual(dropdown.list.count(), 2)
        dropdown.set_options([("ELC EVEN 90", 2)])
        self.assertIsNone(dropdown.current_data())
        dropdown.search.clear()
        self.assertEqual(dropdown.list.count(), 1)

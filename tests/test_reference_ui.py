import os
import tempfile
import unittest
from types import SimpleNamespace
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from PySide6.QtWidgets import QApplication
from src.core.foundation import Settings, setup_logging
from src.ui.window import Window


class FixtureCache:
    reference=SimpleNamespace(active={"game_version":"2.4.2.2","revision":1})
    def vehicles(self):
        return [{"id":1,"name":"T-34","nation":"USSR","tier":5,"researchable":True,"class":"mediumTank","game_tags":[]},
                {"id":2,"name":"T-34","nation":"China","tier":5,"researchable":False,"class":"mediumTank","game_tags":[]},
                {"id":3,"name":"AMX 13 105","nation":"France","tier":10,"researchable":True,"class":"lightTank","game_tags":["role_LT_scout"]}]


class ReferenceUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def test_reference_options_and_cached_garage_filter(self):
        with tempfile.TemporaryDirectory() as root:
            log=setup_logging(root)
            w=Window(Settings(root),log)
            w.set_reference(FixtureCache(),"Verified locally")
            self.assertTrue(w.calc_tank.isEnabled())
            self.assertEqual(w.calc_tank.list.count(),2)
            self.assertEqual(w.setup_tank.list.count(),3)
            self.assertTrue(w.nation.isEnabled())
            self.assertFalse(w.garage_filter.isEnabled())
            w.calc_tank.search.setText("13 1")
            self.assertEqual(w.calc_tank.list.count(),1)
            w.calc_tank.search.clear()
            w.set_garage({"data":{"rows":[{"tank_id":2}]}})
            self.assertTrue(w.garage_filter.isEnabled())
            w.garage_filter.setChecked(True)
            self.assertEqual(w.setup_tank.list.count(),1)
            w.setup_tank._choose(w.setup_tank.list.item(0))
            self.assertEqual(w.setup_tank.current_data(),2)
            w.set_garage({"data":{"rows":[{"tank_id":1}]}})
            self.assertIsNone(w.setup_tank.current_data())
            self.assertEqual(w.setup_tank.list.count(),1)
            self.assertFalse(w.calculate.isEnabled())
            self.assertFalse(w.configure.isEnabled())
            w.set_reference(None,"Unavailable")
            self.assertFalse(w.calc_tank.isEnabled())
            self.assertFalse(w.setup_tank.isEnabled())
            w.close()
            for h in list(log.handlers):
                log.removeHandler(h)
                h.close()

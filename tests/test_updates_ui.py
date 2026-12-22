import os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from PySide6.QtWidgets import QApplication
from src.core.foundation import Settings,setup_logging,VERSION
from src.core.accounts import Accounts
from src.core.connector import ConnectorClient
from src.ui.window import Window
from src.ui.updates import Updates
from test_updates import Fixture,entry,mod_bytes
from test_reference import manifest_for

class UpdateUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def test_check_and_cancel_install_controls(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);settings=Settings(root);log=setup_logging(root)
            accounts=Accounts(settings.db,log);c=ConnectorClient(root,accounts,log);c.configure_region("eu")
            w=Window(settings,log,accounts,c)
            game=root/"game";game.mkdir();(game/"WorldOfTanks.exe").write_bytes(b"stub");(game/"version.xml").write_text("<root><version>2.4.2.2</version></root>")
            (game/"mods"/"2.4.2.2").mkdir(parents=True)
            db=root/"catalogue";db.write_bytes(b"fixture")
            t=Fixture(app=entry("1.2.0",b"MZfixture"),mod=entry("1.0.0",mod_bytes("1.0.0"),True),db=manifest_for(db))
            u=Updates(w,t,auto=False);w.updates=u;u.connector.current="1.0.0"
            try:
                u.start();u.set_game(game)
                u.check_all();u.future.result(timeout=10);u.finish()
                self.assertIn("1.2.0",w.app_update_status.text());self.assertFalse(w.app_install.isEnabled())
                self.assertTrue(w.db_install.isEnabled());self.assertTrue(w.mod_install.isEnabled())
                with patch.object(u,"confirm",return_value=False):
                    u.install_db();u.install_mod()
                self.assertFalse((root/"database"/"installed.json").exists())
                self.assertEqual(list((game/"mods"/"2.4.2.2").iterdir()),[])
                self.assertIsNone(u.future)
            finally:
                w.close()
                for h in list(log.handlers):log.removeHandler(h);h.close()

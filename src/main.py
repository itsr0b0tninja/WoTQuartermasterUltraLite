"""Run in development with python -m src.main; final EXE packaging is Section 12."""
import argparse
import logging
import sqlite3
from pathlib import Path
import sys

from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from .core.database import Database
from .core.accounts import Accounts
from .core.foundation import PRODUCT, VERSION, Settings, default_root, setup_logging
from .ui.window import Window


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, help="Independent local data folder")
    parser.add_argument("--smoke-test", action="store_true")
    args = parser.parse_args(argv)
    app = QApplication([])
    app.setApplicationName(PRODUCT)
    app.setApplicationVersion(VERSION)
    root = args.root or default_root()
    root.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(root / "ultralite.lock"))
    if not lock.tryLock(0):
        if not args.smoke_test:
            QMessageBox.warning(None, PRODUCT, "This Ultra Lite data folder is already in use.")
        return 3
    try:
        db = Database(root)
        settings = Settings(root, db)
        logger = setup_logging(root)
        logger.info("STARTUP %s", VERSION)
        accounts = Accounts(db, logger)
        window = Window(settings, logger, accounts)
        window.show_restored()
        if args.smoke_test:
            QTimer.singleShot(150, window.close)
        code = app.exec()
        logger.info("SHUTDOWN")
        return code
    except (OSError, ValueError, sqlite3.Error) as exc:
        if not args.smoke_test:
            QMessageBox.critical(None, PRODUCT, "Local storage unavailable. Existing data retained.\n" + str(exc))
        else:
            print("Storage startup failed:", exc, file=sys.stderr)
        return 2
    finally:
        logging.shutdown()
        lock.unlock()


if __name__ == "__main__":
    sys.exit(main())

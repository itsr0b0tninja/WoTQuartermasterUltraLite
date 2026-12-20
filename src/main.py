"""Run in development with python -m src.main; final EXE packaging is Section 12."""
import argparse
import logging
from pathlib import Path
import sys

from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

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
        settings = Settings(root)
        logger = setup_logging(root)
        logger.info("STARTUP %s", VERSION)
        window = Window(settings, logger)
        window.show_restored()
        if args.smoke_test:
            QTimer.singleShot(150, window.close)
        code = app.exec()
        logger.info("SHUTDOWN")
        return code
    finally:
        logging.shutdown()
        lock.unlock()


if __name__ == "__main__":
    sys.exit(main())

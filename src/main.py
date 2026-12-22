"""Run in development with python -m src.main; final EXE packaging is Section 12."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import logging
import sqlite3
from pathlib import Path
import sys

from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from .core.database import Database
from .core.accounts import Accounts
from .core.connector import ConnectorClient
from .core.reference import ReferenceDatabase, read_json
from .core.compatibility import CompatibilityCache
from .core.foundation import PRODUCT, VERSION, Settings, default_root, setup_logging
from .ui.window import Window
from .ui.updates import Updates
from .core import updater


def smoke_webengine():
    """Prove frozen QtWebEngine renderer/JavaScript works without network."""
    from PySide6.QtCore import QEventLoop, QTimer, QUrl
    from .core.tomato_browser import PublicBrowser
    from .core.tomato_dom import DOM_SCRIPT, tank_url, parse_snapshot
    browser=PublicBrowser();loop=QEventLoop();timer=QTimer();timer.setSingleShot(True)
    result=[]
    def loaded(ok):
        if not ok:loop.quit();return
        browser.page.runJavaScript(DOM_SCRIPT,lambda payload:(result.append(payload),loop.quit()))
    # Use a local synthetic document rather than contacting the source.
    try:
        browser.page.loadFinished.connect(loaded)
        browser.page.setHtml('<main><h1>Manticore</h1><button aria-pressed="true">EU</button><button role="tab" aria-selected="true">Stats</button><div><button role="radio" aria-checked="true">Recent 30 Days</button></div><div><span>52–56% players</span><div>−0.70%</div></div></main>',QUrl(tank_url(58961,"manticore","stats")))
        timer.timeout.connect(loop.quit);timer.start(15000);loop.exec();timer.stop()
        if not result or parse_snapshot(result[0],58961,"stats")["differential_pp"]!=-.7:
            raise RuntimeError("QtWebEngine DOM smoke check failed")
    finally:
        browser.close()


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, help="Independent local data folder")
    parser.add_argument("--smoke-test", action="store_true")
    parser.add_argument("--reference-package", type=Path, help="Import a local official QMPACK (development/offline)")
    parser.add_argument("--reference-manifest", type=Path, help="Matching official database.json")
    parser.add_argument("--update-helper",help=argparse.SUPPRESS)
    parser.add_argument("--update-health",help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if bool(args.reference_package) != bool(args.reference_manifest):
        parser.error("Both reference-package and reference-manifest are required")
    app = QApplication([])
    app.setApplicationName(PRODUCT)
    app.setApplicationVersion(VERSION)
    root = (args.root or default_root()).resolve()
    root.mkdir(parents=True, exist_ok=True)
    if args.update_helper:
        try:return updater.helper(root,args.update_helper)
        except Exception:return 4
    try:
        if not args.smoke_test and not updater.startup_gate(root,args.update_health):return 0
    except (OSError,ValueError,TypeError,KeyError) as exc:
        QMessageBox.critical(None,PRODUCT,"Update recovery needs attention. Existing data retained.\n"+str(exc));return 4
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
        connector = ConnectorClient(root, accounts, logger)
        window = Window(settings, logger, accounts, connector)
        window.updates=Updates(window,auto=not args.smoke_test)
        connector_timer = QTimer(window)
        connector_timer.timeout.connect(window.poll_connector)
        if not args.update_health:
            window.poll_connector()
            connector_timer.start(1000)
        window.show_restored()
        failure = []
        def prepare_reference():
            reference = ReferenceDatabase(root)
            if args.reference_package is not None:
                reference.install_local(args.reference_package, read_json(args.reference_manifest))
            else:
                reference.load()
            if reference.active is None:
                return None, reference.note
            cache = CompatibilityCache(db, reference)
            try:rebuilt = cache.ensure()
            except Exception:
                # A valid package whose compatibility projection fails must
                # not destroy a previously working reference generation.
                state=reference.state()
                if not state["previous"] or reference.active==state["previous"]:raise
                reference.rollback();cache=CompatibilityCache(db,reference);rebuilt=cache.ensure()
                reference.note="New database cache failed; previous verified database restored"
            logger.info("REFERENCE_CACHE_%s", "BUILT" if rebuilt else "REUSED")
            return cache, reference.note

        # First cache build can take several seconds. Keep the shell responsive
        # and publish the cache to Qt only after transactional completion.
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(prepare_reference)
            timer = QTimer(window)
            def finish_reference():
                if not future.done():
                    return
                timer.stop()
                try:
                    cache, note = future.result()
                    window.set_reference(cache,note)
                    if args.update_health:
                        updater.confirm_health(root,args.update_health)
                        window.poll_connector();connector_timer.start(1000)
                    window.updates.start()
                    if args.smoke_test:
                        smoke_webengine();logger.info("WEBENGINE_SMOKE_PASSED")
                except Exception:
                    logger.warning("REFERENCE_LOAD_FAILED")
                    window.set_reference(None,"Shared database or compatibility cache unavailable. Verified repair required.")
                    if args.smoke_test or args.update_health:
                        failure.append(True)
                        if args.update_health:QTimer.singleShot(0,window.close)
                    else:window.updates.start()
                if args.smoke_test:
                    QTimer.singleShot(150, window.close)
            timer.timeout.connect(finish_reference)
            timer.start(75)
            code = app.exec()
        window.updates.close()
        # The updater's helper relies on the portable lock to protect SQLite
        # and the active reference; await any outstanding route/setup writers
        # before releasing that lock, even after the window has closed.
        window.service_executor.shutdown(wait=True,cancel_futures=True)
        logger.info("SHUTDOWN")
        return 1 if failure else code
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

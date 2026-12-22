"""Bounded public-page transport using the already-pinned PySide6 WebEngine.

Main-thread prototype for Section 01A. No connector integration or background polling.
The application can later use an asynchronous adapter rather than blocking the GUI.
"""
import time
from urllib.robotparser import RobotFileParser
from urllib.request import Request,urlopen
from .tomato_dom import SOURCE,DOM_SCRIPT,tank_url,parse_snapshot,EvidenceUnavailable

AGENT="WoTQuartermasterUltraLite/1.1.0 (on-demand personal-use statistics)"
class PublicBrowser:
    def __init__(self, timeout=35):
        from PySide6.QtWidgets import QApplication
        from PySide6.QtWebEngineCore import QWebEngineProfile,QWebEnginePage
        from PySide6.QtCore import QThread
        app=QApplication.instance()
        if app is None or QThread.currentThread()!=app.thread():
            raise RuntimeError("WebEngine requires application main thread")
        self.timeout=timeout
        self.profile=QWebEngineProfile()
        self.profile.setHttpUserAgent(self.profile.httpUserAgent()+" "+AGENT)
        self.page=QWebEnginePage(self.profile)
        self.page.certificateError.connect(lambda error:error.rejectCertificate())
        self.last=0
        self.robots=None
    def close(self):
        from PySide6.QtCore import QCoreApplication,QEvent
        self.page.deleteLater()
        QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
        self.profile.deleteLater()
        QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete)
    def _check(self,url):
        if self.robots is None:
            try:
                with urlopen(Request(SOURCE+"/robots.txt",headers={"User-Agent":AGENT}),timeout=10) as r:
                    if r.status!=200 or r.geturl()!=SOURCE+"/robots.txt":raise EvidenceUnavailable("Crawling policy unavailable")
                    raw=r.read(65537)
                    if len(raw)>65536:raise EvidenceUnavailable("Crawling policy too large")
                self.robots=RobotFileParser();self.robots.parse(raw.decode("utf-8").splitlines())
            except (OSError,UnicodeError) as e:raise EvidenceUnavailable("Crawling policy unavailable") from e
        if not self.robots.can_fetch(AGENT,url):raise EvidenceUnavailable("Crawling policy does not allow request")
    def read(self,tank_id,slug,tab):
        from PySide6.QtCore import QEventLoop,QTimer,QUrl
        url=tank_url(tank_id,slug,tab);self._check(url)
        loop=QEventLoop(); deadline=time.monotonic()+self.timeout
        timer=QTimer();timer.setInterval(750); state={"done":False,"busy":False,"error":None}
        def end():
            state["done"]=True;timer.stop();loop.quit()
        def loaded(info):
            from PySide6.QtWebEngineCore import QWebEngineLoadingInfo
            if info.status()==QWebEngineLoadingInfo.LoadStatus.LoadFailedStatus:
                state["error"]=info.errorString();end()
        def tick():
            if state["done"]:return
            if time.monotonic()>=deadline:
                if "partial" in state:state["result"]=state["partial"]
                else:state["error"]="Statistics not rendered within deadline"
                end();return
            if state["busy"]:return
            state["busy"]=True
            def got(payload):
                state["busy"]=False
                if state["done"]:return
                try:result=parse_snapshot(payload,tank_id,tab)
                except (ValueError,TypeError,AttributeError):return
                if tab=="loadouts" and result["gaps"]:
                    state["partial"]=result
                    return
                state["result"]=result;end()
            self.page.runJavaScript(DOM_SCRIPT,got)
        self.page.loadingChanged.connect(loaded)
        def start():
            self.page.load(QUrl(url));timer.start()
        timer.timeout.connect(tick)
        # At least one second between requested public page navigations.
        QTimer.singleShot(max(0,int((self.last+1-time.monotonic())*1000)),start)
        try:loop.exec()
        finally:
            self.page.loadingChanged.disconnect(loaded);timer.stop();self.last=time.monotonic()
        if "result" not in state:
            self.page.triggerAction(self.page.WebAction.Stop)
            raise EvidenceUnavailable(state["error"] or "No evidence")
        return state["result"]

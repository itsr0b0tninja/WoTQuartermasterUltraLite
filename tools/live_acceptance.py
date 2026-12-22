"""Explicit integration check using the production public transport and cache.
Runs on demand only; never sends account information or makes in-game changes.
"""
import json, tempfile, sys
from PySide6.QtWidgets import QApplication
from src.core.tomato_browser import PublicBrowser
from src.core.statistics_cache import StatisticsCache

SAMPLES=((58961,"manticore"),(7169,"is-7"),(12049,"jg-pz-e-100"))

def main():
    app=QApplication([])
    browser=PublicBrowser()
    try:
        with tempfile.TemporaryDirectory() as d:
            cache=StatisticsCache(d)
            calls=[]
            def demand(tid,slug,kind):
                def fetch(t,k):
                    calls.append((t,k))
                    return browser.read(t,slug,k)
                ev=cache.demand(tid,kind,fetch)
                if ev.error or ev.status!="fresh" or not ev.data:
                    raise RuntimeError(f"{tid} {kind}: {ev.error or ev.status}")
                again=cache.demand(tid,kind,lambda *_: (_ for _ in ()).throw(AssertionError("Redundant fetch")))
                assert again==ev
                return ev.data
            for tid,slug in SAMPLES:
                data=demand(tid,slug,"stats")
                assert data["tank_id"]==tid and data["region"]=="EU" and data["period_days"]==30 and data["cohort"]=="52–56%"
                print(json.dumps({"rank":data},ensure_ascii=False),flush=True)
            tid,slug=SAMPLES[0]
            data=demand(tid,slug,"loadouts")
            assert data.get("tables") and data.get("crew")
            print(json.dumps({"tank_id":tid,"tables":{k:len(v["rows"]) for k,v in data["tables"].items()},"crew":len(data["crew"]),"gaps":data.get("gaps")},ensure_ascii=False),flush=True)
            pro=demand(tid,slug,"pro-loadouts")
            print(json.dumps({"tank_id":tid,"pro":pro},ensure_ascii=False),flush=True)
            assert len(calls)==5
            print("PASS: source and 24-hour cache reuse; five requests for five records",flush=True)
    finally:
        browser.close()
    return 0

if __name__=="__main__":sys.exit(main())

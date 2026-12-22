"""Explicit 01A live test, not application startup or scheduled collection."""
import json,sys
from PySide6.QtWidgets import QApplication
from src.core.tomato_browser import PublicBrowser
from src.core.tomato_dom import EvidenceUnavailable

SAMPLES=((58961,"manticore"),(7169,"is-7"),(12049,"jg-pz-e-100"),(16417,"m44"),(1,"t-34"),(5265,"cs-63"),(22305,"ares-90-c"))
def main():
    app=QApplication([])
    browser=PublicBrowser(timeout=35)
    errors=[]
    try:
        for tid,slug in SAMPLES:
            try:
                result=browser.read(tid,slug,"stats")
                print(json.dumps({"rank":result},ensure_ascii=False),flush=True)
            except EvidenceUnavailable as e:
                errors.append((tid,"stats",str(e)));print("UNAVAILABLE",errors[-1],flush=True)
                # Stop on source denial or network failure, never keep probing.
                if "ERR_" in str(e) or "policy" in str(e):break
        else:
            for tid,slug in (SAMPLES[0],SAMPLES[1],SAMPLES[3]):
                for tab in ("loadouts","pro-loadouts"):
                    try:
                        r=browser.read(tid,slug,tab)
                        print(json.dumps({"tab":tab,"tank_id":tid,"tables":{k:len(v["rows"]) for k,v in r.get("tables",{}).items()},"crew":sum(len(x["perks"]) for x in r.get("crew",[])),"gaps":r.get("gaps"),"ammo":r.get("ammo")},ensure_ascii=False),flush=True)
                        if tab=="loadouts" and (not r["tables"] or not r["crew"]):
                            errors.append((tid,tab,"incomplete required analytics"))
                    except EvidenceUnavailable as e:
                        errors.append((tid,tab,str(e)));print("UNAVAILABLE",errors[-1],flush=True)
                        if "ERR_" in str(e) or "policy" in str(e):return 1
    finally:browser.close()
    print("Failures:",errors,flush=True)
    return int(bool(errors))
if __name__=="__main__":sys.exit(main())

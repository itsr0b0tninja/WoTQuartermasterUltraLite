"""Section 12 uses this after verified Windows artefacts have been built.
Writes local metadata only; never publishes a release.
"""
import argparse,json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.core.update_transport import EXE,RELEASE,MAX_EXE,MAX_MOD,connector_name,fingerprint,version,asset,component_manifest
from src.core.connector_install import validate_mod

def build(folder,app_version,connector_version,patches):
    version(app_version);version(connector_version)
    appfile=folder/EXE;modfile=folder/connector_name(connector_version)
    app=asset({"version":app_version,"url":RELEASE+"v"+app_version+"/"+EXE,**fingerprint(appfile,MAX_EXE)})
    with appfile.open("rb") as f:
        if f.read(2)!=b"MZ":raise ValueError("Invalid executable")
    mod=asset({"version":connector_version,"url":RELEASE+"v"+app_version+"/"+modfile.name,
        "protocol":1,"min_app_version":app_version,"game_versions":patches,**fingerprint(modfile,MAX_MOD)},True)
    validate_mod(modfile.read_bytes(),mod)
    manifest={"schema":1,"app":app,"connector":mod}
    component_manifest(json.dumps(manifest).encode())
    return manifest

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("folder",type=Path);p.add_argument("--app-version",required=True)
    p.add_argument("--connector-version",required=True);p.add_argument("--certified-game-patch",action="append",required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    result=build(a.folder,a.app_version,a.connector_version,a.certified_game_patch)
    with a.output.open("x",encoding="utf-8") as f:json.dump(result,f,indent=2);f.write("\n")

"""Generate local acceptance metadata only; not a release manifest."""
import argparse,json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools.component_manifest import build
from src.core.foundation import VERSION
from src.core.connector_install import AcceptanceTransport
from src.core.update_transport import Transport,EXE,connector_name,fingerprint,MAX_EXE

def create(folder,patch):
    m=build(folder,VERSION,VERSION,[patch])
    (folder/"acceptance-connector.json").write_text(json.dumps({"purpose":"acceptance","app":m["app"],"connector":m["connector"]},indent=2)+"\n",encoding="utf-8")
    assert AcceptanceTransport(Transport(),folder).local()==m["connector"]
    names=[EXE,connector_name(VERSION),"acceptance-connector.json"]
    (folder/"SHA256SUMS.txt").write_text("".join(fingerprint(folder/n,MAX_EXE)["sha256"]+"  "+n+"\n" for n in names),encoding="ascii")
    return m

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("folder",type=Path);p.add_argument("--target-patch",required=True)
    a=p.parse_args();create(a.folder,a.target_patch)

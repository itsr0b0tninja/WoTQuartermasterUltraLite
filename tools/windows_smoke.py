"""Run the actual frozen GUI twice against an official catalogue in CI."""
import os,subprocess,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.core.foundation import VERSION

def main():
    exe=Path(sys.argv[1]).resolve();manifest=Path(os.environ["ULTRALITE_TEST_MANIFEST"]).resolve()
    import json
    package=manifest.parent/json.loads(manifest.read_text())["name"]
    with tempfile.TemporaryDirectory(prefix="Ultra Lite acceptance ") as d:
        root=Path(d)/"UltraLiteData"
        def run(*args):
            subprocess.run([str(exe),"--root",str(root),"--smoke-test",*map(str,args)],check=True,timeout=240)
        run("--reference-package",package,"--reference-manifest",manifest)
        log=root/"ultralite.log"
        assert ("STARTUP "+VERSION) in log.read_text() and "REFERENCE_CACHE_BUILT" in log.read_text()
        run()
        lines=log.read_text()
        assert "REFERENCE_CACHE_REUSED" in lines and lines.count("SHUTDOWN")==2
        assert lines.count("WEBENGINE_SMOKE_PASSED")==2
        assert (root/"ultralite.sqlite3").is_file()
        print("Frozen EXE startup, official reference cache build, restart, cache reuse and WebEngine DOM passed")

if __name__=="__main__":main()

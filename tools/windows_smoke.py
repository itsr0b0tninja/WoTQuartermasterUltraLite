"""Run the actual frozen GUI twice against an official catalogue in CI."""
import os,subprocess,sys,tempfile
from pathlib import Path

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
        assert "STARTUP 1.0.0" in log.read_text() and "REFERENCE_CACHE_BUILT" in log.read_text()
        run()
        lines=log.read_text()
        assert "REFERENCE_CACHE_REUSED" in lines and lines.count("SHUTDOWN")==2
        assert (root/"ultralite.sqlite3").is_file()
        print("Frozen EXE startup, official reference cache build, restart and cache reuse passed")

if __name__=="__main__":main()

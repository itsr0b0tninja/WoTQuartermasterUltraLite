"""Official QMPACK updates; independent from application/connector versions.
Activation on restart avoids changing the reference generation during a route job.
"""
from pathlib import Path
import tempfile,os
from .reference import ReferenceDatabase,manifest_entry,version,verify,description
from .update_transport import Transport,need

class DatabaseUpdates:
    def __init__(self,root,transport=None):
        self.reference=ReferenceDatabase(root)
        self.transport=transport or Transport()
    def check(self):
        ref=self.reference;active=ref.load()
        remote=manifest_entry(self.transport.manifest(True))
        try:current=ref.state()["current"]
        except (OSError,ValueError):return remote,"Registry damaged; verified repair available"
        if current:
            need(version(remote)>=version(current),"Official database is older than installed; no downgrade")
            if version(remote)==version(current):need(remote==current,"Conflicting database revision")
        if active==remote:return None,"Database is current: "+description(active)
        return remote,"Database available: "+description(remote)
    def install(self,m):
        m=manifest_entry(m);ref=self.reference
        # Reuse a previously verified same-version package (e.g. rollback or
        # damaged pointer repair), avoiding another 27 MB download.
        target=ref.path(m)
        try:verify(target,m)
        except Exception:pass
        else:return ref.install_local(target,m,repair=True)
        # Use exactly the already validated manifest; the staged content is
        # checked again by the existing local installation boundary.
        fd,n=tempfile.mkstemp(prefix=".download-",suffix=".partial",dir=ref.folder);os.close(fd)
        temp=Path(n);temp.unlink()
        try:
            self.transport.download(m,temp)
            verify(temp,m)
            return ref.install_local(temp,m,repair=True)
        finally:temp.unlink(missing_ok=True)
    def rollback(self):return self.reference.rollback()

"""Official manifest and QMPACK verification adapted from Quartermaster Lite src/core/database.py.
Package access is read-only; the update service stages verified downloads.
"""
from contextlib import contextmanager
from pathlib import Path
import hashlib, json, os, re, shutil, tempfile, sqlite3
from .qmpack import Pack, FORMAT, sha

def unsafe(path):
    return path.is_symlink() or getattr(path, 'is_junction', lambda: False)()

REPO='itsr0b0tninja/WoTQuartermasterDB'
MANIFEST='https://raw.githubusercontent.com/'+REPO+'/main/database.json'
RELEASE='https://github.com/'+REPO+'/releases/download/'
MAX_PACKAGE=256*1024*1024
LIMIT=64*1024
HEX=re.compile(r'[a-f0-9]{64}')
VERSION=re.compile(r'\d+\.\d+\.\d+\.\d+')
DATA=set('value_pool optimisation_metadata native_row_headers native_document_parts native_document_fallback symbols native_fact_values native_field_observations file_native_equivalence mobility_estimates data_actual_observations data_automatic_defaults capture_files data_config_records data_corrections data_definitions data_file_fields file_records data_file_relationships file_sources data_finding_resolution identity_links data_map_geometry map_links data_map_modes data_mechanics_links metadata minimaps module_links data_parameters data_research_edges data_research_links research_targets rule_definition_links data_rules data_source_index data_text_restorations fit_profiles fit_profile_entries fit_vehicle_profiles fit_provenance nested_chunks nested_parts nested_values research_prerequisite_index refinement_metadata'.split())
INDEX=set('configuration_module configuration_native_row correction_lookup definition_member file_field_id file_identity file_member file_source_fields file_source_records file_source_relationships file_target_relationships file_to_native finding_lookup fit_native_vehicle fit_profile_vehicles map_file_native module_vehicle native_catalogue native_fact_observations native_semantic native_to_file_equivalence observation_lookup research_prerequisite research_target rule_definitions rule_source_member symbol_lookup'.split())

def need(ok,message):
    if not ok: raise ValueError(message)

def manifest_entry(m):
    need(isinstance(m,dict) and m.get('format')==FORMAT and type(m.get('schema')) is int and m['schema']==1,'Incompatible database format or schema')
    v=m.get('game_version'); r=m.get('revision'); h=m.get('sha256')
    need(isinstance(v,str) and len(v)<=40 and VERSION.fullmatch(v) and type(r) is int and 1<=r<=2**31-1,'Invalid database version')
    need(isinstance(h,str) and HEX.fullmatch(h) and type(m.get('bytes')) is int and 0<m['bytes']<=MAX_PACKAGE,'Invalid database checksum or size')
    n='WoTQuartermasterDB-'+v+'-r'+str(r)+'.qmpack'
    tag='wot-'+v+'-r'+str(r)+'-'+h[:12]
    need(m.get('name')==n and m.get('tag')==tag and m.get('url')==RELEASE+tag+'/'+n,'Invalid official database URL')
    return {k:m[k] for k in ('format','schema','game_version','revision','sha256','bytes','name','tag','url')}

def version(m): return (*map(int,m['game_version'].split('.')),m['revision'])
def description(m): return m['game_version']+' r'+str(m['revision']) if m else 'Not installed'

def fingerprint(path):
    need(path.is_file() and not unsafe(path),'Database missing or unsafe')
    size=path.stat().st_size; need(0<size<=MAX_PACKAGE,'Database size invalid')
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''): h.update(block)
    return size,h.hexdigest()

def verify(path,m,deep=False):
    m=manifest_entry(m)
    need(fingerprint(path)==(m['bytes'],m['sha256']),'Database checksum or size mismatch')
    with Pack(path,cache_bytes=0) as p:
        c=p._c
        need(c.execute('PRAGMA quick_check').fetchone()==('ok',),'Database integrity check failed')
        identity=p.manifest.get('collector_identity',{})
        need(identity.get('game_version')==m['game_version'] and identity.get('revision')==m['revision'],'Database identity mismatch')
        need(all(isinstance(identity.get(k),str) and HEX.fullmatch(identity[k]) for k in ('version_sha256','file_inventory_sha256','native_capture_sha256')),'Missing database source identity')
        need({n for ns,n in p.sections if ns=='data'}==DATA and {n for ns,n in p.sections if ns=='index'}==INDEX,'Incomplete database directory')
        keys=list(c.execute('SELECT rule_key FROM qm_reference_rules ORDER BY rule_key'))
        need(len(keys)==p.reference_manifest['rule_count'] and len(keys)>0,'Missing reference rules')
        records={}
        for (k,) in keys:
            x=p.reference(k); records[k]=(x['category'],x['status'],x['value'],x['source'],x['scope'])
        need(sha(json.dumps(records,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode())==p.reference_manifest['records_digest'],'Reference rule digest mismatch')
        if deep:
            for ns,n in p.sections: p.integrity(ns,n)
        return {'sections':len(p.sections),'rules':len(keys)}

def read_json(path):
    need(path.is_file() and not unsafe(path) and path.stat().st_size <= LIMIT,
         "Missing or unsafe database registry")
    with path.open("rb") as file:
        raw = file.read(LIMIT + 1)
    need(len(raw) <= LIMIT, "Manifest too large")
    return json.loads(raw)


def atomic_json(path, value):
    fd, name = tempfile.mkstemp(prefix=".registry-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(value, file, sort_keys=True, indent=2)
            file.flush()
            os.fsync(file.fileno())
        need(not unsafe(path), "Unsafe database registry")
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


class ReferenceDatabase:
    """Read verified local packages. Registry follows Lite's current/previous pattern.

    Local import and the official updater share this installation boundary.
    """
    def __init__(self, root):
        self.folder = Path(root) / "database"
        need(not unsafe(self.folder), "Unsafe database directory")
        self.folder.mkdir(parents=True, exist_ok=True)
        self.pointer = self.folder / "installed.json"
        self.active = None
        self.active_stamp = None
        self.note = "No verified local database"

    def path(self, m):
        return self.folder / manifest_entry(m)["name"]

    def state(self):
        if not self.pointer.exists() and not unsafe(self.pointer):
            return {"current": None, "previous": None}
        raw = read_json(self.pointer)
        need(isinstance(raw, dict) and set(raw) == {"current", "previous"}, "Invalid database registry")
        result = {k: manifest_entry(v) if v is not None else None for k, v in raw.items()}
        need(not (result["current"] and result["previous"] and
                  result["current"]["name"] == result["previous"]["name"]), "Duplicate registry entries")
        return result

    def stamp(self, m):
        path = self.path(m)
        need(not unsafe(path), "Unsafe package path")
        s = path.stat()
        return (s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_ino)

    def load(self):
        self.active = self.active_stamp = None
        try:
            state = self.state()
        except (OSError, ValueError):
            self.note = "Database registry damaged; verified repair required"
            return None
        for role in ("current", "previous"):
            m = state[role]
            if m is None:
                continue
            try:
                before = self.stamp(m)
                verify(self.path(m), m)
                after = self.stamp(m)
                need(before == after, "Database changed during verification")
                self.active, self.active_stamp = m, after
                self.note = "Verified locally" if role == "current" else "Using previous verified database"
                return m
            except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
                continue
        self.note = "No verified local database"
        return None

    def install_local(self, source, manifest, *, repair=False):
        m = manifest_entry(manifest)
        source = Path(source)
        invalid=False
        try:state=self.state()
        except (OSError,ValueError):
            need(repair and self.pointer.is_file() and not unsafe(self.pointer) and self.pointer.stat().st_size<=LIMIT,"Invalid database registry; explicit repair required")
            state={"current":None,"previous":None};invalid=True
        current = state["current"]
        if current:
            need(version(m) >= version(current), "Refusing database downgrade")
            if version(m) == version(current):
                need(m == current, "Conflicting database at same revision")
        verify(source, m)
        target = self.path(m)
        need(not unsafe(target), "Unsafe database target")
        if source.resolve() != target.resolve():
            # Verify staged bytes before any registry switch, retain previous verified package.
            fd, temp = tempfile.mkstemp(prefix=".package-", suffix=".partial", dir=self.folder)
            os.close(fd)
            try:
                shutil.copyfile(source, temp)
                verify(Path(temp), m)
                need(not unsafe(target), "Unsafe database target")
                os.replace(temp, target)
            finally:
                Path(temp).unlink(missing_ok=True)
        prior = None
        for candidate in (current, state["previous"]):
            if candidate and candidate["name"] != m["name"]:
                try:
                    verify(self.path(candidate), candidate)
                    prior = candidate
                    break
                except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
                    continue
        if invalid:
            backup=self.folder/"installed.invalid.json"
            need(not unsafe(backup),"Unsafe registry backup")
            if not backup.exists():
                with backup.open("xb") as f:f.write(self.pointer.read_bytes());f.flush();os.fsync(f.fileno())
        atomic_json(self.pointer, {"current": m, "previous": prior})
        need(self.load() == m, "Installed package could not be verified")
        return m

    def rollback(self):
        state=self.state();previous=state["previous"]
        need(previous is not None,"No previous verified database")
        verify(self.path(previous),previous)
        current=state["current"]
        if current:
            try:verify(self.path(current),current)
            except (OSError,ValueError,KeyError,TypeError,sqlite3.Error):current=None
        atomic_json(self.pointer,{"current":previous,"previous":current})
        need(self.load()==previous,"Previous database could not be activated")
        return previous

    @contextmanager
    def read(self):
        m = self.active
        need(m is not None and self.active_stamp == self.stamp(m),
             "No verified database or database changed on disk")
        with Pack(self.path(m)) as pack, pack.snapshot():
            yield pack
            need(self.active_stamp == self.stamp(m), "Database changed during read")

"""Read-only complete QMPACK reader ported from the approved Master Collector / Full reader (CP0122). No writer or collection code."""
from __future__ import annotations
import bisect, collections, contextlib, dataclasses, gzip, hashlib, itertools, json, math, pathlib, sqlite3, zlib

MAX_ROWS = 8192
MAX_RAW = 8 * 1024 * 1024
MAX_CANONICAL = 16 * 1024 * 1024
TARGET = 512 * 1024
FORMAT = 'WoTQuartermaster independent gzip blocks candidate 1'

class PackError(ValueError): pass
class Conflict(PackError): pass

def j(v): return json.dumps(v, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
def sha(v): return hashlib.sha256(v).hexdigest()
def scalar(v):
    if v is None or type(v) is str or type(v) is int and -(2**63)<=v<2**63 or type(v) is float and math.isfinite(v): return v
    raise PackError('invalid scalar')
def orderkey(v):
    scalar(v)
    if v is None: return (0,0)
    if type(v) in (int,float): return (1,v)
    return (2,v.encode('utf-8'))
def key(vals):
    out=[]
    for x in vals:
        if x is None: out.append('0!')
        elif type(x) is int and -(2**63)<=x<2**63: out.append('1'+f'{x+2**63:016x}'+'!')
        elif type(x) is str: out.append('2'+x.encode().hex()+'!')
        else: raise PackError('unsupported retrieval key')
    return ''.join(out)

def inflate(payload,size,digest,limit=MAX_RAW):
    if type(size) is not int or not 0<size<=limit or not isinstance(payload,bytes) or len(payload)>limit+65536: raise PackError('gzip limits')
    try:
        z=zlib.decompressobj(31); raw=z.decompress(payload,size+1)
        if len(raw)!=size or not z.eof or z.unused_data or z.unconsumed_tail or sha(raw)!=digest: raise PackError('gzip integrity')
        return raw
    except zlib.error as e: raise PackError('invalid gzip') from e

def decode(codec,raw,count,width):
    if not 0<count<=MAX_ROWS or not 0<width<=256: raise PackError('row limits')
    data=json.loads(raw); budget=0
    if not isinstance(data,list): raise PackError('invalid JSON block')
    if codec=='rows':
        if len(data)!=count or any(not isinstance(r,list) or len(r)!=width for r in data): raise PackError('row shape')
        for r in data:
            for x in r: scalar(x)
        rows=tuple(tuple(r) for r in data)
    elif codec=='columns':
        if len(data)!=width: raise PackError('column width')
        cols=[]
        for spec in data:
            if not isinstance(spec,list) or not spec: raise PackError('column shape')
            tag=spec[0]
            if tag=='c' and len(spec)==2:
                x=scalar(spec[1]); budget+=len(j(x))*count
                if budget>MAX_CANONICAL: raise PackError('expanded block limit')
                a=[x]*count
            elif tag=='d' and len(spec)==2 and isinstance(spec[1],list) and len(spec[1])==count and all(type(x) is int for x in spec[1]):
                a=list(itertools.accumulate(spec[1])); budget+=sum(len(j(scalar(x))) for x in a)
            elif tag=='s' and len(spec)==3 and isinstance(spec[1],list) and isinstance(spec[2],list) and len(spec[2])==count:
                d=[scalar(x) for x in spec[1]]; ids=spec[2]
                if any(type(i) is not int or not 0<=i<len(d) for i in ids): raise PackError('dictionary index')
                lengths=[len(j(x)) for x in d]; budget+=sum(lengths[i] for i in ids)
                if budget>MAX_CANONICAL: raise PackError('expanded block limit')
                a=[d[i] for i in ids]
            elif tag=='r' and len(spec)==2 and isinstance(spec[1],list) and len(spec[1])==count:
                a=[scalar(x) for x in spec[1]];budget+=sum(len(j(x)) for x in a)
            else: raise PackError('invalid column codec')
            if budget>MAX_CANONICAL: raise PackError('expanded block limit')
            cols.append(a)
        rows=tuple(zip(*cols))
    else: raise PackError('unknown codec')
    canonical=j(rows)
    if len(canonical)>MAX_CANONICAL: raise PackError('expanded block limit')
    return rows,canonical

@dataclasses.dataclass(frozen=True)
class Section:
    namespace:str; name:str; identifier:int|str; columns:tuple; sort:tuple; key_width:int
    def boundary(self,row): return row[self.sort[0]] if self.namespace=='data' else key(row[:self.key_width])
    def order(self,row): return tuple(orderkey(row[i]) for i in self.sort)
    @property
    def table(self): return 'blocks' if self.namespace=='data' else 'retrieval_blocks'
    @property
    def idcol(self): return 'section' if self.namespace=='data' else 'name'

FIELDS='ordinal,first_key,last_key,row_count,codec,raw_bytes,raw_sha256,row_sha256,payload'

class Pack:
    def __init__(self,path,cache_bytes=16*1024*1024):
        self.path=pathlib.Path(path).resolve(strict=True)
        self._cache=collections.OrderedDict();self._bytes=0;self._limit=cache_bytes;self.decoded=0
        self._c=sqlite3.connect(self.path.as_uri()+'?mode=ro',uri=True,isolation_level=None,timeout=5)
        try:
            self._c.execute('PRAGMA trusted_schema=OFF')
            self._c.execute('PRAGMA query_only=ON')
            self._c.execute('PRAGMA cache_size=-8192')
            self._c.execute('PRAGMA temp_store=MEMORY')
            self.manifest={k:json.loads(v) for k,v in self._c.execute('select key,value from manifest')}
            if self.manifest.get('format')!=FORMAT: raise PackError('unsupported pack format')
            self.retrieval_manifest={k:json.loads(v) for k,v in self._c.execute('select key,value from retrieval_manifest')}
            self.reference_manifest={k:json.loads(v) for k,v in self._c.execute('select key,value from qm_reference_manifest')}
            if self.retrieval_manifest.get('format_version')!=1 or self.reference_manifest.get('format_version')!=1: raise PackError('unsupported index/reference format')
            self.sections={}
            for sid,n,c,k,*_ in self._c.execute('select * from sections'):
                cols=tuple(json.loads(c));sort=tuple(cols.index(x) for x in json.loads(k))
                self.sections['data',n]=Section('data',n,sid,cols,sort,1)
            for n,w,c,*_ in self._c.execute('select * from retrieval_sections'):
                cols=tuple(json.loads(c));self.sections['index',n]=Section('index',n,n,cols,tuple(range(len(cols))),w)
        except BaseException:
            self._c.close();raise
    def __enter__(self): return self
    def __exit__(self,*_): self.close()
    def close(self): self._c.close();self._cache.clear();self._bytes=0
    @contextlib.contextmanager
    def snapshot(self):
        if self._c.in_transaction: yield self;return
        self._c.execute('BEGIN')
        try: yield self
        finally: self._c.rollback()
    def _blocks(self,s,where='',args=()):
        return self._c.execute(f'SELECT {FIELDS} FROM {s.table} WHERE {s.idcol}=? {where} ORDER BY ordinal',(s.identifier,*args))
    def _decode(self,s,b):
        ordinal,first,last,count,codec,size,rh,ch,payload=b
        # Payload is checked even on cache hits; prevents metadata-only cache spoof.
        cachekey=(s.namespace,s.name,rh,ch,sha(payload),count,codec,size,first,last)
        if cachekey in self._cache:
            self._cache.move_to_end(cachekey);return self._cache[cachekey][0]
        raw=inflate(payload,size,rh);rows,canonical=decode(codec,raw,count,len(s.columns))
        if sha(canonical)!=ch or s.boundary(rows[0])!=first or s.boundary(rows[-1])!=last: raise PackError('block identity/range')
        if any(s.order(a)>s.order(b) for a,b in zip(rows,rows[1:])): raise PackError('unordered block')
        # Approximate conservative Python allocation accounting, not a hard RSS cap.
        import sys
        charge=sys.getsizeof(rows)+sum(sys.getsizeof(r)+sum(sys.getsizeof(x) for x in r) for r in rows)
        self.decoded+=1
        if charge<=self._limit:
            while self._cache and self._bytes+charge>self._limit:
                _,(_,n)=self._cache.popitem(last=False);self._bytes-=n
            self._cache[cachekey]=(rows,charge);self._bytes+=charge
        return rows
    def lookup(self,name,*values,namespace='data'):
        s=self.sections[namespace,name]
        if len(values)!=s.key_width: raise PackError('wrong lookup key width')
        k=values[0] if namespace=='data' else key(values)
        with self.snapshot():
            return tuple(r for b in self._blocks(s,'AND first_key<=? AND last_key>=?',(k,k)) for r in self._decode(s,b) if (r[s.sort[0]]==k if namespace=='data' else r[:s.key_width]==values))
    def lookup_many(self,name,keys,namespace='data'):
        """Batch exact keys, load each intersecting block once, in one snapshot.
        Return immutable tuples keyed by the supplied full key tuple. No implicit
        full-section inflation for sparse requests. This is a storage API, not
        the old catalogue/category adapter.
        """
        s=self.sections[namespace,name];requested=tuple(dict.fromkeys(tuple(k) for k in keys))
        if any(len(k)!=s.key_width for k in requested):raise PackError('wrong batch key width')
        out={k:[] for k in requested}
        if not out:return {}
        def korder(v):return orderkey(v[0]) if namespace=='data' else key(v)
        sorted_keys=sorted(korder(k) for k in requested)
        with self.snapshot():
            ranges=self._c.execute(f'SELECT ordinal,first_key,last_key FROM {s.table} WHERE {s.idcol}=? ORDER BY ordinal',(s.identifier,)).fetchall()
            for ordinal,lo,hi in ranges:
                lo=orderkey(lo) if namespace=='data' else lo; hi=orderkey(hi) if namespace=='data' else hi
                idx=bisect.bisect_left(sorted_keys,lo)
                if idx==len(sorted_keys) or sorted_keys[idx]>hi:continue
                b=next(iter(self._blocks(s,'AND ordinal=?',(ordinal,))))
                for r in self._decode(s,b):
                    k=(r[s.sort[0]],) if namespace=='data' else r[:s.key_width]
                    if k in out:out[k].append(r)
        return {k:tuple(v) for k,v in out.items()}
    def one(self,name,k):
        a=self.lookup(name,k)
        if len(a)!=1: raise PackError(f'{name}: expected unique {k!r}, got {len(a)}')
        return a[0]
    def records(self,name,*values,namespace='data'):
        cols=self.sections[namespace,name].columns
        return tuple(dict(zip(cols,r)) for r in self.lookup(name,*values,namespace=namespace))
    def value(self,k):
        if k is None:return None
        with self.snapshot():
            x=self.one('value_pool',k)[1]
            if x=='' and self.lookup('nested_values',k):
                a=self.one('nested_values',k);x=''.join(self.one('nested_chunks',r[2])[1] for r in self.lookup('nested_parts',k))
                if len(x.encode())!=a[2] or sha(x.encode())!=a[1]: raise PackError('nested value integrity')
            return x
    def document(self,k):
        with self.snapshot():
            h=self.one('native_row_headers',k);fb=self.lookup('native_document_fallback',k)
            txt=None if not h[5] else self.value(fb[0][1]) if fb else '{'+','.join(p[2]+':'+self.value(p[3]) for p in self.lookup('native_document_parts',k))+'}'
            return (*h[:5],txt,h[6])
    def facts(self,k):
        with self.snapshot():
            f=self.one('native_fact_values',k);return (f[0],*(self.one('symbols',v)[1] for v in f[1:7]),self.value(f[7]))
    def configs(self,k):
        with self.snapshot():
            return tuple((r[1],self.value(r[2]),r[3],r[4],self.value(r[5]),self.value(r[6]),r[7]) for r in self.lookup('data_config_records',k))
    def fit(self,k):
        with self.snapshot():
            a=self.lookup('fit_vehicle_profiles',k)
            return tuple((k,*r[2:]) for r in self.lookup('fit_profile_entries',a[0][1])) if a else ()
    def native_records(self,category,identity):
        # Identity is the exact captured string, not an assumed compact ID for every category.
        with self.snapshot():
            return tuple(self.document(r[2]) for r in self.lookup('native_catalogue',str(category),str(identity),namespace='index'))
    def reference(self,name):
        row=self._c.execute('select category,status,scope,source_json,raw_bytes,sha256,payload from qm_reference_rules where rule_key=?',(name,)).fetchone()
        if not row:return None
        category,status,scope,source,size,digest,payload=row
        return {'key':name,'category':category,'status':status,'scope':scope,'source':json.loads(source),'value':json.loads(inflate(payload,size,digest,1048576))}
    def integrity(self,namespace,name):
        s=self.sections[namespace,name];h=hashlib.sha256();num=0;prev=None
        with self.snapshot():
            for i,b in enumerate(self._blocks(s)):
                if b[0]!=i:raise PackError('noncontiguous blocks')
                rows=self._decode(s,b);start=s.order(rows[0])
                if prev is not None and prev>start:raise PackError('cross-block order')
                prev=s.order(rows[-1]);h.update(j(rows));num+=len(rows)
            table,col=('sections','id') if namespace=='data' else ('retrieval_sections','name')
            expected=self._c.execute(f'SELECT row_count,sha256 FROM {table} WHERE {col}=?',(s.identifier,)).fetchone()
            if (num,h.hexdigest())!=expected:raise PackError('section integrity')
        return num,h.hexdigest()


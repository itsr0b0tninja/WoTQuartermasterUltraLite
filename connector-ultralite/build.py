# CPython 2.7 build; no game files are required.
from __future__ import print_function
import imp,json,os,py_compile,shutil,sys,tempfile,types,zipfile

ROOT=os.path.dirname(os.path.abspath(__file__))
SOURCE='mod_wot_quartermaster_ultralite_connector.py'
MEMBER='res/scripts/client/gui/mods/'+SOURCE+'c'

def main():
    assert sys.version_info[:2]==(2,7) and imp.get_magic()==b'\x03\xf3\r\n'
    metadata=json.load(open(os.path.join(ROOT,'component.json')))
    version=metadata['version']
    temp=tempfile.mkdtemp()
    try:
        src=os.path.join(temp,SOURCE)
        shutil.copyfile(os.path.join(ROOT,SOURCE),src)
        os.utime(src,(1767225600,1767225600))
        pyc=src+'c'
        py_compile.compile(src,pyc,dfile=SOURCE,doraise=True)
        raw=open(pyc,'rb').read()
        assert raw[:4]==imp.get_magic()
        sys.modules['BigWorld']=types.ModuleType('BigWorld')
        mod=imp.load_compiled('ultralite_compiled',pyc)
        assert mod.VERSION==version
        assert not mod._connector.active
        mod.fini()
        name='wot_quartermaster_ultralite_connector-'+version+'.wotmod'
        path=os.path.join(ROOT,name)
        info=zipfile.ZipInfo(MEMBER,(2026,1,1,0,0,0))
        info.compress_type=zipfile.ZIP_STORED
        info.external_attr=0o100644<<16
        with zipfile.ZipFile(path,'w') as z:z.writestr(info,raw)
        with zipfile.ZipFile(path) as z:
            assert z.namelist()==[MEMBER] and z.testzip() is None and z.read(MEMBER)==raw
        print('CPython 2.7 compile, import and package checks passed: '+name)
    finally:shutil.rmtree(temp)

if __name__=='__main__':main()

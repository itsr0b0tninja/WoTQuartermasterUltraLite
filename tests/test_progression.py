import os,tempfile,unittest
from pathlib import Path
from src.core.progression import ResearchGraph,RouteEvidence,Ledger,ProgressionService,write_checklist
from src.core.foundation import DEFAULTS
from src.core.reference import ReferenceDatabase,read_json
from src.core.compatibility import CompatibilityCache
from src.core.database import Database
from src.core.configuration import SetupService
from src.core.suitability import Suitability

def state_for(target,unlocks,xp,roots=(),free=0,quotes=None):
    data={'research':{'unlocked_item_ids':unlocks,'initial_unlocks':list(roots)},'ownership':{'inventory_ids':[]},
          'combat_xp':{str(k):v for k,v in xp.items()},'depot':{k:{} for k in ('SHELL','EQUIPMENT','OPTIONALDEVICE','GUN','TURRET','CHASSIS','ENGINE','RADIO','FUEL_TANK')},
          'resources':{'credits':10000000,'free_xp':free}}
    if quotes:data['priority_configuration']=quotes
    s={'live':True,'progression':{'target':{'tank_id':target,'name':'Target','subrole':'Active Scout'}},'sections':{k:{'data':v,'synced_at':1} for k,v in data.items()}}
    s['sections']['sync_quality']={'data':{'game_version':'2.4.2.2','heartbeat_at':1,'resource_at':1,'resource_fields':['credits','free_xp'],'sections':{k:{'status':'ok','sampled_at':1} for k in data}}}
    return s

class ProgressionTests(unittest.TestCase):
    def test_ledger_and_partial(self):
        s=state_for(2,[1],{1:100},free=35);e=RouteEvidence(s,'2.4.2.2')
        l=Ledger(e,{**DEFAULTS,'free_xp_enabled':True,'free_xp_buffer':10})
        self.assertEqual(l.allocate(1,70,set()),(70,0,0))
        self.assertEqual(l.allocate(1,60,set()),(30,25,5))
        self.assertEqual(l.allocate(1,10,set()),(0,0,10))
        self.assertEqual(l.allocate(2,15,set()),(0,0,15))
        s['sections']['sync_quality']['data']['sections']['combat_xp']['status']='partial'
        s['sections']['combat_xp']['data']={}
        self.assertEqual(Ledger(RouteEvidence(s,'2.4.2.2'),DEFAULTS).allocate(1,70,set()),(None,0,None))
    def test_blueprint_exact_edge_only(self):
        q={'1':{'tank_id':1,'inventory_id':None,'research_quotes':[{'target_id':2,'xp_raw':100,'prerequisite_ids':[3],'blueprint_adjusted_xp':50}]}}
        e=RouteEvidence(state_for(2,[1],{},quotes=q),'2.4.2.2')
        edge={'source':1,'target':2,'xp':100,'requires':[3]}
        self.assertEqual(e.adjusted(edge),50)
        self.assertEqual(e.adjusted({**edge,'requires':[4]}),100)
    def test_graph_prerequisites_and_no_missing_edges(self):
        v=[{'id':i,'researchable':True,'class':'mediumTank'} for i in (1,2,3)]
        def edge(t,x,r):return {'target':t,'xp':x,'requires':r,'status':'observed_tuple'}
        d={1:{'automatic_defaults':{'status':'stock_default_rule_applied_extra_fake_turrets_not_observed','ids':[11]},'research_edges':[edge(12,10,[11]),edge(2,30,[12])]},2:{'research_edges':[edge(3,40,[21])]}}
        g=ResearchGraph(v,d)
        self.assertIsNone(g.solve(3,{1})[0])
        self.assertEqual([e['target'] for e in g.solve(2,{1})[0]],[12,2])
        self.assertEqual([e['target'] for e in g.solve(2,{1,12})[0]],[2])
    def test_export(self):
        with tempfile.TemporaryDirectory() as d:
            path=write_checklist(d,'eu-'+('a'*24),{'tank_id':2,'name':'Tank','subrole':'Scout'},['First','Second'])
            self.assertIn('1. First\n2. Second',path.read_text())

@unittest.skipUnless(os.environ.get('ULTRALITE_TEST_MANIFEST'),'Official fixture not supplied')
class OfficialRouteTests(unittest.TestCase):
    def test_every_researchable_tank_and_lhmtv_route(self):
        with tempfile.TemporaryDirectory() as d:
            manifest=Path(os.environ['ULTRALITE_TEST_MANIFEST']);m=read_json(manifest)
            ref=ReferenceDatabase(d);ref.install_local(manifest.parent/m['name'],m)
            cache=CompatibilityCache(Database(d),ref);cache.ensure()
            scorer=Suitability(cache);service=ProgressionService(cache,scorer,SetupService(cache,scorer))
            g=service.reference();roots={v['id'] for v in g.vehicles.values() if v['tier']==1}
            conditional=0
            for tid in g.vehicles:
                rows,limited=g.solve(tid,roots);self.assertIsNotNone(rows,tid)
                done=g.grant(roots)
                for row in rows:
                    self.assertIn(row['source'],done);self.assertTrue(set(row['requires'])<=done)
                    done=g.grant(done|{row['target']})
                self.assertIn(tid,done)
                conditional+=any(r['status']=='conditional_lobby_turret' for r in rows)
            self.assertEqual((len(g.vehicles),len(roots),conditional),(429,11,13))
            s=state_for(58961,[59473],{59473:210000},roots)
            s['sections']['sync_quality']['data']['game_version']=m['game_version']
            r=service.calculate(s,{**DEFAULTS,'spending':'Minimal'})
            self.assertEqual(r['remaining_xp'],300500)
            self.assertEqual([x['item_id'] for x in r['steps'] if x['kind']=='research'],[32339,523604,58705,24660,58961])
            self.assertFalse(any(x['kind'] in ('purchase_module','mount_module') for x in r['steps']))
            self.assertEqual(sum(x.get('combat_xp',0) for x in r['steps']),203100)
            p=next(x for x in r['steps'] if x['kind']=='purchase_tank')
            self.assertEqual(p['credit_cost'],3529800);self.assertEqual(p['wallet_buffer'],649000)

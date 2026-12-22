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
    def test_effective_policy_all_tiers(self):
        from src.core.progression import effective_policy
        for tier in range(1,12):
            for policy in ("Minimal","Optimal","Full"):
                settings={**DEFAULTS,"spending":policy}
                self.assertEqual(effective_policy(settings,tier),"Minimal" if tier<=5 else policy)
                self.assertEqual(effective_policy(settings,tier,True),"Available")

    def test_creation_target_only_and_minimum(self):
        q={'1':{'tank_id':1,'inventory_id':None,'research_quotes':[{'target_id':2,'xp_raw':100,'prerequisite_ids':[3],'blueprint_adjusted_xp':90,'creation':[
            {'fragments':1,'xp':70,'universal':6,'national':{'1':2}},
            {'fragments':2,'xp':50,'universal':12,'national':{'1':4}}]}]}}
        e=RouteEvidence(state_for(2,[1],{},quotes=q),'2.4.2.2')
        edge={'source':1,'target':2,'xp':100,'requires':[3]}
        self.assertIsNone(e.creation(edge,4,0))
        self.assertIsNone(e.creation(edge,2,90))
        self.assertIsNone(e.creation(edge,2,None))
        self.assertEqual(e.creation(edge,2,75)['fragments'],1)
        self.assertEqual(e.creation(edge,2,20)['fragments'],2)
        self.assertIsNone(e.creation({**edge,'requires':[99]},2,0))

    def test_demount_joint_budget_and_precious_scope(self):
        from src.core.affordability import evaluate
        s=state_for(2,[2],{})
        def add(k,v):
            s['sections'][k]={'data':v,'synced_at':1}
            s['sections']['sync_quality']['data']['sections'][k]={'status':'ok','sampled_at':1}
        add('other_resources',{'demount_kits':{'1':1}})
        e=RouteEvidence(s,'2.4.2.2')
        def item(i,slot):
            return {'id':i,'category':'equipment','count':1,'name':str(i),'base':{'credits':100},'shop':True,
                'remove_for_slot':{'id':i+10,'tank_id':2,'slot':slot,'name':'Tank','free':False,'kit':True,'cost':{'gold':10}}}
        rows=[item(10,0),item(20,1)]
        r=evaluate(rows,e,DEFAULTS,{'credits':1000},precious=True)
        self.assertFalse(r['affordable']);self.assertEqual(r['demount_kits'],1)
        r=evaluate(rows[:1],e,DEFAULTS,{'credits':1000},precious=False)
        self.assertFalse(r['affordable']);self.assertEqual(r['demount_kits'],0)
        r=evaluate(rows[:1],e,DEFAULTS,{'credits':1000},precious=True)
        self.assertTrue(r['affordable']);self.assertEqual(r['demount_kits'],1)
        moved={'id':30,'category':'equipment','count':1,'name':'Owned equipment','base':None,'shop':False,'transfer_sources':[{'id':30,'tank_id':3,'slot':0,'name':'Other','free':False,'kit':True,'cost':{'gold':10}}]}
        r=evaluate([moved],e,DEFAULTS,{'credits':0},precious=True)
        self.assertTrue(r['affordable']);self.assertEqual(r['rows'][0]['purchase'],0)
        self.assertEqual(r['rows'][0]['transfer']['tank_id'],3)
        self.assertFalse(evaluate([moved],e,DEFAULTS,{'credits':0},precious=False)['affordable'])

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
            from src.core.suitability import signature
            for tid in roots:
                items,reserve=service.supplies(tid,signature(g.compat[tid]['automatic_defaults']['stock']),RouteEvidence({},m['game_version']),DEFAULTS,None)
                self.assertIsNotNone(reserve,(tid,items))
                self.assertTrue(all(i['category']=='ammunition' for i in items))
            items,reserve=service.supplies(6993,signature(g.compat[6993]['automatic_defaults']['stock']),RouteEvidence({},m['game_version']),DEFAULTS,None)
            self.assertEqual(reserve,515000)
            s=state_for(58961,[59473],{59473:210000},roots)
            s['sections']['sync_quality']['data']['game_version']=m['game_version']
            r=service.calculate(s,{**DEFAULTS,'spending':'Minimal'})
            self.assertEqual(r['remaining_xp'],300500)
            self.assertEqual([x['item_id'] for x in r['steps'] if x['kind']=='research'],[32339,523604,58705,24660,58961])
            self.assertFalse(any(x['kind'] in ('purchase_module','mount_module') for x in r['steps']))
            self.assertEqual(sum(x.get('combat_xp',0) for x in r['steps']),203100)
            p=next(x for x in r['steps'] if x['kind']=='purchase_tank')
            self.assertEqual(p['credit_cost'],3529800);self.assertEqual(p['wallet_buffer'],649000)
            import copy
            empirical=copy.deepcopy(s)
            empirical['progression']['target']={"tank_id":58961,"name":"Manticore","vehicle_class":"Light Tank","role":"Scout","role_tag":"role_LT_scout","role_status":"verified"}
            empirical_route=service.calculate(empirical,{**DEFAULTS,'spending':'Minimal'})
            self.assertEqual([x['item_id'] for x in empirical_route['steps'] if x['kind']=='research'],[32339,523604,58705,24660,58961])
            self.assertNotIn("subrole",empirical['progression']['target'])
            progressed=copy.deepcopy(s)
            progressed['sections']['research']['data']['unlocked_item_ids'] += [32339,523604,58705]
            progressed['sections']['combat_xp']['data']['59473']=6900
            updated=service.calculate(progressed,{**DEFAULTS,'spending':'Minimal'})
            self.assertFalse(any(x.get('item_id') in (32339,523604,58705) for x in updated['steps'] if x['kind']=='research'))
            self.assertTrue(any(x.get('item_id')==58961 for x in updated['steps']))
            # Full/Optimal future intermediate route forecasts use actual
            # compatible module and equipment records. No redundant LHMTV purchase.
            for policy in ('Optimal','Full'):
                route=service.calculate(s,{**DEFAULTS,'spending':policy})
                self.assertTrue(any(x['tank_id']==58705 and x.get('forecast') for x in route['steps']))
                self.assertFalse(any(x['tank_id']==59473 and x['kind'] in ('purchase_module','mount_module') for x in route['steps']))
                self.assertFalse(any(x.get('demount_kits') for x in route['steps']))
                self.assertEqual(len([x['item_id'] for x in route['steps'] if x['kind']=='research']),len(set(x['item_id'] for x in route['steps'] if x['kind']=='research')))
            # Fully owned Manticore, zero credits, no gear/supplies, verified
            # assigned crew: complete with a checklist rather than block forever.
            from src.core.progression import mounted_signature
            from src.core.configuration import MODULES
            st=state_for(58961,[58961],{},roots)
            st['sections']['sync_quality']['data']['game_version']=m['game_version']
            st['sections']['resources']['data']['credits']=0
            def add(k,v):
                st['sections'][k]={'data':v,'synced_at':1}
                st['sections']['sync_quality']['data']['sections'][k]={'status':'ok','sampled_at':1}
            sig=service.reference().compat[58961]['automatic_defaults']['stock']
            from src.core.suitability import signature
            modules={k:{'id':i} for (k,_),i in zip(MODULES,signature(sig))}
            seats=service.setup.crew.ref.layout(58961)
            crew={str(100+i):{'invID':100+i,'fullUserName':'Crew '+str(i),'nationID':5,'role':seat['role'],'isDismissed':False,'isInTank':True,'vehicleInvID':7,'vehicleSlotIdx':i,'native_vehicle_id':58961,'roleLevel':100,'skills':[]} for i,seat in enumerate(seats)}
            add('ownership',{'inventory_ids':[7]})
            add('priority_configuration',{'58961':{'tank_id':58961,'inventory_id':7,'modules':modules,'equipment':[None]*3,'ammunition':[],'consumables':[],'crew_slots':[{'slot':i,'crew_id':100+i} for i in range(len(seats))]}})
            add('crew',{'members':crew});add('priority_crew',{'members':crew,'roster_ids':[100+i for i in range(len(seats))]})
            from src.core.progress import ProgressAdvice
            st['progression']['route']=[{'tank_id':58961,'kind':'research','wallet_buffer':650000,'credit_cost':0}]
            advice=ProgressAdvice(service)
            first=advice.calculate(st,DEFAULTS)
            self.assertIn(first['status'],('live','partial'))
            self.assertTrue(any(a['kind']=='ammunition' for a in first['recommendations']))
            actual=st['sections']['priority_configuration']['data']['58961']
            supplies,_=service.supplies(58961,mounted_signature(actual),RouteEvidence(st,m['game_version']),DEFAULTS,None)
            actual['ammunition']=[{'id':i['id'],'count':i['count']} for i in supplies if i['category']=='ammunition']
            actual['consumables']=[{'id':i['id']} for i in supplies if i['category']=='consumables']
            self.assertFalse(advice.calculate(st,DEFAULTS)['recommendations'])
            # Verified named native perk eligibility, then selection/readback.
            member=crew['100']
            member.update(maxSkillsCount=6,newSkillsCount=[1,100],newFreeSkillsCount=0,selectedFreeSkillsCount=0)
            plan=service.setup.crew.plan(58961,'Passive Scout',st,DEFAULTS,target=58961,progression=True)
            choices=[a for a in plan['advice'] if a['kind']=='perk' and a['crew_id']==100]
            self.assertTrue(choices)
            self.assertTrue(any(a['kind']=='perk' and 'Crew 0' in a['text'] for a in advice.calculate(st,DEFAULTS,choices)['recommendations']))
            member['skills']=[{'name':choices[0]['perk'],'level':100}]
            member['newSkillsCount']=[0,0]
            plan=service.setup.crew.plan(58961,'Passive Scout',st,DEFAULTS,target=58961,progression=True)
            self.assertFalse(any(a['kind']=='perk' and a['crew_id']==100 for a in plan['advice']))
            # Restore the original zero-funds completion setup.
            actual['ammunition']=[];actual['consumables']=[]
            result=service.calculate(st,DEFAULTS)
            self.assertEqual(result['status'],'completed',result)
            self.assertTrue(result['checklist']);self.assertFalse(result['steps'])

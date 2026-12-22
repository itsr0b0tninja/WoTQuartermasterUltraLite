"""Account-aware, advisory research route. Topological search adapted from
Quartermaster Full research.py plans_for (read-only reference); all graph
definitions come from the verified shared pack via the compatibility cache.
"""
from collections import defaultdict,Counter
from pathlib import Path
import os,tempfile

from .affordability import AccountEvidence,count,money,installed_quantities,loadout_buffer,spending_limits,evaluate,item_quote
from .crew import training_budget
from .configuration import MODULES,SetupReference,consumable_sets,role_weights,fitting_sets,no_fit_slots
from .suitability import signature
from .playstyles import DEFAULT_PROFILES,key,digest

LIMIT=16
def obj(v):return v if isinstance(v,dict) else {}
def seq(v):return v if isinstance(v,list) else []
def ids(v):return {x for x in seq(v) if type(x) is int and x>0}

class ResearchGraph:
    def __init__(self,vehicles,compat):
        self.vehicles={v['id']:v for v in vehicles if v['researchable']}
        all_ids={v["id"] for v in vehicles}
        self.compat=compat;self.incoming=defaultdict(list);self.modules={};self.defaults={}
        for tank,c in compat.items():
            if tank not in self.vehicles:continue
            d=obj(c.get('automatic_defaults'))
            if d.get('status')=='stock_default_rule_applied_extra_fake_turrets_not_observed':
                self.defaults[tank]=ids(d.get('ids'))
            for m in c.get('modules',[]):self.modules[m['module_id']]=m['category']
            for e in c.get('research_edges',[]):
                if e['target'] in self.vehicles or e['target'] not in all_ids:
                    if e['status']=='observed_tuple' and count(e['xp']) is not None:
                        self.incoming[e['target']].append({**e,'source':tank})
        # Extra lobby turrets: the pack explicitly does not observe their
        # automatic unlock. Match the exact turret/gun context, never invent
        # a purchase or declare the missing prerequisite already unlocked.
        for tank,c in compat.items():
            if tank not in self.vehicles or self.vehicles[tank]['class']!='SPG':continue
            if obj(c.get('automatic_defaults')).get('status')!='stock_default_rule_applied_extra_fake_turrets_not_observed':continue
            modules=c.get('modules',[])
            required={i for edge in c.get('research_edges',[]) for i in edge['requires']}
            for m in modules:
                i=m['module_id']
                if m['category']!='turrets' or i not in required or i in self.defaults.get(tank,()) or self.incoming[i]:continue
                guns={g['module_id'] for g in modules if g['category']=='guns' and g['context'].startswith(m['context']+'/guns/') and (g['module_id'] in self.defaults.get(tank,()) or any(x['source']==tank for x in self.incoming[g['module_id']]))}
                if len(guns)==1:self.incoming[i].append({'target':i,'source':tank,'xp':0,'requires':list(guns),'status':'conditional_lobby_turret'})
    def grant(self,unlocked):
        done=set(unlocked)
        for t in unlocked:done.update(self.defaults.get(t,()))
        return done
    def solve(self,target,unlocked,*,cost=lambda e:e['xp'],only_source=None,xp=None,free=0,owned=()):
        """Exact prerequisites and global unlocks; bounded 16 alternatives.
        Search never invents a missing edge; account-adjusted XP ranks alternatives.
        """
        unlocked=self.grant(unlocked);work=0;limited=False;xp=xp or {};owned=set(owned)
        def granted(p):return self.grant({e['target'] for e in p})
        def metric(p):
            costs=Counter()
            for e in p:costs[e['source']]+=cost(e)
            remaining=sum(max(0,n-(xp.get(t) or 0)) for t,n in costs.items())
            purchases=sum(t not in owned and n>(xp.get(t) or 0) for t,n in costs.items())
            return (max(0,remaining-free),purchases,sum(costs.values()),len(p))
        def trim(options):
            nonlocal limited
            unique={}
            for p in options:
                k=tuple((e['source'],e['target'],e['xp'],tuple(e['requires'])) for e in p)
                unique.setdefault(k,p)
            rows=sorted(unique.values(),key=metric)
            if len(rows)>LIMIT:limited=True
            return rows[:LIMIT]
        def solve(t,done,trail):
            nonlocal work,limited
            work+=1
            if work>20000 or len(trail)>80:limited=True;return []
            if t in done:return [()]
            if t in trail:return []
            options=[]
            for e in sorted(self.incoming[t],key=lambda r:(cost(r),r['source'])):
                if only_source is not None and e['source']!=only_source:continue
                current=[()]
                for req in list(dict.fromkeys([e['source']]+e['requires'])):
                    next_rows=[]
                    for partial in current:
                        for extra in solve(req,done|granted(partial),trail|{t}):next_rows.append(partial+extra)
                    current=trim(next_rows)
                    if not current:break
                options.extend(p+(e,) for p in current)
            return trim(options)
        rows=solve(target,unlocked,set())
        return (list(rows[0]) if rows else None),limited

class RouteEvidence(AccountEvidence):
    def __init__(self,state,patch):
        super().__init__(state,patch)
        u=obj(self.section('research'))
        self.unlock_known=isinstance(u.get('unlocked_item_ids'),list) and isinstance(u.get('initial_unlocks'),list)
        self.unlocked_ids=set().union(*(ids(u.get(k)) for k in ('unlocked_item_ids','initial_unlocks','unlocked_vehicle_ids','unlocked_module_ids')))
        membership=obj(self.section('ownership')).get('inventory_ids')
        self.membership=set(membership) if isinstance(membership,list) else None
        self.owned={};self.negative=set();self.rows={}
        general=obj(self.section('configuration'));garage=obj(self.section('garage'))
        for row in seq(garage.get('rows'))+seq(general.get('rows')):
            if self.membership is not None and row.get('inventory_id') in self.membership and row.get('tank_id'):
                t=row['tank_id'];self.owned[t]=row['inventory_id'];self.rows[t]=row
        for k,row in obj(self.section('priority_configuration')).items():
            if not isinstance(row,dict) or str(row.get('tank_id'))!=k:continue
            t=row['tank_id']
            if row.get('inventory_id') is None:
                self.negative.add(t);self.owned.pop(t,None);self.rows[t]=row
            elif self.membership is not None and row['inventory_id'] in self.membership:
                self.owned[t]=row['inventory_id'];self.rows[t]=row
        self.ownership_known=self.membership is not None and set(self.owned.values())==self.membership
        self.unlocked_ids.update(self.owned)
        for t in self.owned:
            self.unlocked_ids.update(int(i) for d in installed_quantities(self.rows[t]).values() for i in d if i in {x.get('id') for x in obj(self.rows[t].get('modules')).values() if isinstance(x,dict)})
        xx=self.section('combat_xp');self.xp_known=isinstance(xx,dict) and obj(obj(self.quality.get('sections')).get('combat_xp')).get('status')=='ok';self.xp={int(k):v for k,v in obj(xx).items() if k.isdigit() and count(v) is not None}
        for t in self.owned:
            if t not in self.xp and count(self.rows[t].get('xp')) is not None:self.xp[t]=self.rows[t]['xp']
    def owns(self,t):
        return True if t in self.owned else False if t in self.negative or self.ownership_known else None
    def vehicle(self,t):
        if t in self.rows:return self.rows[t]
        return {'tank_id':t,'inventory_id':None} if self.owns(t) is False else None
    def unlocked(self,i):
        return True if i in self.unlocked_ids else False if self.unlock_known else None
    def adjusted(self,edge):
        # Full connector's native calculateCost(xp, discount), bound to exact
        # source/raw edge. Applied discounts are recognized on every vehicle;
        # no speculative new fragments or discount rounding.
        q=obj(self.rows.get(edge['source'])).get('research_quotes')
        for r in seq(q):
            if (r.get('target_id')==edge['target'] and r.get('xp_raw')==edge['xp']
                    and set(seq(r.get('prerequisite_ids')))==set(edge['requires'])):
                n=count(r.get('blueprint_adjusted_xp'))
                if n is not None and n<=edge['xp']:return n
        return edge['xp']

    def creation(self,edge,target,available_xp):
        """Only create for the final target, only where applied discount still
        leaves a shortfall. Prefer a minimum usable cumulative native quote.
        """
        if edge['target']!=target or available_xp is None or self.adjusted(edge)<=available_xp:return None
        for q in seq(obj(self.rows.get(edge['source'])).get('research_quotes')):
            if q.get('target_id')!=target or q.get('xp_raw')!=edge['xp'] or set(seq(q.get('prerequisite_ids')))!=set(edge['requires']):continue
            options=[c for c in seq(q.get('creation')) if count(c.get('xp')) is not None and c['xp']<self.adjusted(edge)]
            if options:return next((c for c in options if c['xp']<=available_xp),options[-1])
        return None


class Ledger:
    """Forecast consumes common depot stock and XP once; no future earnings
    treated as current money. Credits in future steps are estimates, not promises."""
    def __init__(self,e,settings):
        self.e=e;self.settings=settings;self.xp=dict(e.xp);self.stock={}
        r=e.resources();self.free=max(0,r['free_xp']-settings['free_xp_buffer']) if settings['free_xp_enabled'] and 'free_xp' in r else 0
    def allocate(self,source,cost,unlocked):
        known=source in self.xp or source not in self.e.unlocked_ids or self.e.xp_known
        combat=min(cost,self.xp.get(source,0)) if known else None
        if combat is None:return None,0,None
        self.xp[source]=max(0,self.xp.get(source,0)-combat)
        free=min(cost-combat,self.free);self.free-=free
        return combat,free,cost-combat-free
    def take(self,item,quantity):
        k=(item['category'],item['id'])
        if k not in self.stock:self.stock[k]=self.e.depot(*k)
        n=min(quantity,self.stock[k] or 0)
        if self.stock[k] is not None:self.stock[k]-=n
        return n,self.stock[k] is not None

def step(tank,kind,title,*,item=None,cost=None,xp=0,buffer=None,source=None,mandatory=True,**extra):
    return {'tank_id':tank['id'],'tank_name':tank['name'],'kind':kind,'description':title,'item_id':item,
            'cost':cost,'xp_cost':xp,'credit_cost':cost.get('credits',0) if isinstance(cost,dict) else None,
            'wallet_buffer':buffer,'crew_source_tank_id':source or tank['id'],'mandatory':mandatory,**extra}

def effective_policy(settings,tier,final=False):
    return 'Available' if final else 'Minimal' if tier<=5 else settings['spending']

def mounted_signature(row):
    m=obj(obj(row).get('modules'))
    a=tuple(obj(m.get(k)).get('id') for k,_ in MODULES)
    return a if all(type(i) is int and i>0 for i in a) else None

def as_modules(sig):
    return {'chassis':sig[0],'engine':sig[1],'radio':sig[2],'fuelTank':sig[3],'turrets':[[sig[4],sig[5]]]}

class ProgressionService:
    def __init__(self,cache,scorer,setup):
        self.cache=cache;self.scorer=scorer;self.setup=setup;self.ref=SetupReference(cache)
        self.identity=None;self.graph=None;self.role_token=None;self.roles={}
    def reference(self):
        g=self.cache.identity()
        if self.identity!=g:
            vehicles=self.cache.vehicles();compat={v['id']:self.cache.get('compatibility',v['id']) or {} for v in vehicles if v['researchable']}
            self.graph=ResearchGraph(vehicles,compat);self.identity=g;self.roles={};self.role_token=None
        return self.graph
    def optimal(self,tank,mode="Upgraded"):
        # Calculate every profile once per generation/weights, not once per tank.
        token=(self.identity,mode,tuple(digest(self.scorer.profiles.get(k)) for k in DEFAULT_PROFILES))
        if self.role_token!=token:
            self.roles={}
            for k in DEFAULT_PROFILES:
                for r in self.scorer.all_scores(k,mode):
                    old=self.roles.get(r['id'])
                    if old is None or (r['score'],r['coverage'])>(old['score'],old['coverage']):self.roles[r['id']]=r
            self.role_token=token
        return self.roles.get(tank)
    def item(self,i,graph):
        if i in graph.vehicles:
            v=graph.vehicles[i];return {'id':i,'name':v['name'],'category':'vehicle','base':v['base_buy'],'count':1}
        cat=graph.modules.get(i)
        native=next(((k,n) for k,n in MODULES if n==cat or n+'s'==cat),None)
        return self.ref.item(*native,i) if native else {'id':i,'name':'Item '+str(i),'category':'unknown','base':None,'count':1}
    def supplies(self,tank,sig,e,settings,profile):
        """Minimal battle preparation: documented default ammo, cheapest
        compatible ordinary repair/medical/fire supplies; prefer installed
        compatible consumables and full compatible ammo when already loaded."""
        if not sig:return [],None
        c,native,entries=self.ref.context(tank);cat=self.ref.catalogue()
        row=e.vehicle(tank)
        ammo=self.ref.ammunition(native,as_modules(sig),None,actual_capacity=obj(row).get('ammo_capacity') if mounted_signature(row)==sig else None)
        if not ammo:return [],None
        shells=next((rows for _,rows in ammo if rows),[])
        row=e.vehicle(tank);actual=installed_quantities(row)
        if mounted_signature(row)==sig and isinstance(obj(row).get('ammunition'),list):
            current=actual.get('ammunition',{})
            context=next((g for group in native.get('turret_groups',[]) for t in group if obj(t.get('turret')).get('compactDescr',{}).get('value')==sig[4] for g in t.get('guns',[]) if obj(g.get('compactDescr')).get('value')==sig[5]),None)
            legal={s['shell_id'] for s in obj(context).get('shots',[]) if 'shell_id' in s}
            if current and set(current)<=legal and sum(current.values())==sum(x['count'] for x in shells):
                shells=[{**self.ref.item('ammunition','ammunition',i),'count':n} for i,n in current.items() if n>0]
        ordinary=[i for i in cat['items']['consumables'] if i['internal'] in ('smallRepairkit','smallMedkit','handExtinguishers','largeRepairkit','largeMedkit','autoExtinguishers')]
        sets=consumable_sets(ordinary,entries)
        # A missing slot observation must not be mistaken for a zero-cost loadout.
        if not sets:
            if no_fit_slots(self.cache.get('vehicle',tank),c,native,entries):return shells,loadout_buffer(settings,e,shells)[0]
            return shells,None
        def rank(r):
            return (0 if any('repairkit' in i['tags'] for i in r[1]) else 1,sum(i['id'] not in actual.get('consumables',{}) for i in r[1]),sum((money(i['base']) or {}).get('credits',10**9) for i in r[1]),0 if any(i['internal']=='smallRepairkit' for i in r[1]) else 1)
        cons=min(sets,key=rank)[1]
        items=shells+cons
        return items,loadout_buffer(settings,e,items)[0]
    def preparation(self,tank,items,buffer,e,ledger,*,future=False,source=None):
        rows=[];held=installed_quantities(e.vehicle(tank['id'])) if not future else {}
        for i in items:
            n=max(0,i['count']-held.get(i['category'],{}).get(i['id'],0))
            if not n:continue
            stock,known=ledger.take(i,n);buy=n-stock
            quote,quality=item_quote(e,i)
            price={k:v*buy for k,v in quote.items()} if buy and quote else {} if not buy else None
            # Separate purchase from fitting/loading. The next verified snapshot
            # removes each action as soon as that action is actually complete.
            if buy:
                rows.append(step(tank,'buy_supply','Acquire '+i['name']+' ×'+str(buy),item=i['id'],cost=price,buffer=buffer,source=source,quantity=buy,category=i['category'],quality=quality,stock_known=known))
            rows.append(step(tank,'load' if i['category']=='ammunition' else 'mount','Load '+i['name']+' ×'+str(i['count']) if i['category']=='ammunition' else 'Mount '+i['name'],item=i['id'],cost={},buffer=buffer,source=source,quantity=i['count'],category=i['category']))
        return rows
    def calculate(self,state,settings):
        progress=state.get('progression') or {};target=progress.get('target') or {}
        graph=self.reference();tid=target.get('tank_id')
        if tid not in graph.vehicles:raise ValueError('Target not in verified research catalogue')
        mode=target.get('mode','Upgraded')
        if mode not in ('Fully Configured','Upgraded'):raise ValueError('Invalid target calculation mode')
        dest=graph.vehicles[tid];e=RouteEvidence(state,self.cache.reference.active['game_version']);ledger=Ledger(e,settings)
        def blocked(reason,tank=dest):return {'status':'awaiting_sync','steps':[step(tank,'verify',reason,cost=None)],'notes':[reason],'checklist':[],'limited':False}
        if not e.unlock_known:return blocked('Synchronise verified research and initial unlocks')
        done=graph.grant(e.unlocked_ids)
        def forecast_cost(edge):
            c=e.creation(edge,tid,0)
            return c['xp'] if c else e.adjusted(edge)
        edges,limited=graph.solve(tid,done,cost=forecast_cost,xp=e.xp,free=ledger.free,owned=e.owned)
        if edges is None:return blocked('No complete recorded research route from known unlocks')
        route=[];notes=[];future_owned=set(e.owned);planned=set(done);prepared=set();optimized=set();buffers={};roles={};planned_signatures={};crew_sources={}
        def role_for(t):
            if t not in roles:
                # 02A saves factual official roles only. Until preparation is
                # replaced, reuse the existing legacy setup selection internally;
                # do not persist a fabricated custom role on an empirical target.
                if t==tid and target.get('subrole'):roles[t]=target['subrole']
                else:
                    r=self.optimal(t,mode);roles[t]=r['subrole'] if r else None
            return roles[t]
        def profile_for(t):
            r=role_for(t);return self.scorer.profiles.get(key(r)) if r else None
        def default_sig(t):
            return signature(obj(graph.compat[t].get('automatic_defaults')).get('stock'))
        def sig_for(t):return planned_signatures.get(t) or mounted_signature(e.vehicle(t)) or default_sig(t)
        def basic(t,sig=None):
            if sig is None and t in buffers:return buffers[t]
            result=self.supplies(t,sig or sig_for(t),e,settings,profile_for(t))
            if sig is None:buffers[t]=result
            return result
        def append_research(edge,mandatory=True):
            nonlocal planned
            t=edge['source'];v=graph.vehicles[t];i=edge['target']
            if i in planned:return
            if not set(edge['requires']).issubset(planned) or t not in planned:raise ValueError('Prerequisite order invalid')
            if edge['status']=='conditional_lobby_turret':
                route.append(step(v,'verify','Verify lobby turret prerequisite '+str(i)+' after gun research',item=i,cost=None,xp=None,buffer=basic(t)[1],remaining_xp=None,conditional=True,requires=edge['requires'],subrole=role_for(t)))
                planned=graph.grant(planned|{i});return
            xp=e.adjusted(edge)
            available=(ledger.xp.get(t,0)+ledger.free) if t in ledger.xp or t not in e.unlocked_ids or e.xp_known else None
            creation=e.creation(edge,tid,available)
            if creation:
                route.append(step(v,'create_blueprint','Create '+str(creation['fragments'])+' blueprint fragment(s) for '+dest['name']+' using '+str(creation['universal'])+' universal and '+', '.join(str(n)+'× nation '+k for k,n in sorted(creation['national'].items()))+' national/alliance fragments',item=i,cost={},buffer=basic(t)[1],mandatory=False,fragment_cost=creation,subrole=role_for(t)))
                xp=creation['xp']
            combat,free,remain=ledger.allocate(t,xp,planned)
            route.append(step(v,'research','Research '+self.item(i,graph)['name'],item=i,cost={},xp=xp,buffer=basic(t)[1],mandatory=mandatory,combat_xp=combat,free_xp=free,remaining_xp=remain,raw_xp=edge['xp'],requires=edge['requires'],subrole=role_for(t),target_vehicle=i in graph.vehicles))
            planned=graph.grant(planned|{i})
        def acquire(t,*,source=None,sig=None):
            v=graph.vehicles[t]
            if t in future_owned:return
            if e.owns(t) is None:
                route.append(step(v,'verify','Confirm ownership of '+v['name'],cost=None,buffer=basic(t)[1],source=source));return
            supplies,buffer=basic(t,sig)
            # Reserve the full destination preparation together with tank price.
            prep=self.preparation(v,supplies,buffer,e,ledger,future=True,source=source or t)
            quote,quality=e.quote(t,v['base_buy'],vehicle=True)
            if quote is None and obj(v['base_buy']).get('credits')==0 and not any(v['base_buy'].values()):quote,quality={},'reference zero'
            a=step(v,'purchase_tank','Purchase '+v['name'],item=t,cost=quote,buffer=buffer,source=source,quality=quality,subrole=role_for(t))
            costs=[r['cost'] for r in prep if r['kind']=='buy_supply']
            a['credit_cost']=None if quote is None or buffer is None or any(x is None for x in costs) or any(r.get('stock_known') is False for r in prep) else quote.get('credits',0)+sum(x.get('credits',0) for x in costs)
            a['preparation_cost']=None if a['credit_cost'] is None else a['credit_cost']-quote.get('credits',0)
            a['destination_buffer']=buffer
            if source:
                crew_sources[t]=source
                sb=basic(source)[1]
                a['wallet_buffer']=max(buffer,sb) if buffer is not None and sb is not None else None
            for r in prep:r['wallet_buffer']=a['wallet_buffer']
            route.append(a);route.extend(prep)
            future_owned.add(t);prepared.add(t)
        def prepare_current(t):
            if t in prepared:return
            supplies,buffer=basic(t)
            if buffer is None or t in e.owned and not mounted_signature(e.vehicle(t)):route.append(step(graph.vehicles[t],'verify','Confirm battle loadout and reserve',cost=None,buffer=None))
            else:route.extend(self.preparation(graph.vehicles[t],supplies,buffer,e,ledger,future=t not in e.owned,source=crew_sources.get(t) or (target.get('crew_source') if t in e.owned and t!=tid else None)))
            prepared.add(t)
        def choose_modules(t,*,final=False,grind=False):
            if not role_for(t):return
            v=graph.vehicles[t];policy=effective_policy(settings,v['tier'],final)
            if not final and (policy=='Minimal' or not grind):return
            current=sig_for(t)
            if not current:return
            options=self.scorer.module_options(t,key(role_for(t)))
            current_score=next((x['score'] for x in options if signature(x['modules'])==current),None)
            if current_score is None:return
            # Only a coherent superior module set; tied score never buys a redundant module.
            for opt in options:
                sig=signature(opt['modules'])
                if not sig or opt['score']<=current_score+1e-8:continue
                pending=[];temp=set(planned)
                for mid in sig:
                    if mid not in temp:
                        found,_=graph.solve(mid,temp,only_source=t,cost=e.adjusted)
                        if found is None:pending=None;break
                        pending+=found;temp=graph.grant(temp|{x['target'] for x in found})
                if pending is None or any(x['status']!='observed_tuple' for x in pending):continue
                currmoney=e.resources();xp_need=sum(e.adjusted(x) for x in pending)
                # Final preparation never blocks on future optional XP/grinding.
                if final and xp_need>(ledger.xp.get(t) or 0)+ledger.free:continue
                supply,buffer=basic(t,sig)
                prices=[];ok=True
                for i,mid in enumerate(sig):
                    if current[i]==mid:continue
                    item=self.item(mid,graph);n=ledger.stock.get((item['category'],mid),e.depot(item['category'],mid))
                    q,quality=e.quote(mid,item['base'])
                    if n is None or (not n and (q is None or set(q)!={'credits'})):ok=False;break
                    prices.append((item,n,q,quality))
                if not ok or buffer is None:continue
                # Target candidate must fit available wallet incl. mandatory
                # loadout; consider all changed module prices together.
                if final or t in e.owned:
                    charge=sum(q.get('credits',0) for _,n,q,_ in prices if not n)
                    supply_cost=0;held=installed_quantities(e.vehicle(t))
                    for item in supply:
                        missing=max(0,item['count']-held.get(item['category'],{}).get(item['id'],0)-(e.depot(item['category'],item['id']) or 0))
                        q,_=item_quote(e,item)
                        if missing and (not q or set(q)!={'credits'}):ok=False;break
                        supply_cost+=missing*(q or {}).get('credits',0)
                    if not ok or count(currmoney.get('credits')) is None or charge+supply_cost+sum((r.get('cost') or {}).get('credits',0) for r in route)>max(0,currmoney['credits']-max(buffer,basic(t)[1] or buffer)):continue
                buffer=max(buffer,basic(t)[1] or buffer)
                for x in pending:append_research(x,mandatory=False)
                for item,n,q,quality in prices:
                    stock,_=ledger.take(item,1)
                    if not stock:route.append(step(v,'purchase_module','Purchase '+item['name'],item=item['id'],cost=q,buffer=buffer,mandatory=False,quality=quality,subrole=role_for(t),forecast=t not in e.owned))
                    route.append(step(v,'mount_module','Mount '+item['name'],item=item['id'],cost={},buffer=buffer,mandatory=False,category=item['category'],subrole=role_for(t),forecast=t not in e.owned))
                previous_supplies=basic(t)[0]
                planned_signatures[t]=sig;buffers[t]=(supply,buffer)
                if final or t not in prepared:
                    # The owned target or source needs preparation only after the mount.
                    if not final:prepare_current(t)
                elif t not in e.owned:
                    # Forecast: initial preparation was already paid for; only a
                    # changed loadout's incremental requirements are additional.
                    old={(x['category'],x['id']):x['count'] for x in previous_supplies}
                    delta=[{**x,'count':x['count']-old.get((x['category'],x['id']),0)} for x in supply if x['count']>old.get((x['category'],x['id']),0)]
                    delta_rows=self.preparation(v,delta,buffer,e,ledger,future=True)
                    desired={(x['category'],x['id']):x['count'] for x in supply}
                    for r in delta_rows:
                        r['forecast']=True
                        if r['kind'] in ('load','mount'):
                            r['quantity']=desired[(r['category'],r['item_id'])]
                            if r['kind']=='load':r['description']=r['description'].rsplit(' ×',1)[0]+' ×'+str(r['quantity'])
                    route.extend(delta_rows)
                return True
        for edge in edges:
            t=edge['source']
            if edge['target'] in planned:continue
            # If the entire outstanding source chain can be researched now,
            # never buy/mount an intermediate gun just for grinding.
            remaining=sum(forecast_cost(x) for x in edges if x['source']==t and x['target'] not in planned)
            grind=remaining>(ledger.xp.get(t) or 0)+ledger.free
            if grind and t not in future_owned:acquire(t,source=next((x['source'] for x in reversed(edges) if x['target']==t),None))
            if grind and t not in optimized:
                optimized.add(t)
                if t in e.owned:
                    # Current necessary supplies before optional research. If
                    # already battle-ready, optimize then grind; skip inferior
                    # modules and reevaluate after each confirmed change.
                    before=len(route);prepare_current(t)
                    source=crew_sources.get(t) or target.get('crew_source') or t
                    if isinstance(obj(e.vehicle(t)).get('crew_slots'),list):
                        route.extend(self.crew_steps(state,settings,graph.vehicles[t],role_for(t),basic(t)[1],source=source,spent=route))
                    else:route.append(step(graph.vehicles[t],'verify','Synchronise current crew seats',cost=None,buffer=basic(t)[1],source=source))
                    if source!=t and any(r['kind']=='crew' and r.get('crew_source_tank_id')==source for r in route[before:]):
                        for r in route[before:]:r['crew_source_tank_id']=source
                    if len(route)==before:
                        changed=choose_modules(t,grind=True)
                        if changed:
                            route.extend(self.preparation(graph.vehicles[t],basic(t)[0],basic(t)[1],e,ledger))
                        elif effective_policy(settings,graph.vehicles[t]['tier'])!='Minimal' and not route:
                            route.extend(self.intermediate_equipment(state,settings,e,graph.vehicles[t],role_for(t),sig_for(t),basic(t)[1],ledger,spent=route))
                elif t in future_owned:
                    source=crew_sources.get(t)
                    if source and settings.get('crew_movement') and graph.vehicles[source]['tier']>=6 and graph.vehicles[t]['tier']>=6:
                        route.append(step(graph.vehicles[t],'review_crew','Reassess named target-bound crew transfer after acquisition',cost={},buffer=basic(t)[1],source=source,mandatory=False))
                    choose_modules(t,grind=True)
                    if effective_policy(settings,graph.vehicles[t]['tier'])!='Minimal':
                        route.extend(self.forecast_equipment(graph.vehicles[t],role_for(t),sig_for(t),basic(t)[1],e,ledger,settings))
            if grind and t not in prepared and t in future_owned:prepare_current(t)
            append_research(edge)
        if tid not in future_owned:
            acquire(tid,source=edges[-1]['source'] if edges else None)
            route.append(step(dest,'prepare_target','Finish target preparation with actual available resources',cost={},buffer=basic(tid)[1],subrole=role_for(tid)))
        else:
            choose_modules(tid,final=True)
            if route:prepare_current(tid)
            # Best-feasible equipment/consumables, not future training/fields.
            if not route:
                return self.finish_target(state,settings,e,graph,ledger,dest,role_for(tid),basic(tid)[1],limited)
        # First objective is the only step whose affordability can be claimed now.
        for row in route:row['subrole']=role_for(row['tank_id'])
        if any(row.get('conditional') for row in route):notes.append('Extra artillery lobby turret prerequisite must be confirmed in game before dependent research.')
        if tid not in e.owned:notes.append('Future target setup beyond necessary acquisition supplies is recalculated using actual resources on acquisition; totals are known route estimates.')
        if any(x.get('target_vehicle') for x in route):notes.append('Vehicle research uses captured discounts and native creation quotes for the final target only; otherwise published base XP.')
        if not e.live:notes.append('Cached account observations: reconnect to confirm decisions.')
        if settings['free_xp_enabled'] and 'free_xp' not in e.resources():notes.append('Free XP balance unavailable; none allocated.')
        return self.result(route,e,settings,limited,notes,mode=mode)
    def result(self,route,e,settings,limited=False,notes=None,checklist=None,status='active',mode='Upgraded'):
        for s in route:
            if s.get('subrole') is None:
                r=self.optimal(s['tank_id'],mode);s['subrole']=r['subrole'] if r else None
        if route:
            s=route[0];wallet=e.resources().get('credits');buf=s.get('wallet_buffer');c=s.get('credit_cost')
            s['spending_credits']=max(0,wallet-buf) if count(wallet) is not None and count(buf) is not None else None
            s['affordable']=s['spending_credits']>=c if count(s['spending_credits']) is not None and count(c) is not None else None
            if s.get('cost') and set(s['cost'])-{'credits'}:
                resources=e.resources();other=e.section('other_resources') or {}
                for k,n in s['cost'].items():
                    if k=='credits':continue
                    available=resources.get('bonds') if k=='crystal' else resources.get(k,other.get(k))
                    if k=='gold':available=max(0,available-settings['gold_buffer']) if settings['gold_enabled'] and count(available) is not None else 0
                    elif k not in ('crystal','equipCoin'):available=None
                    if count(available) is None:s['affordable']=None
                    elif available<n:s['affordable']=False
            if s.get('stock_known') is False:s['affordable']=None
            if s['kind'] in ('verify','review_setup','review_crew','prepare_target') or s.get('forecast'):s['affordable']=None
            if s['kind']=='research':s['affordable']=None if s.get('remaining_xp') is None else s['remaining_xp']==0
        return {'status':status,'steps':route,'notes':notes or [],'limited':limited,'checklist':checklist or [],
                'remaining_xp':sum(s.get('remaining_xp') or 0 for s in route) if all(s.get('remaining_xp',0) is not None for s in route) else None,
                'remaining_credits':sum((s.get('cost') or {}).get('credits',0) for s in route) if all(s.get('cost') is not None for s in route) else None,
                'quality':'live account / reference estimates' if e.live else 'cached account / reference estimates'}
    def forecast_equipment(self,tank,subrole,sig,buffer,e,ledger,settings):
        """Costed own-role equipment forecast for an unacquired intermediate.
        Only native fit and ordinary purchasable/depot items; not a claim of
        future wallet affordability. Refresh against actual slots on acquisition.
        """
        if not sig or not subrole or buffer is None:return []
        t=tank['id'];profile=self.scorer.profiles.get(key(subrole));weights=role_weights(profile)
        opts=self.scorer.module_options(t,key(subrole));opt=next((r for r in opts if signature(r['modules'])==sig),None)
        if not opt:return []
        c,native,entries=self.ref.context(t);slots=[s for s in native.get('slots',[]) if type(s.get('index')) is int and not s.get('dynamic')]
        stock=signature(obj(c.get('automatic_defaults')).get('stock'))
        items=[]
        for raw in self.ref.catalogue()['items']['equipment']:
            item={**raw,'vehicle_class':tank['class']}
            n=ledger.stock.get(('equipment',item['id']),e.depot('equipment',item['id']))
            q,_=e.quote(item['id'],item['base'])
            if n and n>0 or item['shop'] and q and set(q)=={'credits'}:items.append(item)
        bundles=fitting_sets(items,entries,slots,weights,attrs=opt['attrs'],vehicle=tank,upgraded=sig!=stock)
        if not bundles:return []
        # Forecast a coherent positive-improvement set. No new precious spend,
        # no paid gold/bond assumption, and no equipment from unrelated tanks.
        best=bundles[0][1]
        result=self.preparation(tank,best,buffer,e,ledger,future=True)
        for row in result:row.update(mandatory=False,forecast=True)
        return result

    def basket_steps(self,tank,priced,buffer,held,*,mandatory=False):
        rows=[]
        for r in priced.get('rows',[]):
            if r['category'] in ('vehicle','chassis','engine','radio','fuelTank','turret','gun'):continue
            if held.get(r['category'],{}).get(r['id'],0)>=r['count'] and not r.get('removals'):continue
            for a in r.get('removals',[]):
                label='Demount '+str(a.get('id'))+' from '+a['name']+(' using one kit' if a['kits'] else '')
                rows.append(step(tank,'demount',label,item=a['id'],cost=a['fee'],buffer=buffer,mandatory=mandatory,demount_kits=a['kits'],removal_tank_id=a['tank_id'],removal_slot=a['slot']))
            if r.get('free_removal') and not r.get('removals'):
                rows.append(step(tank,'demount','Demount equipment '+str(r['free_removal'])+' (free removal)',item=r['free_removal'],cost={},buffer=buffer,mandatory=mandatory,removal_tank_id=tank['id']))
            if r['purchase']:
                desc=('Upgrade ' if r.get('upgrade') else 'Acquire ')+r['name']+' ×'+str(r['purchase'])
                rows.append(step(tank,'buy_supply',desc,item=r['id'],cost=r['cost'],buffer=buffer,mandatory=mandatory,category=r['category'],quantity=r['purchase'],quality=r['price_source']))
            rows.append(step(tank,'load' if r['category']=='ammunition' else 'mount','Load '+r['name']+' ×'+str(r['count']) if r['category']=='ammunition' else 'Mount '+r['name'],item=r['id'],cost={},buffer=buffer,mandatory=mandatory,category=r['category'],quantity=r['count']))
        return rows

    def intermediate_equipment(self,state,settings,e,tank,subrole,sig,buffer,ledger,spent=()):
        if not sig or not subrole or buffer is None or not isinstance(obj(e.vehicle(tank['id'])).get('equipment'),list):return []
        result=self.setup.calculate(tank['id'],subrole,'Available',settings,{**state,'progression':None},route_preparation=True,allowed_signature=sig,minimum_buffer=buffer,precious=False)
        priced=result.get('priced') or {}
        if priced.get('affordable') is not True:return []
        return self.basket_steps(tank,priced,result['buffer'],installed_quantities(e.vehicle(tank['id'])))

    def crew_steps(self,state,settings,tank,subrole,buffer,*,target=False,source=None,spent=(),priced=None,deferred=None):
        if not subrole:return []
        t=tank['id'];active=(state.get('progression') or {}).get('target') or {}
        source=source or (active.get('crew_source') if target else None) or t
        e=RouteEvidence(state,self.cache.reference.active['game_version'])
        # Never choose an unrelated crew tank. Map target-bound named crew to
        # role-compatible intermediate seats (not the final target slot index).
        designation=active.get('crew_binding') if target else None
        if not target and active.get('crew_binding') and source!=t:
            from .crew import merged_members
            members=merged_members(e);layout=self.setup.crew.ref.layout(t) or [];designation={}
            used=set()
            for seat in layout:
                for mid in active['crew_binding'].values():
                    m=members.get(str(mid)) or {}
                    if mid not in used and m.get('role')==seat['role']:
                        designation[str(seat['slot'])]=mid;used.add(mid);break
        plan=self.setup.crew.plan(source,subrole,state,settings,target=t,target_subrole=subrole,designated=designation,progression=True)
        total=Counter()
        for r in spent:total.update(r.get('cost') or {})
        if priced:total.update(priced.get('total') or {})
        limits=spending_limits(settings,e.resources().get('credits'),buffer)
        budget=training_budget(plan,{'limits':limits,'total':dict(total)},e,settings)
        selected={x['slot']:x['quote'] for x in budget['rows']}
        rows=[]
        def defer(text):
            if deferred is not None:deferred.append(text)
        for m in plan.get('members',[]):
            if m['origin']=='mounted' and not m.get('retrain'):continue
            if m['origin'] in ('unverified','designation_unverified') or not m.get('member_id') and m['origin']!='recruit':
                rows.append(step(tank,'verify','Verify crew seat '+m['role'],cost=None,buffer=buffer,source=source));continue
            if m.get('retrain') or m['origin']=='recruit':
                q=selected.get(m['slot'])
                if q is None:
                    # Known unaffordable training is a later improvement, not
                    # a permanent target completion gate.
                    if m['origin']=='recruit' or m.get('retrain'):
                        if target:
                            defer('Recruit/retrain '+(m['name'] or m['role'])+' when affordable')
                            continue
                        # An intermediate cannot grind with empty/unqualified
                        # seats; use cheapest permitted observed training quote.
                        opts=m.get('training_options') or []
                        if not opts:
                            rows.append(step(tank,'verify','Verify recruitment/retraining quote for '+(m['name'] or m['role']),cost=None,buffer=buffer,source=source))
                            continue
                        q=min(opts,key=lambda a:(a['gold'],a['credits']))
                    else:continue
                cost={k:q[k] for k in ('credits','gold') if q[k]}
            else:cost={}
            desc=('Recruit '+m['role'] if m['origin']=='recruit' else ('Retrain and assign ' if m.get('retrain') else 'Assign ')+(m['name'] or m['role']))
            rows.append(step(tank,'crew',desc,cost=cost,buffer=buffer,source=source,crew_id=m.get('member_id'),crew_slot=m['slot']))
        if not plan.get('members'):rows.append(step(tank,'verify','Verify required crew seats',cost=None,buffer=buffer))
        return rows

    def finish_target(self,state,settings,e,graph,ledger,dest,subrole,buffer,limited):
        t=dest['id'];row=e.vehicle(t);sig=mounted_signature(row)
        mode=obj(obj(state.get('progression')).get('target')).get('mode','Upgraded')
        def finish(rows,*args,**kwargs):
            for r in rows:r['subrole']=subrole
            return self.result(rows,e,settings,limited,*args,mode=mode,**kwargs)
        if not sig or buffer is None or not subrole or count(e.resources().get('credits')) is None or not all(isinstance(row.get(k),list) for k in ('equipment','consumables','ammunition','crew_slots')):
            return finish([step(dest,'verify','Verify mounted target configuration and loadout',cost=None,buffer=buffer)])
        isolated={**state,'progression':None}
        result=self.setup.calculate(t,subrole,'Available',settings,isolated,route_preparation=True,allowed_signature=sig,minimum_buffer=buffer,partial_target=True)
        priced=result.get('priced') or {}
        if priced.get('affordable') is not True:
            return finish([step(dest,'verify','Confirm affordable target preparation from current inventory and prices',cost=None,buffer=buffer)])
        held=installed_quantities(row);buffer=result['buffer'];route=self.basket_steps(dest,priced,buffer,held)
        deferred=[]
        crew=self.crew_steps(state,settings,dest,subrole,buffer,target=True,priced=priced,deferred=deferred)
        if route or crew:return finish(route+crew)
        if not e.live or result.get('unverified_partial'):
            return finish([step(dest,'verify','Confirm live inventory, prices and target completion',cost=None,buffer=buffer)])
        ideal=self.setup.calculate(t,subrole,'Best',settings,None,route_preparation=True)
        checklist=[]
        # Priority: battle readiness, then role-specific equipment/modules,
        # then training and field modifications. No future grind is a gate.
        order={'ammunition':0,'consumables':1,'gun':2,'turret':3,'engine':4,'chassis':5,'radio':6,'fuelTank':7,'equipment':8}
        for i in sorted(ideal['items'],key=lambda x:order.get(x['category'],9)):
            if i['category']!='vehicle' and held.get(i['category'],{}).get(i['id'],0)<i['count']:checklist.append('Improve '+i['category']+': '+i['name']+' ×'+str(i['count']))
        checklist+=deferred
        for r in result.get('crew_plan',{}).get('members',[]):
            for g in r['perks']:
                for p in g['recommended']:checklist.append((r['name'] or r['role'])+': train '+p['name'])
            if r.get('retrain') or not r.get('member_id'):checklist.append('Review crew assignment: '+r['role'])
        f=ideal.get('field_plan') or {}
        if f.get('status')=='reference_plan':
            for s in f['steps']:checklist.append('Verify field unlock '+str(s['id'])+': '+(obj(s.get('choice')).get('name') or s.get('name') or 'field modification'))
        notes=['Target owned and current affordable modeled loadout prepared; remaining improvements listed separately. Combined model/live field state still require release acceptance.']
        return finish([],notes,list(dict.fromkeys(checklist)),status='completed')


def write_checklist(root,account,target,lines):
    """Atomic account-local TXT; repeat export is idempotent, no public files."""
    from .accounts import KEY
    if not KEY.fullmatch(account) or type(target.get('tank_id')) is not int:raise ValueError('Invalid completion identity')
    folder=Path(root)/'checklists';folder.mkdir(parents=True,exist_ok=True)
    path=folder/(account+'-'+str(target['tank_id'])+'.txt')
    body=target.get('name','Target')+' — '+(target.get('subrole') or target.get('role') or target.get('vehicle_class') or '')+'\nRemaining improvements (priority order; verify in game)\n\n'+'\n'.join(str(i+1)+'. '+line for i,line in enumerate(lines))+'\n'
    fd,temp=tempfile.mkstemp(prefix='.checklist-',dir=folder)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:f.write(body)
        os.replace(temp,path)
    finally:
        if os.path.exists(temp):os.unlink(temp)
    return path

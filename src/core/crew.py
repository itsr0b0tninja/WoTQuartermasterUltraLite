"""Read-only target-oriented crew advisor. Slot projection adapted from Full
crew.py; authoritative native choices and seat layouts come from QMPACK.
No game actions, no inferred prices, no crew identity across accounts.
"""
from collections import defaultdict
import base64, json, re
from .suitability import obj,seq,number
from .compatibility import records,observed,NATIONS
from .configuration_rules import children,nodes,numeric
from .affordability import AccountEvidence,precious_allowed
from .playstyles import key

ROLES={'commander':'Commander','gunner':'Gunner','driver':'Driver','radioman':'Radio operator','loader':'Loader'}
def count(x):return x if type(x) is int and 0<=x<=10000 else None
def level(x):return x if number(x) is not None and 0<=x<=100 else None
def efficiency(x):
    # Native skillsEfficiency is a fraction; -1 explicitly means untrained.
    return 100*x if number(x) is not None and 0<=x<=1 else None
def role(x):return ROLES.get(x,x if isinstance(x,str) else 'Unknown') if isinstance(x,str) else 'Unknown'
def skill(s,role_key,kind,index,free=None,progress=None,status=None):
    name=obj(s).get('name');pct=level(obj(s).get('level'))
    if pct is None:pct=level(progress)
    return dict(role=role(role_key),kind=kind,slot=index+1,key=name if isinstance(name,str) else None,level=pct,free=free,
                status=status or ('Trained' if pct==100 else 'Training' if pct is not None else 'Unknown'))
def perk_slots(c):
    primary=c.get('role');selected=c.get('skills');out=[]
    if isinstance(selected,list):
        free_names=c.get('freeSkillsNames');free_count=count(c.get('selectedFreeSkillsCount'))
        for i,s in enumerate(selected):
            key=obj(s).get('name')
            free=(key in free_names) if isinstance(free_names,list) and key else i<free_count if free_count is not None else None
            out.append(skill(s,primary,'Primary',i,free))
        maximum=count(c.get('maxSkillsCount'));new=c.get('newSkillsCount')
        avail=count(new[0]) if isinstance(new,list) and len(new)==2 else None
        partial=level(new[1]) if isinstance(new,list) and len(new)==2 else None
        free=count(c.get('newFreeSkillsCount'))
        # Native maxSkillsCount excludes free slots; newSkillsCount includes
        # the last newly earned partial skill (fullOnly=False).
        maximum=maximum+free_count+free if maximum is not None and free_count is not None and free is not None else None
        for i in range(len(selected),min(maximum,100)) if maximum is not None else []:
            offset=i-len(selected)
            if avail is None or free is None:status='Unknown';pct=None
            elif offset<free:status='Available to select';pct=100
            elif offset<free+avail:
                pct=partial if offset==free+avail-1 else 100
                status='Available to select' if c.get('roleLevel')==100 and (not selected or obj(selected[-1]).get('level')==100) else 'Unselected XP progress'
            else:status='Locked';pct=None
            out.append(skill(None,primary,'Primary',i,offset<free if free is not None else None,pct,status))
        if maximum is None:out.append(skill(None,primary,'Primary',len(selected),status='Further slots unknown'))
    else:out.append(skill(None,primary,'Primary',0,status='Unavailable'))
    bonus=obj(c.get('bonus_skills'));levels=c.get('bonusSlotsLevels')
    secondary=list(dict.fromkeys([r for r in seq(c.get('combinedRoles')) if isinstance(r,str) and r!=primary]+list(bonus)))
    for r in secondary:
        values=bonus.get(r);available=count(obj(c.get('newBonusSkillsCountByRole')).get(r))
        n=max(len(levels) if isinstance(levels,list) else 0,len(values) if isinstance(values,list) else 0)
        if not n:out.append(skill(None,r,'Bonus',0,status='Slots unknown'));continue
        for i in range(min(n,30)):
            s=values[i] if isinstance(values,list) and i<len(values) else None
            reported=isinstance(levels,list) and i<len(levels)
            pct=levels[i] if reported else None
            if isinstance(s,dict) and s.get('name'):
                out.append(skill(s,r,'Bonus',i,False,pct));continue
            if not isinstance(values,list) or i>=len(values):status='Unknown'
            elif reported and pct is None:status='Locked'
            elif available is not None and available>0 and reported and pct is not None:status='Available to select';available-=1
            elif reported and pct is not None:status='Unselected'
            else:status='Unknown'
            out.append(skill(None,r,'Bonus',i,False,pct,status))
    return out


# Native values describe the perks. These mappings are advisory priorities, not
# invented vehicle-stat effects: extra utility for relevant non-scoring benefits.
UTILITY={
 'repair':('hp',),'camouflage':('still','moving','firecamo'),'brotherhood':('dpm','view','aim','accuracy','power'),
 'fireFighting':('hp',),'commander_tutor':('hp',),'commander_eagleEye':('view',),
 'commander_enemyShotPredictor':('hp',),'commander_practical':('hp',),'commander_emergency':('dpm','aim'),
 'commander_coordination':('aim',),'commander_holdLine':('dpm','hp'),'commander_staySharp':('view','dpm'),
 'driver_virtuoso':('traverse',),'driver_smoothDriving':('bloom',),'driver_badRoadsKing':('terrain','power'),
 'driver_rammingMaster':('hp','speed'),'driver_motorExpert':('speed','reverse'),
 'driver_reliablePlacement':('hp',),'driver_suspensionRepair':('hp',),'driver_bulletproof':('hp',),
 'gunner_sniper':('dpm','pen'),'gunner_smoothTurret':('bloom',),'gunner_rancorous':('view',),
 'gunner_focus':('accuracy',),'gunner_quickAiming':('aim','guntraverse'),'gunner_armorer':('accuracy','pen','alpha'),
 'gunner_pointBlast':('pen','explosion'),'gunner_loneWolf':('aim','accuracy'),
 'loader_pedant':('hp',),'loader_desperado':('dpm',),'loader_intuition':('pen','dpm'),
 'loader_perfectCharge':('velocity','travel'),'loader_ammunitionImprove':('pen','alpha'),
 'loader_melee':('dpm',),'loader_magMastery':('dpm','burst'),'loader_secondChance':('dpm',),
 'radioman_finder':('view',),'radioman_interference':('still','moving'),'radioman_signalInterception':('still','moving'),
 'radioman_sideBySide':('dpm','aim'),'radioman_expert':('view','dpm'),'radioman_battleTempered':('hp',),
 'radioman_threatSearch':('view',),
}
# UI description percent-per-level terms are captured in tankmen.xml. Only
# ordinary direct mappings are projected, and conditional effects are excluded.
DIRECT={'circularVisionRadius':('view',1),'vehicleCircularVisionRadius':('view',1),
        'vehicleGunShotDispersionChassisMovement':('bloomm',1),'turretAimingDispersion':('bloomt',1),
        'vehicleGunAimSpeed':('aim',-1),'vehicleTurretRotationSpeed':('guntraverse',1),
        'shotDispersionAngle':('accuracy',1),'vehicleAllGroundRotationSpeed':('traverse',1),
        'turretRotationSpeed':('guntraverse',1),'aimingTime':('aim',1),'shellVelocity':('velocity',1)}
def weights(profile):
    g=profile['groups']
    if 'Artillery' in g:return {**{k:v/100 for k,v in g['Artillery'].items()},**{k:v*g['Artillery']['mobility']/10000 for k,v in g['Mobility'].items()}}
    return {f:g['Categories'][group]*w/10000 for group in g['Categories'] for f,w in g[group].items()}

def layout_from(evidence):
    """Preserve repeated seats, and primary + every secondary role in XML order."""
    layouts=[]
    for row in evidence or []:
        d=row.get('definition')
        if not isinstance(d,dict):continue
        seats=[]
        for n in d.get('children',[]):
            primary=n.get('name');raw=n.get('data')
            # The pack's XML normaliser parsed one eight-character role token
            # as base64 binary. Recover only exact recognised role literals;
            # do not decode unknown binary or assume an absent secondary.
            if isinstance(raw,dict) and raw.get('type')=='binary' and isinstance(raw.get('raw'),str):
                try:token=base64.b64encode(bytes.fromhex(raw['raw'])).decode('ascii')
                except ValueError:token=None
                if token in ROLES:raw=token
            if primary not in ROLES or raw is not None and not isinstance(raw,str):seats=[];break
            secondary=(raw or '').split()
            if any(r not in ROLES for r in secondary):seats=[];break
            seats.append({'slot':len(seats),'role':primary,'secondary':list(dict.fromkeys(r for r in secondary if r!=primary))})
        if seats and seats not in layouts:layouts.append(seats)
    return layouts[0] if len(layouts)==1 else None

class CrewReference:
    def __init__(self,cache):self.cache=cache;self.generation=None;self.saved=None
    def catalogue(self):
        gen=self.cache.identity()
        if self.generation==gen and self.saved is not None:return self.saved
        saved=self.cache.get('crew_catalogue','v2')
        if saved is None:
            perks={};books={};rules={};shop={};native_roles={}
            defs={r['name']:children(r['definition']) for r in self.cache.list('definition') if r['area']=='crew_perks' and r['member'].endswith('/tankmen.xml')}
            with self.cache.reference.read() as p:
                for r in records(p,'data_rules'):
                    if r['id']=='crew':rules=json.loads(p.value(r['parameters_json']))
                headers=list(records(p,'native_row_headers'))
                for h in headers:
                    if h['category']=='rules':
                        d=json.loads(next(iter(p.native_records('rules',h['identity'])))[5])
                        native_roles=observed(obj(d.get('items.tankmen')).get('ROLES_BY_SKILLS')) or {}
                        shop={k:observed(v) for k,v in obj(d.get('shop')).items() if k in ('tankman','tankmanCost','changeRoleCost','dropSkillsCost','freeXPToTManXPRate')}
                for r in headers:
                    c=r['category'];i=r['identity']
                    if c not in ('crew_perks','crew_books') or not r['has_document'] or i in perks or i in books:continue
                    if c=='crew_perks' and (i in rules.get('built_in',[]) or i not in defs or i not in native_roles):continue
                    docs=[json.loads(x[5]) for x in p.native_records(c,i) if x[5]]
                    if len(docs)!=1:continue
                    d=docs[0]
                    if c=='crew_perks':
                        roles=native_roles[i];name=obj(d.get('presentation')).get('display_name')
                        if not isinstance(roles,list) or not roles or not all(x in ROLES for x in roles) or not isinstance(name,str) or observed(obj(d.get('definition')).get('name'))!=i:continue
                        ui=children(defs[i].get('UISettings'))
                        args=[children(x) for x in nodes(ui.get('descr'),'arg')]
                        perks[i]={'id':i,'name':name,'roles':roles,'kind':observed(obj(d.get('definition')).get('typeName')),
                                  'params':d.get('params'),'args':args,'kpi':[{k:observed(v) for k,v in e.items()} for e in d.get('kpi',[])],
                                  'crew_level':observed(obj(d.get('definition')).get('crewLevelIncrease'))}
                    else:
                        ident=d['identity'];name=observed(ident.get('userName'));nation=observed(ident.get('nationID'));desc=observed(ident.get('fullDescription'))
                        match=re.fullmatch(r'\+([\d,]+) (?:Crew XP to each crew member\.|experience to the selected crew member)',desc or '')
                        if match and type(nation) is int and isinstance(name,str):
                            books[i]={'id':int(i),'name':name,'nation':nation,'xp':int(match[1].replace(',','')),'personal':'selected crew member' in desc,'price':d.get('base_buy')}
            saved={'perks':perks,'books':books,'rules':rules,'native_roles':native_roles,'shop':shop}
            self.cache.store_derived('crew_catalogue','v2',saved,gen)
        self.generation=gen;self.saved=saved
        return saved
    def layout(self,tank):
        c=self.cache.get('compatibility',tank) or {}
        return layout_from(c.get('crew_evidence'))
    def magazine(self,tank):
        gen=self.cache.identity();saved=self.cache.get('crew_magazine',tank)
        if saved is not None:return saved['value']
        docs=self.cache.native('vehicle_context',tank);values=[]
        if len(docs)==1:
            for g in docs[0].get('turret_groups') or []:
                for t in g:
                    for gun in t.get('guns') or []:
                        clip=observed(gun.get('clip'))
                        values.append(clip[0]>1 if isinstance(clip,list) and clip and type(clip[0]) is int else None)
        value=True if True in values else False if values and None not in values else None
        self.cache.store_derived('crew_magazine',tank,{'value':value},gen)
        return value
    def ordered(self,role_key,profile,bonus=False,magazine=None):
        p=self.catalogue()['perks'];w=weights(profile)
        def rank(x):
            fs=UTILITY.get(x['id'],())
            merit=sum(w.get(f,0) for f in fs)
            # Common perks, scouting and repair deserve group coordination;
            # conditional perks are less reliable than persistent equivalents.
            if x['id']=='brotherhood':merit+=.13
            if x['id']=='repair':merit+=.08
            if x['id']=='camouflage':merit+=.05
            if x['kind']=='situational':merit*=.6
            return (-merit,x['id'])
        return sorted((x for x in p.values() if role_key in x['roles'] and (not bonus or x['kind']!='common') and not (x['id']=='loader_magMastery' and magazine is not True)),key=rank)

def merged_members(e):
    """Priority observations supersede older bounded roster, including absence."""
    rows={}
    for domain in ('barracks','crew','priority_crew'):
        data=e.section(domain)
        if not isinstance(data,dict):continue
        for k,v in obj(data.get('members')).items():
            if v is None:rows.pop(k,None)
            elif isinstance(v,dict) and str(v.get('invID'))==k:rows[k]=v
        if domain=='priority_crew' and isinstance(data.get('roster_ids'),list):
            ids={str(i) for i in data['roster_ids']};rows={k:v for k,v in rows.items() if k in ids}
    return rows

def valid_member(m,nation,primary):
    return isinstance(m,dict) and type(m.get('invID')) is int and m['invID']>0 and bool(m.get('fullUserName')) and type(nation) is int and m.get('nationID')==nation and m.get('role')==primary and m.get('isDismissed') is False

def assigned(e,tank,layout,members):
    v=e.vehicle(tank)
    if not isinstance(v,dict) or not v.get('inventory_id') or not isinstance(v.get('crew_slots'),list):return {}
    inv=v['inventory_id'];result={}
    for s in v['crew_slots']:
        if not isinstance(s,dict) or type(s.get('slot')) is not int or not 0<=s['slot']<len(layout):continue
        m=members.get(str(s.get('crew_id')))
        if isinstance(m,dict) and m.get('vehicleInvID')==inv and m.get('vehicleSlotIdx')==s['slot'] and m.get('isInTank') is True and m.get('role')==layout[s['slot']]['role']:
            result[s['slot']]=m
    return result

def trained_rows(member,role_key,bonus=False):
    if not member:return []
    rows=obj(member.get('bonus_skills')).get(role_key) if bonus else member.get('skills')
    return rows if isinstance(rows,list) else []

def perk_plan(ref,seat,profile,member=None,active_seat=None,magazine=None):
    """Retain observed selections (including off-plan perks); no silent resets.
    The full ranked remainder is alternatives, limited by observed slot evidence.
    """
    out=[]
    for r,bonus in [(seat['role'],False)]+[(r,True) for r in seat['secondary']]:
        order=planned_perks(ref,r,profile,bonus,magazine)
        current=trained_rows(member,r,bonus);selected={s.get('name') for s in current if isinstance(s,dict)}
        slots=[s for s in perk_slots(member) if s['role']==role(r) and s['kind']==('Bonus' if bonus else 'Primary')] if member and (not bonus or active_seat and r in active_seat['secondary']) else []
        existing=[{'id':s['name'],'name':ref.catalogue()['perks'].get(s['name'],{}).get('name',s['name']),
                   'status':'Trained' if s.get('level')==100 else 'Training' if level(s.get('level')) is not None else 'Unknown','level':level(s.get('level'))} for s in current if isinstance(s,dict) and s.get('name')]
        remain=[{'id':p['id'],'name':p['name'],'status':'Future','level':None} for p in order if p['id'] not in selected]
        empty=[s for s in slots if s['key'] is None and s['status']=='Available to select']
        for row in remain[:len(empty)]:row['status']='Available to select'
        # Never present more selectable perks than reported slots; no assumed
        # future cap. Display ranked alternatives separately if max is observed.
        maximum=len([s for s in slots if s['status'] not in ('Further slots unknown','Unavailable','Slots unknown')]) if slots else None
        limit=max(0,maximum-len(existing)) if maximum is not None and not any(s['status'] in ('Further slots unknown','Slots unknown','Unavailable') for s in slots) else None
        cap=max(0,(3 if bonus else 6)-len(existing))
        recommended=remain[:cap if limit is None else min(cap,limit)]
        out.append({'role':r,'bonus':bonus,'selected':existing,'recommended':recommended,'alternatives':remain[len(recommended):],'slot_limit':limit})
    return out

class CrewService:
    def __init__(self,cache,profiles):self.cache=cache;self.profiles=profiles;self.ref=CrewReference(cache)
    def plan(self,tank,subrole,state=None,settings=None,*,target=None,target_subrole=None,designated=None,progression=False):
        """For target planning tank is the explicit route source (not an unrelated
        selected garage tank). Assignment is one-to-one by verified primary role.
        """
        settings=settings or {};e=AccountEvidence(state,self.cache.reference.active['game_version'])
        destination=self.cache.get('vehicle',target or tank);source=self.cache.get('vehicle',tank)
        if not destination or not source:return {'status':'unavailable','members':[],'watch_ids':[],'books':[],'advice':[]}
        layout=self.ref.layout(destination['id']);source_layout=self.ref.layout(tank)
        if not layout:return {'status':'layout_unavailable','members':[],'watch_ids':[],'books':[],'advice':[]}
        profile=self.profiles.get(key(target_subrole or subrole));nation=NATIONS.index(destination['nation']) if destination['nation'] in NATIONS else None
        members=merged_members(e);dest_mount=assigned(e,destination['id'],layout,members)
        transfer=bool(settings.get('crew_movement',True) and source['tier']>=6 and destination['tier']>=6 and source['nation']==destination['nation'])
        source_mount=assigned(e,tank,source_layout,members) if transfer and source_layout and tank!=destination['id'] else {}
        roster_known=(e.section('crew') is not None and (e.quality.get('sections') or {}).get('crew',{}).get('status')=='ok')
        used=set();rows=[];advice=[];watch=[];binding={};dest_id=destination['id'];magazine=self.ref.magazine(dest_id)
        for seat in layout:
            idx=seat['slot'];primary=seat['role'];m=None;origin='unverified';active=None
            candidates=[]
            if idx in dest_mount:candidates.append(('mounted',dest_mount[idx],seat))
            prior_id=(designated or {}).get(str(idx));prior=members.get(str(prior_id))
            if transfer and prior:
                for i,x in source_mount.items():
                    if x['invID']==prior['invID']:candidates.append(('target-bound',prior,source_layout[i]))
                if prior.get('isInTank') is False and not prior.get('vehicleInvID'):candidates.append(('barracks',prior,None))
            if progression and transfer:
                candidates.extend(('transfer',m,source_layout[i]) for i,m in sorted(source_mount.items()))
            # Never move unrelated mounted crew; only verified available barracks.
            # Tier I–V or movement disabled: no transfers (including barracks).
            if transfer:
                candidates.extend(('barracks',x,None) for x in sorted(members.values(),key=lambda m:(-sum(s.get('level')==100 for s in seq(m.get('skills')) if isinstance(s,dict)),m.get('invID',0))) if x.get('isInTank') is False and not x.get('vehicleInvID'))
            eligible=[(o,x,a) for o,x,a in candidates if valid_member(x,nation,primary) and x['invID'] not in used]
            if prior_id and prior_id not in [x['invID'] for _,x,_ in eligible] and not (eligible and eligible[0][0]=='mounted'):
                # Do not silently replace a designated member during a partial
                # roster or while they serve outside the current route vehicle.
                if str(prior_id) not in (obj(e.section('priority_crew')).get('members') or {}) or prior is not None:
                    watch.append(prior_id);binding[str(idx)]=prior_id;eligible=[];origin='designation_unverified'
            if eligible:
                origin,m,active=eligible[0];used.add(m['invID']);watch.append(m['invID']);binding[str(idx)]=m['invID']
            elif origin!='designation_unverified':origin='recruit' if roster_known and e.vehicle(dest_id) is not None else 'unverified'
            # Native qualification is vehicle-specific; never assume transfer free or
            # a role change. A wrong qualification requires a verified live quote.
            retrain=bool(m and type(m.get('native_vehicle_id')) is int and m['native_vehicle_id']!=dest_id)
            pp=perk_plan(self.ref,seat,profile,m,active,magazine)
            row={'slot':idx,'role':primary,'secondary':seat['secondary'],'member_id':m['invID'] if m else None,
                 'name':m['fullUserName'] if m else None,'origin':origin,'retrain':retrain,'qualification':m.get('roleLevel') if m else None,
                 'next_skill_xp':m.get('next_skill_xp_cost') if m else None,'native_vehicle_id':m.get('native_vehicle_id') if m else None,'perks':pp}
            row['training_options']=training_options(self.ref.catalogue(),e,settings,retrain=bool(retrain),recruit=origin=='recruit')
            rows.append(row)
            if m:
                for group in pp:
                    for perk in group['recommended']:
                        if perk['status']=='Available to select':advice.append({'kind':'perk','crew_id':m['invID'],'name':m['fullUserName'],'perk':perk['id'],'role':group['role'],'text':m['fullUserName']+' — select '+perk['name']})
                if origin in ('transfer','target-bound','barracks'):advice.append({'kind':'crew_move','crew_id':m['invID'],'text':m['fullUserName']+' — '+('retrain then ' if retrain else '')+'assign to '+destination['name'],'cost':None})
                elif retrain:advice.append({'kind':'retrain','crew_id':m['invID'],'text':m['fullUserName']+' — verify retraining for '+destination['name'],'cost':None})
            elif origin=='recruit':advice.append({'kind':'recruit','role':primary,'text':'Recruit '+role(primary)+' for '+destination['name']+' (verify recruitment quote)','cost':None})
        # Group books may only benefit a complete, qualified, named target-bound
        # crew together. Personal books may be used on a designated individual.
        resources=e.section('other_resources') or {};stock=resources.get('crew_books');book_rows=[]
        if isinstance(stock,dict) and precious_allowed('crew_books',standalone=not progression,target_crew=progression):
            all_qualified=bool(rows and len(used)==len(rows) and all(r['origin']=='mounted' and members[str(r['member_id'])].get('native_vehicle_id')==dest_id and r['qualification']==100 for r in rows))
            if progression and source_mount and set(x['invID'] for x in source_mount.values())==used and all(x.get('roleLevel')==100 and x.get('native_vehicle_id')==tank for x in source_mount.values()):
                all_qualified=bool(source_layout and len(source_mount)==len(source_layout)==len(rows))
            for b in self.ref.catalogue()['books'].values():
                n=stock.get(str(b['id']))
                if type(n) is not int or n<=0 or b['nation'] not in (nation,15):continue
                if b['personal']:
                    for r in rows:
                        if r['member_id'] and r['qualification']==100 and any(g['recommended'] for g in r['perks']):
                            book_rows.append({**b,'stock':n,'crew_ids':[r['member_id']],'names':[r['name']],'status':'eligible candidate'})
                elif all_qualified and any(g['recommended'] for r in rows for g in r['perks']):
                    book_rows.append({**b,'stock':n,'crew_ids':[r['member_id'] for r in rows],'names':[r['name'] for r in rows],'status':'eligible candidate'})
        return {'status':'live' if e.live else 'cached_or_ideal','tank_id':dest_id,'tank_name':destination['name'],'subrole':profile['name'],'members':rows,'watch_ids':watch,'binding':binding,'books':book_rows,'advice':advice,'watch_roster':any(r['origin'] in ('recruit','unverified','barracks','designation_unverified') for r in rows),
                'notes':['Crew movement restricted to tier VI+ and matching nation/primary qualification.','Training prices use native/live captured tables; options are advisory, qualification effects require in-game confirmation.','Book options share depot stock; alternatives are not simultaneous spending instructions.']}

def perk_effects(p,avg):
    """Translate captured unconditional perk coefficients at average level."""
    if p['kind']=='situational':return [],[p['name']+' conditional']
    if p['id']=='brotherhood':
        return ([{'name':'crewLevel','type':'add','value':p['crew_level']*avg/100}] if numeric(p.get('crew_level')) is not None else []),[]
    if p['id']=='camouflage':
        # Preserve the native coefficient; the combined engine calibrates the
        # perk contribution (not base camouflage or exhaust) against the game.
        a=next((a for a in p['args'] if a.get('paramName')=='maskingFactor' and a.get('situationalParam') is False),{})
        v=numeric(a.get('value'))
        if v is not None:return [{'name':'vehicleCamouflage','type':'mul','value':1+v*avg,'crew_perk':'camouflage'}],[]
    effects=[];unknown=[];used=set()
    alias={'circularVisionRadius':'vehicleCircularVisionRadius','turretAimingDispersion':'vehicleGunShotDispersionTurretRotation',
           'shotDispersionAngle':'vehicleGunShotFullDispersion','turretRotationSpeed':'vehicleTurretRotationSpeed',
           'shellVelocity':'allShellsVelocity','aimingTime':'vehicleGunAimSpeed'}
    from .configuration_rules import MAP
    mapped=set(MAP)|{'magazineGunReloadSpeed'}
    for k in p['kpi']:
        name=alias.get(k['name'],k['name']);v=numeric(k.get('value'))
        if name not in mapped or v is None or k.get('type') not in ('mul','add'):continue
        effects.append({'name':name,'type':k['type'],'value':(1+(v-1)*avg/100) if k['type']=='mul' else v*avg/100});used.add(name)
    for a in p['args']:
        n=a.get('paramName');name=alias.get(n,n);v=numeric(a.get('value'))
        if name not in mapped or name in used or a.get('situationalParam') is not False or a.get('measureType')!='percents' or v is None:continue
        factor=1+v*avg
        # Aim speed is a speed multiplier; when the native term is time, invert it.
        if name=='vehicleGunAimSpeed' and factor>0:factor=1/factor if n=='aimingTime' else factor
        if factor>0:
            effects.append({'name':name,'type':'mul','value':factor});used.add(name)
    if not effects:unknown.append(p['name'])
    return effects,unknown

def planned_perks(ref,role_key,profile,bonus=False,magazine=False):
    """Shared reference/target ordering: group priorities and native direct
    scoring benefits, then established role-specific utility order."""
    from .configuration_rules import MAP
    w=weights(profile);cat=ref.catalogue()['perks']
    common=['brotherhood']
    if sum(w.get(k,0) for k in ('still','moving','firecamo'))>0:common.append('camouflage')
    if w.get('hp',0)>0:common.append('repair')
    priority=[] if bonus else [cat[i] for i in common if i in cat and role_key in cat[i]['roles']]
    initial=ref.ordered(role_key,profile,bonus,magazine)
    def direct(p):
        effects,_=perk_effects(p,100)
        value=sum(w.get(f,0) or (w.get('bloom',0)/3 if f.startswith('bloom') else 0)
                  for e in effects for f in MAP.get(e['name'],((),False,0))[0])
        if p['id']=='loader_magMastery':value+=w.get('dpm',0)
        return value
    ordered=sorted(initial,key=lambda p:-direct(p))
    first={p['id'] for p in priority}
    return priority+[p for p in ordered if p['id'] not in first and p['kind']!='common']+[p for p in ordered if p['id'] not in first and p['kind']=='common']

def ideal_crew(ref,layout,profile,magazine=False):
    """Reference crew, not a roster: six primary perks, three per secondary.
    Select common perks consistently on every seat and average repeated roles.
    """
    if not layout:return None,[],['crew layout']
    cat=ref.catalogue()['perks'];seats=[]
    for seat in layout:
        roles={}
        for r,bonus in [(seat['role'],False)]+[(r,True) for r in seat['secondary']]:
            roles[r]=[p['id'] for p in planned_perks(ref,r,profile,bonus,magazine)[:3 if bonus else 6]]
        seats.append({'slot':seat['slot'],'role':seat['role'],'perks':roles})
    effects=[];unknown=set()
    for pid,p in cat.items():
        relevant=[pid in seat['perks'].get(seat['role'],[]) if p['kind']=='common' else any(pid in seat['perks'][r] for r in seat['perks'] if r in p['roles']) for seat in seats if p['kind']=='common' or set(seat['perks'])&set(p['roles'])]
        if not relevant or not any(relevant):continue
        rows,missing=perk_effects(p,100*sum(relevant)/len(relevant));effects.extend(rows);unknown.update(missing)
    return seats,[{'effects':effects,'crew_layout':layout}],sorted(unknown)

def crew_projection(ref,tank,e):
    """Direct, unconditional model only, using actual selected skills and the
    native repeated-role average. Do not treat a future recommendation as active.
    """
    layout=ref.layout(tank)
    if not layout:return [],['crew layout']
    members=assigned(e,tank,layout,merged_members(e))
    if len(members)!=len(layout):return [],['complete assigned crew']
    cat=ref.catalogue()['perks'];effects=[];unknown=set()
    # Native percent terms per skill level; benefit of a repeated role is the
    # arithmetic mean including members in that role without the perk.
    for pid,p in cat.items():
        common=p['kind']=='common'
        levels=[]
        for seat in layout:
            role_keys=[seat['role']]+seat['secondary']
            relevant=seat['role'] if common else next((r for r in role_keys if r in p['roles']),None)
            if not relevant:continue
            m=members[seat['slot']]
            raw=m.get('skills') if relevant==seat['role'] else obj(m.get('bonus_skills')).get(relevant)
            if not isinstance(raw,list):levels.append(None);continue
            match=next((s for s in raw if isinstance(s,dict) and s.get('name')==pid),None)
            if match is None:
                levels.append(0.);continue
            pct=level(match.get('level'));eff=m.get('currentVehicleSkillsEfficiency')
            # Current qualification/efficiency must be observed, not assumed.
            if pct is None or type(eff) not in (int,float) or not 0<=eff<=1:
                levels.append(None);continue
            levels.append(pct*eff)
        if not levels or not any(x for x in levels if x is not None):
            if None in levels:unknown.add(p['name']+' efficiency')
            continue
        if None in levels:unknown.add(p['name']+' efficiency');continue
        avg=sum(levels)/len(levels)
        rows,missing=perk_effects(p,avg)
        effects.extend(rows);unknown.update(missing)
    return ([{'effects':effects}] if effects else []),sorted(unknown)

def training_options(catalogue,e,settings,*,retrain=False,recruit=False):
    """Native quote alternatives; newer efficiency and older qualification
    tables are distinct. Live tankmanCost replaces the reference price table.
    No affordability assumption without whole-loadout remaining balance.
    """
    shop=catalogue.get('shop',{});resources=e.section('other_resources') or {}
    live=obj(resources.get('training_costs')).get('tankmanCost')
    prices=live if isinstance(live,list) else shop.get('tankmanCost')
    quality='live' if isinstance(live,list) and e.live else 'cached' if isinstance(live,list) else 'reference'
    if recruit:
        raw=obj(obj(shop.get('tankman')).get('recruit')).get('options')
        quality='reference'
    elif retrain:raw=prices
    else:return []
    out=[]
    for x in seq(raw):
        if not isinstance(x,dict):continue
        c=x.get('credits');g=x.get('gold')
        if type(c) is not int or type(g) is not int or min(c,g)<0:continue
        if g and (not settings.get('gold_enabled') or g>max(0,e.resources().get('gold',0)-settings.get('gold_buffer',0))):continue
        out.append({'credits':c,'gold':g,'quality':quality,'role_level':x.get('roleLevel'),'xp':x.get('xp')})
    return out

def training_budget(plan,priced,e,settings):
    """Reserve only the remaining permitted basket money; plan alternatives
    cannot each spend the same funds. Costs are advisory captured quotes.
    """
    if not plan.get('members') or not priced:return {'status':'unverified','rows':[],'total':None}
    limit=priced['limits'].get('credits');total=priced['total']
    credit=None if type(limit) is not int else max(0,limit-total.get('credits',0))
    wallet=e.resources();gold=max(0,wallet.get('gold',0)-settings.get('gold_buffer',0)-total.get('gold',0)) if settings.get('gold_enabled') else 0
    chosen=[];cost={'credits':0,'gold':0};unknown=[]
    for r in plan['members']:
        if r['origin'] in ('unverified','designation_unverified') or r['member_id'] and r.get('native_vehicle_id') is None:
            unknown.append(r['slot']);continue
        if not r['retrain'] and r['origin']!='recruit':continue
        candidates=[q for q in r.get('training_options',[]) if q['gold']<=gold and (q['credits']==0 or credit is not None and q['credits']<=credit)]
        if not candidates:unknown.append(r['slot']);continue
        q=max(candidates,key=lambda x:(x.get('role_level') or 0,-x['gold'],-x['credits']))
        if credit is not None:credit-=q['credits']
        gold-=q['gold'];cost['credits']+=q['credits'];cost['gold']+=q['gold']
        chosen.append({'slot':r['slot'],'name':r['name'] or role(r['role']),'quote':q})
    return {'status':'partial' if unknown else 'estimated','rows':chosen,'unknown_slots':unknown,'total':{k:v for k,v in cost.items() if v}}

# -*- coding: utf-8 -*-
"""Quartermaster Ultra Lite read-only garage connection. Local files only.
INI discovery, atomic writer, identity and heartbeat adapted from Quartermaster Lite and Full.
No battle hooks, commands, input automation, file collection or external requests.
"""
import os, time, json, io, re, hashlib, uuid
import xml.etree.ElementTree as ET
import BigWorld
try: import ConfigParser as configparser
except ImportError: import configparser
try: text_type=unicode
except NameError: text_type=str
VERSION='1.0.0-dev'
INTERVAL=1.0
PRIORITY_INTERVAL=5.0
GENERAL_INTERVAL=60.0

def log(message):
    print('[UltraLiteConnector] '+message)

def atomic_write(path, data, durable=False):
    folder = os.path.dirname(path)
    if not os.path.isdir(folder):
        try:
            os.makedirs(folder)
        except OSError:
            if not os.path.isdir(folder):
                raise
    temp = path + '.tmp'
    try:
        with open(temp, 'wb') as stream:
            stream.write(json.dumps(data, ensure_ascii=True, separators=(',', ':'),
                                    sort_keys=True, allow_nan=False).encode('ascii'))
            if durable:stream.flush();os.fsync(stream.fileno())
        if os.name == 'nt':
            # Preserve previous complete export if replacement fails.
            try:
                import ctypes
            except ImportError:
                # Some embedded runtimes lack ctypes; rename with backup.
                backup = path + '.bak'
                if os.path.exists(backup):
                    os.remove(backup)
                if os.path.exists(path):
                    os.rename(path, backup)
                try:
                    os.rename(temp, path)
                except Exception:
                    if os.path.exists(backup) and not os.path.exists(path):
                        os.rename(backup, path)
                    raise
                if os.path.exists(backup):
                    os.remove(backup)
            else:
                move = ctypes.windll.kernel32.MoveFileExW
                move.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_ulong]
                move.restype = ctypes.c_int
                if not move(text_type(temp), text_type(path), 1):
                    raise OSError('MoveFileExW failed: %s' % ctypes.GetLastError() if hasattr(ctypes, 'GetLastError') else 'MoveFileExW failed')
        else:
            os.rename(temp, path)
    finally:
        if os.path.exists(temp):
            try:
                os.remove(temp)
            except OSError:
                pass



def config():
    roots=[os.getcwd(),os.path.dirname(os.getcwd())]
    try:
        import ResMgr
        roots.extend([ResMgr.appDirectory(),os.path.dirname(os.path.normpath(ResMgr.appDirectory()))])
    except Exception: pass
    for root in roots:
        try:
            version=None
            for el in ET.parse(os.path.join(root,'version.xml')).getroot().iter():
                if el.tag.lower() in ('version','versionname','clientversion') and el.text:
                    m=re.search(r'\d+\.\d+\.\d+\.\d+',el.text)
                    if m:version=m.group(0);break
            if not version:continue
            path=os.path.join(root,'mods',version,'quartermaster_ultralite.ini')
            if not os.path.isfile(path):continue
            p=configparser.RawConfigParser()
            with io.open(path,'r',encoding='utf-8-sig') as stream:
                if hasattr(p,'read_file'):p.read_file(stream)
                else:p.readfp(stream)
            dest=p.get('Connector','ultralite_path')
            region=p.get('Connector','region')
            token=p.get('Connector','installation')
            if not os.path.isabs(dest) or not os.path.isdir(dest) or region not in ('eu','na','asia') or not re.match(r'^[a-f0-9]{32}$',token):raise ValueError('Invalid Ultra Lite configuration')
            return dest,region,token,version
        except (IOError,OSError):continue
    raise ValueError('Ultra Lite connector.ini not found')

def account_key(player):
    dbid=int(player.databaseID)
    if dbid<=0:raise ValueError('No valid account')
    return hashlib.sha256(('wot-local:'+str(dbid)).encode('ascii')).hexdigest()[:24]

def account_name(player):
    # The live PlayerAccount nickname; never substitute the internal account ID.
    try:
        name=player.name
        if isinstance(name,bytes):name=name.decode('utf-8')
        if not isinstance(name,text_type) or not 0<len(name)<=64 or not name.strip():return None
        if any(ord(c)<32 or 127<=ord(c)<=159 for c in name):return None
        return name
    except Exception:return None

# Reuse Full's synced cache.items.stats field names and integer/boolean semantics.
try: integer_types=(int,long)
except NameError: integer_types=(int,)
RESOURCE_FIELDS=(('credits','credits'),('gold','gold'),('bonds','crystal'),('free_xp','freeXP'))
def account_resources(cache):
    data=dict((k,None) for k in ('credits','gold','bonds','free_xp','premium','premium_expiry'))
    try:
        stats=cache.items.stats
        if not stats.isSynced():return data
    except Exception:return data
    def number(attr):
        try:
            value=getattr(stats,attr)
            if isinstance(value,integer_types) and not isinstance(value,bool) and 0<=value<=9007199254740991:return int(value)
        except Exception:pass
        return None
    for key,attr in RESOURCE_FIELDS:data[key]=number(attr)
    try:
        value=stats.isPremium
        if isinstance(value,bool):data['premium']=value
    except Exception:pass
    if data['premium'] is True:data['premium_expiry']=number('activePremiumExpiryTime')
    return data

def selected_tank(current):
    if not current.isPresent():return None
    veh=current.item
    tank_id=int(veh.intCD)
    if tank_id<=0:raise ValueError('Invalid selected tank')
    name=veh.userName
    if not isinstance(name,text_type):name=name.decode('utf-8','replace') if isinstance(name,bytes) else text_type(name)
    return {'tank_id':tank_id,'name':name[:256]}

# Full alpha uses synced inventory.getInvIDsIterator/getVehicle and stats.
# A failed/partial collection never asserts that a vehicle was sold.
MAX_TANKS=5000
MAX_GARAGE_BYTES=8*1024*1024
MAX_BATCH=32
SCAN_INTERVAL=60.0

def natural(v, low=0, high=9007199254740991):
    if isinstance(v,integer_types) and not isinstance(v,bool) and low<=v<=high:
        return int(v)
    raise ValueError('Invalid integer')

def printable(v):
    if isinstance(v,bytes):v=v.decode('utf-8','replace')
    if not isinstance(v,text_type) or not 0<len(v)<=128 or not v.strip() or any(ord(c)<32 or 127<=ord(c)<=159 for c in v):
        raise ValueError('Invalid name')
    return v

def boolean(v):
    if not isinstance(v,bool):raise ValueError('Invalid boolean')
    return v

def optional(fn):
    try:return fn()
    except Exception:return None

def item_row(item, shell=False):
    if item is None:return None
    row={'id':natural(item.intCD,1,0xffffffff),'name':optional(lambda:printable(item.userName))}
    if shell:row['count']=optional(lambda:natural(item.count,0,1000000))
    return row

def installed(veh, attr):
    seq=getattr(veh,attr).installed
    if len(seq)>32:raise ValueError('Slot limit')
    return [item_row(item,attr=='shells') for item in seq]

def vehicle_xp(stats,veh):
    if not stats.isSynced():raise ValueError('Stats not synced')
    xps=stats.vehiclesXPs
    if not isinstance(xps,dict):raise ValueError('XP map unavailable')
    cd=natural(veh.intCD,1,0xffffffff)
    if cd in xps:return natural(xps[cd])
    if natural(veh.invID,1)>0:return natural(veh.xp)

def owned_row(items,inv):
    veh=items.getVehicle(inv)
    if natural(veh.invID,1,0xffffffff)!=inv:raise ValueError('Inventory identity mismatch')
    row={'inventory_id':inv,'tank_id':natural(veh.intCD,1,0xffffffff)}
    for key,attr,convert in (
        ('name','userName',printable),('tier','level',lambda v:natural(v,1,20)),
        ('nation_id','nationID',lambda v:natural(v,0,31)),('vehicle_class','type',printable),
        ('elite','isElite',boolean),('premium','isPremium',boolean),
        ('collector','isCollectible',boolean),('rental','isRented',boolean)):
        row[key]=optional(lambda attr=attr,convert=convert:convert(getattr(veh,attr)))
    row['xp']=optional(lambda:vehicle_xp(items.stats,veh))
    row['modules']=optional(lambda:{a:item_row(getattr(veh,a)) for a in ('gun','turret','engine','chassis','radio','fuelTank')})
    for attr,key in (('optDevices','equipment'),('shells','ammunition'),('consumables','consumables')):
        row[key]=optional(lambda attr=attr:installed(veh,attr))
    return row

def owned_ids(items):
    if not items.inventory.isSynced():raise ValueError('Inventory not synced')
    ids=[]
    for v in items.inventory.getInvIDsIterator():
        ids.append(natural(v,1,0xffffffff))
        if len(ids)>MAX_TANKS:raise ValueError('Garage limit')
    if len(set(ids))!=len(ids):raise ValueError('Duplicate inventory identity')
    return tuple(sorted(ids))


# Adapted from Full alpha 0.1.12's read-only Probe, research, named crew,
# shop, blueprints and inventory readers. No battle or reference scan code.
import math

MAX_SECTIONS_BYTES=16*1024*1024
MAX_DOMAIN_BYTES=4*1024*1024
MAX_PRIORITY_TANKS=8
MAX_PRIORITY_CREW=32
MAX_PRIORITY_ITEMS=64
DEPOT_TYPES=('CHASSIS','TURRET','GUN','ENGINE','FUEL_TANK','RADIO','OPTIONALDEVICE',
             'SHELL','EQUIPMENT','CREW_BOOKS','DEMOUNT_KIT')

def plain(v, depth=0):
    if depth>16:raise ValueError('Data nesting limit')
    if v is None or isinstance(v,(bool,)+integer_types):return v
    if isinstance(v,float):
        if math.isnan(v) or math.isinf(v):raise ValueError('Nonfinite number')
        return v
    if isinstance(v,(bytes,text_type)):
        if len(v)>4096:raise ValueError('Text limit')
        return v.decode('utf-8','replace') if isinstance(v,bytes) else v
    if hasattr(v,'_asdict'):return plain(v._asdict(),depth+1)
    if isinstance(v,dict):
        if len(v)>20000:raise ValueError('Mapping limit')
        return {text_type(k):plain(x,depth+1) for k,x in v.items()}
    if isinstance(v,(list,tuple,set,frozenset)):
        if len(v)>20000:raise ValueError('Sequence limit')
        return [plain(x,depth+1) for x in v]
    raise ValueError('Unsupported value')

class Probe(object):
    def __init__(self):self.errors={}
    def get(self,key,fn):
        try:return plain(fn())
        except Exception as exc:
            if len(self.errors)<256:self.errors[key]=type(exc).__name__
            return None
    def attrs(self,obj,names,prefix):
        return {n:self.get(prefix+'.'+n,lambda n=n:getattr(obj,n)) for n in names.split()}

def synced(items,*names):
    for name in names:
        if not getattr(items,name).isSynced():raise ValueError('Requester not synced')

def skill_row(skill,p,path):
    if skill is None:return None
    if isinstance(skill,(text_type,bytes)):return {'name':plain(skill)}
    return p.attrs(skill,'name level',path)

def crew_row(tm,p,path):
    row=p.attrs(tm,'invID fullUserName nationID role combinedRoles vehicleInvID vehicleSlotIdx isInTank isDismissed roleLevel skillsLevels skillsCount maxSkillsCount newSkillsCount newFreeSkillsCount selectedFreeSkillsCount freeSkillsNames bonusSkillsCountByRole bonusSkillsLevels bonusSlotsLevels newBonusSkillsCountByRole currentVehicleSkillsEfficiency',path)
    row['native_vehicle_id']=p.get(path+'.native_vehicle_id',lambda:tm.vehicleNativeDescr.type.compactDescr)
    row['free_crew_xp']=p.get(path+'.free_crew_xp',lambda:tm.descriptor.freeXP)
    row['skills_efficiency']=p.get(path+'.skills_efficiency',lambda:tm.descriptor.skillsEfficiency)
    row['next_skill_xp_cost']=p.get(path+'.next_skill_xp_cost',lambda:tm.getNextSkillXpCost())
    row['skills']=p.get(path+'.skills',lambda:[skill_row(s,p,path+'.skill') for s in tm.skills])
    row['bonus_skills']=p.get(path+'.bonus_skills',lambda:{role:[skill_row(s,p,path+'.bonus') for s in seq] for role,seq in tm.bonusSkills.items()})
    return row

def money_row(m):
    if m is None:return None
    return {k:m.get(k) for k in ('credits','gold','crystal','eventCoin','bpcoin','equipCoin')}

def price_row(item,p,path):
    row=p.attrs(item,'intCD userName itemTypeName inventoryCount',path)
    row['buy']=p.get(path+'.buy',lambda:money_row(item.buyPrices.itemPrice.price))
    row['default_buy']=p.get(path+'.default_buy',lambda:money_row(item.buyPrices.itemPrice.defPrice))
    return row

def equipment_removal_quote(items,veh,device):
    if device.mayRemove(veh)[0] is not True:return None
    # getRemovalPrice returns the native currency for standard, improved,
    # bounty and experimental items. Never destroy equipment.
    free=device.isRemovable
    if type(free) is not bool:raise ValueError('Removal eligibility unavailable')
    price=money_row(device.getRemovalPrice(items).price)
    kit=device.canUseDemountKit
    if type(kit) is not bool:raise ValueError('Kit eligibility unavailable')
    return {'id':natural(device.intCD,1,0xffffffff),'free':free,'kit':kit,'cost':price}

def field_modification_state(veh):
    """Read-only current garage progression model, never calls purchase/actions.
    Native interface cross-checked against EU Vehicle.postProgression,
    PostProgressionItem.iterUnorderedSteps and PostProgressionStepItem.isReceived.
    A received step is already paid; merely unlocked means available to buy.
    Missing APIs or incomplete rows fail the entire observation, not a zero.
    """
    model=veh.postProgression
    if not boolean(model.isDefined()) or not boolean(model.isExists()):
        return None
    received=[];choices={};seen=set()
    for step in model.iterUnorderedSteps():
        sid=natural(step.stepID,1,65535)
        if sid in seen or len(seen)>=128:raise ValueError('Invalid native field tree')
        seen.add(sid)
        if boolean(step.isRestricted()):continue
        if not boolean(step.isReceived()):continue
        received.append(sid)
        action=step.action
        if boolean(action.isMultiAction()) and boolean(action.isPurchased()):
            mod=action.getPurchasedModification()
            if mod is None:raise ValueError('Missing purchased field choice')
            choices[text_type(sid)]=printable(mod.getTechName())
    if not seen:raise ValueError('Missing native field steps')
    return {'unlocked_steps':sorted(received),'choices':choices,
            'active':boolean(model.isActive(veh)),'role_slot_active':boolean(model.isRoleSlotActive(veh))}

def configuration_row(items,inv,p):
    veh=items.getVehicle(inv)
    if natural(veh.invID,1,0xffffffff)!=inv:raise ValueError('Inventory identity mismatch')
    row=owned_row(items,inv)
    row['equipment_removals']=p.get('equipment_removals',lambda:[p.get('equipment_removal.'+text_type(i),lambda d=d:equipment_removal_quote(items,veh,d)) if d is not None else None for i,d in enumerate(veh.optDevices.installed)])
    row['crew_slots']=p.get('crew_slots',lambda:[{'slot':slot,'crew_id':tm.invID if tm else None} for slot,tm in veh.crew])
    row['shells_layout']=p.get('shells_layout',lambda:[{'intCD':s.intCD,'count':s.count} for s in veh.shells.layout if s is not None])
    row['unlock_edges']=p.get('unlock_edges',lambda:veh.descriptor.type.unlocksDescrs)
    row['ammo_capacity']=p.get('ammo_capacity',lambda:veh.descriptor.gun.maxAmmo)
    row['equipment_slots']=p.get('equipment_slots',lambda:[
        {'index':i,'slot':p.attrs(veh.optDevices.getSlot(i).item,'slotID categories','slot'),
         'dynamic':p.get('slot_dynamic',lambda i=i:veh.optDevices.getSlot(i).isDynamic)}
        for i in range(len(veh.optDevices.installed))])
    row['field_modification_status']=p.get('field_modification_status',lambda:field_modification_state(veh))
    return row

def blueprint_creation_quotes(items, cd, level, xp, applied):
    """Native server-configured conversion prices and rounding, read-only.
    Every cumulative alternative consumes the recorded stock at most once.
    The desktop chooses a prefix exclusively for its active final target.
    """
    synced(items,'blueprints')
    b=items.blueprints
    if not b.isBlueprintsAvailable() or cd in items.stats.unlocks:return []
    data=b.getBlueprintData(cd,level)
    if data is None or not data.canConvert:return []
    filled,total=map(natural,b.getBlueprintCount(cd,level))
    national,universal=map(natural,b.getRequiredIntelligenceAndNational(level))
    if not national or not universal or not 0<=filled<total<=64:return []
    maximum=min(natural(b.getConvertibleFragmentCount(cd,level)),total-filled,natural(b.getIntelligenceCount())//universal)
    stock=b.getNationalAllianceFragments(cd,level);required=b.getNationalRequiredOptions(cd,level)
    # National/alliance keys and exact quantities come from the same requester.
    candidates=[]
    for nation,price in required.items():
        if isinstance(price,float) and price.is_integer():price=int(price)
        n=natural(price,1);have=natural(stock.get(nation,0))
        candidates.append((n,natural(nation,0,31),have))
    spent={};out=[];n=0
    for price,nation,have in sorted(candidates):
        for unused in range(min(have//price,maximum-n)):
            n+=1;key=text_type(nation);spent[key]=spent.get(key,0)+price
            discount=b.getBlueprintDiscount(cd,level,filled+n)
            adjusted=natural(b.calculateCost(xp,discount))
            if adjusted>applied:raise ValueError('Invalid creation discount')
            out.append({'fragments':n,'universal':n*universal,'national':dict(spent),'xp':adjusted})
        if n==maximum:break
    return out

def research_quotes(items,veh,p):
    """Full's exact native blueprint cost calculation for immediate source.
    Creation alternatives use native server configuration; no game write.
    """
    from gui.shared.gui_items import GUI_ITEM_TYPE as T
    from items import getTypeOfCompactDescr
    rows=[]
    for raw in veh.descriptor.type.unlocksDescrs:
        if len(raw)<2 or getTypeOfCompactDescr(raw[1])!=T.VEHICLE:continue
        xp,cd=natural(raw[0]),natural(raw[1],1,0xffffffff)
        item=items.getItemByCD(cd)
        discount=p.get('research.discount.'+text_type(cd),lambda:items.blueprints.getBlueprintDiscount(cd,item.level))
        adjusted=p.get('research.cost.'+text_type(cd),lambda:natural(items.blueprints.calculateCost(xp,discount))) if discount is not None else None
        row={'target_id':cd,'xp_raw':xp,'prerequisite_ids':list(raw[2:]),'blueprint_adjusted_xp':adjusted}
        if adjusted is not None and hasattr(items.blueprints,'getBlueprintData'):
            row['creation']=p.get('research.creation.'+text_type(cd),lambda:blueprint_creation_quotes(items,cd,item.level,xp,adjusted))
        rows.append(row)
        if len(rows)>64:raise ValueError('Research edge limit')
    return rows

def research(items,p):
    synced(items,'stats')
    ids=p.get('unlocks',lambda:sorted(items.stats.unlocks))
    out={'unlocked_item_ids':ids,'initial_unlocks':p.get('initial_unlocks',lambda:sorted(items.stats.initialUnlocks))}
    def classified(vehicle):
        from gui.shared.gui_items import GUI_ITEM_TYPE
        from items import getTypeOfCompactDescr
        if ids is None:raise ValueError('Unlocks unavailable')
        return [i for i in ids if (getTypeOfCompactDescr(i)==GUI_ITEM_TYPE.VEHICLE if vehicle else getTypeOfCompactDescr(i) in GUI_ITEM_TYPE.VEHICLE_MODULES)]
    out['unlocked_vehicle_ids']=p.get('unlocked_vehicle_ids',lambda:classified(True))
    out['unlocked_module_ids']=p.get('unlocked_module_ids',lambda:classified(False))
    return out

def inventory_stock(items,name):
    from gui.shared.gui_items import GUI_ITEM_TYPE as T
    synced(items,'inventory')
    if name=='DEMOUNT_KIT':
        synced(items,'goodies','shop')
        definitions=items.shop.demountKits;owned=items.goodies.goodies
        if not isinstance(definitions,dict) or not definitions or not isinstance(owned,dict):
            raise ValueError('Specialist inventory unavailable')
        raw={k:natural(v.count) for k,v in owned.items() if k in definitions and v.count>0}
    else:raw=items.inventory.getItems(getattr(T,name))
    if not isinstance(raw,dict):raise ValueError('Inventory unavailable')
    return {text_type(natural(k,1,0xffffffff)):natural(v) for k,v in raw.items()}

def blueprints(items,p):
    synced(items,'blueprints')
    b=items.blueprints
    return {'available':p.get('available',lambda:b.isBlueprintsAvailable()),
        'universal_fragments':p.get('universal',lambda:b.getIntelligenceCount()),
        'national_fragments':p.get('national',lambda:b.getAllNationalFragmentsData()),
        'has_fragments':p.get('has_fragments',lambda:b.hasBlueprintsOrFragments()),
        'fragment_cache':p.get('fragment_cache',lambda:b.getCacheValue('cache'))}

def discounts(items,p):
    synced(items,'shop')
    return {'vehicle_discount_ids':p.get('vehicle_discount_ids',lambda:sorted(items.shop.getVehicleDiscountDescriptions().keys())),
        'personal_vehicle_discounts':p.get('personal_vehicle_discounts',lambda:
            {k:{'target':d.target,'resource':d.resource} for k,d in items.shop.personalVehicleDiscounts.items()})}

def bounded_sample(fn,now,limit=MAX_DOMAIN_BYTES):
    p=Probe()
    try:
        data=plain(fn(p))
        if data is None:raise ValueError('Unavailable')
        if len(json.dumps(data,ensure_ascii=True,separators=(',',':'),allow_nan=False))>limit:
            raise ValueError('Domain too large')
        return {'sampled_at':now,'status':'partial' if p.errors else 'ok','data':data,'errors':p.errors}
    except Exception as exc:
        return {'sampled_at':now,'status':'unavailable','data':None,'errors':{'collection':type(exc).__name__}}

def complete_sample(data,now,errors=None,limit=MAX_DOMAIN_BYTES):
    def build(p):
        p.errors.update(dict(sorted((errors or {}).items())[:256]))
        return data
    return bounded_sample(build,now,limit)

def target_vehicle(items,cd,owned):
    veh=items.getItemByCD(cd)
    if natural(veh.intCD,1,0xffffffff)!=cd:raise ValueError('Vehicle identity mismatch')
    inv=optional(lambda:natural(veh.invID,1,0xffffffff))
    if inv in owned:return items.getVehicle(inv)
    return veh

def target_price(items,cd,p):
    item=items.getItemByCD(cd)
    if natural(item.intCD,1,0xffffffff)!=cd:raise ValueError('Item identity mismatch')
    row=price_row(item,p,'price')
    # FittingItem.inventoryCount is populated from inventory.getItems(type, CD).
    # Read that exact synced per-item requester directly rather than a cached
    # item object's default zero. Only a native absent entry is zero.
    if getattr(item,'itemTypeName',None)!='vehicle':
        def watched_stock():
            synced(items,'inventory')
            value=items.inventory.getItems(item.itemTypeID,cd)
            return 0 if value is None else natural(value)
        row['inventoryCount']=p.get('price.inventoryCount',watched_stock)
    row['personal_discount_price']=p.get('personal_discount_price',lambda:money_row(items.shop.getPersonalVehicleDiscountPrice(cd))) if getattr(item,'itemTypeName',None)=='vehicle' else None
    # Blueprint percentage is observed only when the exact vehicle API succeeds.
    row['blueprint_discount_pct']=p.get('blueprint_discount_pct',lambda:items.blueprints.getBlueprintDiscount(cd,item.level)) if getattr(item,'itemTypeName',None)=='vehicle' else None
    return row

def priority_collection(cache,current,context,now,prior_garage=None,previous_ids=None):
    items=cache.items;out={}
    # Ownership membership and resource/research observations are priority-critical.
    ids=optional(lambda:owned_ids(items))
    out['ownership']=complete_sample({'inventory_ids':list(ids)},now) if ids is not None else complete_sample(None,now)
    out['research']=bounded_sample(lambda p:research(items,p),now)
    def combat(p):
        synced(items,'stats')
        raw=items.stats.vehiclesXPs
        if not isinstance(raw,dict):raise ValueError('XP map unavailable')
        return {text_type(natural(k,1,0xffffffff)):natural(v) for k,v in raw.items()}
    out['combat_xp']=bounded_sample(combat,now)
    tanks=list(context['tank_ids'])
    selected=optional(lambda:selected_tank(current))
    if selected and selected['tank_id'] not in tanks:tanks.insert(0,selected['tank_id'])
    configurations={};crew_ids=set(context['crew_ids']);prices=set(context['item_ids'])
    known={r['tank_id']:r['inventory_id'] for r in (prior_garage or []) if r['inventory_id'] in (ids or ())}
    if selected:
        selected_inv=optional(lambda:natural(current.item.invID,1,0xffffffff))
        if selected_inv in (ids or ()):known[selected['tank_id']]=selected_inv
    # Ownership changes are critical: inspect newly acquired IDs immediately
    # in a bounded pass, rather than waiting for the general 60s snapshot.
    if ids is not None and previous_ids is not None:
        added=sorted(set(ids)-set(previous_ids))
        for inv in added[:MAX_BATCH]:
            cd=optional(lambda inv=inv:natural(items.getVehicle(inv).intCD,1,0xffffffff))
            if cd is not None:
                known[cd]=inv
                if cd not in tanks and len(tanks)<MAX_PRIORITY_TANKS+1:tanks.append(cd)

    def config_rows(p):
        if ids is None:raise ValueError('Ownership unavailable')
        for cd in tanks:
            try:
                veh=items.getVehicle(known[cd]) if cd in known else target_vehicle(items,cd,ids)
                inv=optional(lambda:natural(veh.invID,1,0xffffffff))
                prices.add(cd)
                if inv in ids:
                    row=configuration_row(items,inv,p)
                    row['research_quotes']=p.get('research_quotes',lambda:research_quotes(items,veh,p))
                    if row['tank_id']!=cd:raise ValueError('Vehicle identity mismatch')
                    configurations[text_type(cd)]=row
                    for slot in row['crew_slots'] or []:
                        if slot.get('crew_id') is not None:crew_ids.add(slot['crew_id'])
                    for item in (row['modules'] or {}).values():
                        if item:prices.add(item['id'])
                    for field in ('equipment','ammunition','consumables'):
                        for item in row[field] or []:
                            if item:prices.add(item['id'])
                else:
                    # Known catalogue vehicle but not owned; no invented config.
                    configurations[text_type(cd)]={'tank_id':cd,'inventory_id':None,'research_quotes':p.get('research_quotes',lambda:research_quotes(items,veh,p))}
            except Exception as exc:p.errors['vehicle.'+text_type(cd)]=type(exc).__name__
        return configurations
    out['priority_configuration']=bounded_sample(config_rows,now)
    def crew(p):
        synced(items,'inventory')
        members=items.getInventoryTankmen()
        if not isinstance(members,dict) or len(members)>10000:raise ValueError('Crew unavailable')
        results={}
        keys=sorted(crew_ids)
        if len(keys)>MAX_PRIORITY_CREW:
            p.errors['priority_limit']='CrewLimit'
            keys=keys[:MAX_PRIORITY_CREW]
        for key in keys:
            if key in members:
                row=crew_row(members[key],p,'crew.'+text_type(key))
                if row.get('invID')==key:results[text_type(key)]=row
                else:p.errors['crew.'+text_type(key)]='IdentityMismatch'
            else:results[text_type(key)]=None # absent in complete synced membership
        return {'members':results,'roster_ids':sorted(members) if context['watch_roster'] else None}
    out['priority_crew']=bounded_sample(crew,now)
    def quotes(p):
        synced(items,'shop','inventory')
        keys=list(context['item_ids'])+sorted(prices-set(context['item_ids']))
        if len(keys)>MAX_PRIORITY_ITEMS:
            p.errors['priority_limit']='ItemLimit';keys=keys[:MAX_PRIORITY_ITEMS]
        return {text_type(cd):p.get('price.'+text_type(cd),lambda cd=cd:target_price(items,cd,p)) for cd in keys}
    out['priority_prices']=bounded_sample(quotes,now)
    def resource_details(p):
        synced(items,'stats','inventory')
        row=p.attrs(items.stats,'eventCoin bpcoin equipCoin postProgressionXP vehicleSlots tankmenBerthsCount freeTankmenLeft','stats')
        for field in ('eventCoin','bpcoin','equipCoin','postProgressionXP','vehicleSlots','tankmenBerthsCount','freeTankmenLeft'):
            if row[field] is not None:
                try:row[field]=natural(row[field])
                except Exception:row[field]=None;p.errors[field]='UnsupportedField'
        row['blueprints']=p.get('blueprints',lambda:blueprints(items,p))
        row['crew_books']=p.get('crew_books',lambda:inventory_stock(items,'CREW_BOOKS'))
        row['demount_kits']=p.get('demount_kits',lambda:inventory_stock(items,'DEMOUNT_KIT'))
        row['training_costs']=p.get('training_costs',lambda:p.attrs(items.shop,'tankmanCost changeRoleCost freeXPToTManXPRate dropSkillsCost','shop') if items.shop.isSynced() else None)
        return row
    out['other_resources']=bounded_sample(resource_details,now)
    out['discounts']=bounded_sample(lambda p:discounts(items,p),now)
    return account_resources(cache), selected, out


class GeneralCycle(object):
    """Bounded passes. Complete membership is published only after rechecking IDs."""
    def __init__(self):self.reset()
    def reset(self):
        self.active=False;self.next_due=0;self.phase=0
    def begin(self,items,now):
        self.active=True;self.phase=0;self.cursor=0;self.next_due=now+GENERAL_INTERVAL
        self.garage=[];self.configs=[];self.members={};self.depot={}
        self.errors={};self.crew_errors={};self.depot_errors={}
        self.ids=optional(lambda:owned_ids(items))
        self.crew_ids=None
    def step(self,items,current,patch,now):
        results={}
        if not self.active and now>=self.next_due:self.begin(items,now)
        if not self.active:return results
        start=time.time();count=0
        while self.active and count<MAX_BATCH and time.time()-start<0.025:
            count+=1
            if self.phase==0:
                if self.ids is not None and self.cursor<len(self.ids):
                    inv=self.ids[self.cursor];self.cursor+=1
                    try:
                        row=owned_row(items,inv);self.garage.append(row)
                        p=Probe();self.configs.append(configuration_row(items,inv,p))
                        if p.errors:self.errors[text_type(inv)]='PartialFields'
                    except Exception as exc:self.errors['garage']=type(exc).__name__;self.ids=None
                    continue
                valid=self.ids is not None and optional(lambda:owned_ids(items))==self.ids
                if valid:
                    slots=optional(lambda:natural(items.stats.vehicleSlots,0,100000) if items.stats.isSynced() else None)
                    free=optional(lambda:natural(items.inventory.getFreeSlots(slots),0,slots)) if slots is not None else None
                    sel=optional(lambda:natural(current.item.invID,1,0xffffffff) if current.isPresent() else None)
                    garage={'patch':patch,'observed_at':now,'rows':self.garage,'slots':slots,'free':free,'selected':sel if sel in self.ids else None}
                    results['garage']=complete_sample(garage,now,limit=MAX_GARAGE_BYTES)
                    results['configuration']=complete_sample({'rows':self.configs},now,self.errors)
                else:
                    results['garage']=complete_sample(None,now);results['configuration']=complete_sample(None,now)
                self.phase=1;self.cursor=0
                try:
                    synced(items,'inventory');members=items.getInventoryTankmen()
                    if not isinstance(members,dict) or len(members)>10000:raise ValueError('Crew unavailable')
                    self.crew_ids=tuple(sorted(members))
                except Exception:self.crew_ids=None
                continue
            if self.phase==1:
                if self.crew_ids is not None and self.cursor<len(self.crew_ids):
                    key=self.crew_ids[self.cursor];self.cursor+=1
                    try:
                        synced(items,'inventory');tm=items.getInventoryTankmen()[key]
                        p=Probe();self.members[text_type(key)]=crew_row(tm,p,'crew')
                        if p.errors or self.members[text_type(key)].get('isInTank') is None:self.crew_errors[text_type(key)]='PartialFields'
                        if self.members[text_type(key)]['invID']!=key:raise ValueError('Crew identity mismatch')
                    except Exception:self.crew_ids=None
                    continue
                final_ids=optional(lambda:tuple(sorted(items.getInventoryTankmen())) if items.inventory.isSynced() else None)
                if self.crew_ids is not None and final_ids==self.crew_ids:
                    results['crew']=complete_sample({'members':self.members},now,self.crew_errors)
                    # Unknown isInTank is not a verified barracks member.
                    barracks={k:v for k,v in self.members.items() if v.get('isInTank') is False}
                    results['barracks']=complete_sample({'members':barracks},now,self.crew_errors)
                else:
                    results['crew']=complete_sample(None,now);results['barracks']=complete_sample(None,now)
                self.phase=2;self.cursor=0;continue
            if self.phase==2:
                if self.cursor<len(DEPOT_TYPES):
                    name=DEPOT_TYPES[self.cursor];self.cursor+=1
                    try:self.depot[name]=inventory_stock(items,name)
                    except Exception as exc:self.depot[name]=None;self.depot_errors[name]=type(exc).__name__
                    continue
                results['depot']=complete_sample(self.depot,now,self.depot_errors)
                self.active=False
        return results


def empty_context():
    return {'tank_ids':[],'crew_ids':[],'item_ids':[],'watch_roster':False}

def request_context(dest,token,region,key,session,now):
    """Local data refresh only, fenced to exact account/session and short expiry."""
    try:
        path=os.path.join(dest,'priority.json')
        if os.path.getsize(path)>16384:return None
        with open(path,'rb') as f:r=json.loads(f.read(16385).decode('utf-8'))
        if set(r)!=set(('installation','region','account','session','issued_at','tank_ids','crew_ids','item_ids','watch_roster','manual')):return None
        if (r['installation'],r['region'],r['account'],r['session'])!=(token,region,key,session):return None
        if not isinstance(r['issued_at'],(float,)+integer_types) or isinstance(r['issued_at'],bool) or not -5<=now-r['issued_at']<=20:return None
        for field,limit in (('tank_ids',MAX_PRIORITY_TANKS),('crew_ids',MAX_PRIORITY_CREW),('item_ids',MAX_PRIORITY_ITEMS)):
            a=r[field]
            if not isinstance(a,list) or len(a)>limit or len(set(a))!=len(a):return None
            for x in a:natural(x,1,0xffffffff)
        if not isinstance(r['watch_roster'],bool):return None
        if r['manual'] is not None and (not isinstance(r['manual'],text_type) or not re.match(r'^[a-f0-9]{32}\Z',r['manual'])):return None
        return r
    except Exception:return None


class Connector(object):
    def __init__(self):
        self.active=False;self.callback=None;self.cfg=None
        self.session=None;self.revision=0;self.general=GeneralCycle()
        self.reset()
    def reset(self):
        self.account=None;self.samples={};self.resources=None;self.resource_at=None
        self.selected=None;self.username=None;self.next_priority=0;self.context=empty_context()
        self.manual=None;self.manual_complete=None;self.general.reset();self.ownership_ids=None
    def publish(self,status,error=None):
        dest,region,token,version=self.cfg
        self.revision+=1
        garage=status=='garage'
        payload=dict(schema=1,connector_version=VERSION,installation=token,region=region,
            game_version=version,session=self.session,revision=self.revision,heartbeat_at=time.time(),
            status=status,account=self.account if garage else None,username=self.username if garage else None,
            resources=self.resources if garage else None,resource_at=self.resource_at if garage else None,
            selected_tank=self.selected if garage else None,sections={k:v for k,v in self.samples.items() if time.time()-v['sampled_at']<=900} if garage else {},
            manual_ack=self.manual if garage else None,manual_complete=self.manual_complete if garage else None,error=error)
        # Reject oversized domains explicitly; never truncate an inventory snapshot.
        while len(json.dumps(payload,ensure_ascii=True,separators=(',',':'),allow_nan=False))>MAX_SECTIONS_BYTES:
            candidates=[(len(json.dumps(v,ensure_ascii=True)),k) for k,v in payload['sections'].items() if v['data'] is not None]
            if not candidates:raise ValueError('Snapshot size limit')
            k=max(candidates)[1];payload['sections'][k]=complete_sample(None,time.time())
        atomic_write(os.path.join(dest,'connector.json'),payload)
        self.last_publish=time.time();self.last_status=status
    def tick(self):
        self.callback=None
        if not self.active:return
        try:
            from helpers import dependency,isPlayerAccount
            now=time.time()
            if not isPlayerAccount():
                # Lifecycle guard only: no cache, account, inventory or requests read in battle.
                if self.account is not None:self.reset()
                if self.last_status!='outside_garage' or now-self.last_publish>=PRIORITY_INTERVAL:self.publish('outside_garage')
            else:
                from skeletons.gui.shared import IItemsCache
                from CurrentVehicle import g_currentVehicle
                cache=dependency.instance(IItemsCache)
                if cache is None or cache.waitForSync or not cache.isSynced():
                    if self.account is not None:self.reset()
                    if self.last_status!='waiting_for_sync' or now-self.last_publish>=PRIORITY_INTERVAL:self.publish('waiting_for_sync')
                else:
                    player=BigWorld.player();key=account_key(player)
                    if key!=self.account:
                        self.reset();self.account=key
                    dest,region,token,patch=self.cfg
                    req=request_context(dest,token,region,key,self.session,now)
                    context={k:req[k] for k in empty_context()} if req else empty_context()
                    manual=req['manual'] if req else None
                    force=manual is not None and manual!=self.manual
                    if force:
                        self.manual=manual;self.manual_complete=None;self.general.reset()
                    if force or context!=self.context or now>=self.next_priority:
                        self.context=context
                        self.username=account_name(player)
                        prior=self.samples.get('garage',{}).get('data') or {}
                        self.resources,self.selected,samples=priority_collection(cache,g_currentVehicle,context,now,prior.get('rows'),self.ownership_ids)
                        ownership=samples.get('ownership',{}).get('data')
                        new_ids=tuple(ownership['inventory_ids']) if ownership is not None else None
                        if self.ownership_ids is not None and new_ids is not None and new_ids!=self.ownership_ids:
                            self.general.reset()
                        self.ownership_ids=new_ids
                        self.resource_at=now;self.samples.update(samples);self.next_priority=now+PRIORITY_INTERVAL
                        self.publish('garage')
                    updates=self.general.step(cache.items,g_currentVehicle,patch,now)
                    if updates:
                        self.samples.update(updates)
                        if not self.general.active and self.manual is not None:self.manual_complete=self.manual
                        self.publish('garage')
                    elif now-self.last_publish>=PRIORITY_INTERVAL:self.publish('garage')
        except Exception as exc:
            self.reset()
            try:self.publish('error',error=type(exc).__name__)
            except Exception:pass
        finally:
            if self.active:self.callback=BigWorld.callback(INTERVAL,self.tick)
    def start(self):
        if self.active:return
        self.cfg=config();self.session=uuid.uuid4().hex;self.revision=0;self.reset()
        self.active=True
        try:self.publish('starting');self.callback=BigWorld.callback(1.0,self.tick);log('Started v'+VERSION)
        except Exception:self.active=False;raise
    def stop(self):
        self.active=False
        if self.callback is not None:
            try:BigWorld.cancelCallback(self.callback)
            except Exception:pass
        self.callback=None
        if self.cfg:self.publish('stopped')

_connector=Connector()
def init():
    try:_connector.start()
    except Exception as exc:log('Startup failed: '+type(exc).__name__)
def fini():
    try:_connector.stop()
    except Exception as exc:log('Shutdown failed: '+type(exc).__name__)

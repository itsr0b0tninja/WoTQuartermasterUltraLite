"""Garage scheduling tests with simulated game APIs; no game installation needed."""
import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch
import json

FILE=Path(__file__).resolve().parents[1]/"connector-ultralite/mod_wot_quartermaster_ultralite_connector.py"

class ModTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.now=1000.;self.in_garage=False;self.synced=False;self.calls=[];self.cache_reads=0
        player=types.SimpleNamespace(databaseID=456,name="Pilot")
        bw=types.SimpleNamespace(player=lambda:player,callback=lambda *a:1,cancelCallback=lambda *a:None)
        def get_cache(*a):
            self.cache_reads+=1
            return types.SimpleNamespace(waitForSync=not self.synced,isSynced=lambda:self.synced,items=object())
        modules={"BigWorld":bw,"helpers":types.SimpleNamespace(dependency=types.SimpleNamespace(instance=get_cache),isPlayerAccount=lambda:self.in_garage),
                 "skeletons.gui.shared":types.SimpleNamespace(IItemsCache=object),"CurrentVehicle":types.SimpleNamespace(g_currentVehicle=object())}
        self.patcher=patch.dict(sys.modules,modules);self.patcher.start()
        spec=importlib.util.spec_from_file_location("ultralite_test_mod",FILE)
        self.mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.mod)
        self.timepatch=patch.object(self.mod.time,"time",lambda:self.now);self.timepatch.start()
        self.c=self.mod.Connector();self.c.cfg=(self.temp.name,"eu","a"*32,"2.4.2.2")
        self.c.session="b"*32;self.c.active=True;self.c.publish("starting")
        self.real_priority=self.mod.priority_collection
        self.mod.priority_collection=self.priority
        self.c.general.step=lambda *args:{}
    def tearDown(self):self.timepatch.stop();self.patcher.stop();self.temp.cleanup()
    def priority(self,cache,current,context,now,*args):
        self.calls.append((now,context))
        return dict(credits=500,gold=0,bonds=0,free_xp=0,premium=False,premium_expiry=None),None,{}
    def tick(self,n=1):
        self.now+=n;self.c.tick()
    def snapshot(self):return json.loads((Path(self.temp.name)/"connector.json").read_text())
    def test_exact_blueprint_quote(self):
        m=self.mod;veh=types.SimpleNamespace(descriptor=types.SimpleNamespace(type=types.SimpleNamespace(unlocksDescrs=[(100,17,9),(25,20)])))
        bp=types.SimpleNamespace(getBlueprintDiscount=lambda cd,tier:0.5,calculateCost=lambda xp,d:int(xp*(1-d)))
        items=types.SimpleNamespace(blueprints=bp,getItemByCD=lambda cd:types.SimpleNamespace(level=8))
        with patch.dict(sys.modules,{"gui.shared.gui_items":types.SimpleNamespace(GUI_ITEM_TYPE=types.SimpleNamespace(VEHICLE=1)),"items":types.SimpleNamespace(getTypeOfCompactDescr=lambda cd:1 if cd==17 else 2)}):
            self.assertEqual(m.research_quotes(items,veh,m.Probe()),[{"target_id":17,"xp_raw":100,"prerequisite_ids":[9],"blueprint_adjusted_xp":50}])

    def test_native_creation_and_removal_quotes(self):
        m=self.mod
        bp=types.SimpleNamespace(isSynced=lambda:True,isBlueprintsAvailable=lambda:True,
          getBlueprintData=lambda cd,t:types.SimpleNamespace(canConvert=True),
          getBlueprintCount=lambda cd,t:(1,4),getRequiredIntelligenceAndNational=lambda t:(3,10),
          getConvertibleFragmentCount=lambda cd,t:2,getIntelligenceCount=lambda:20,
          getNationalAllianceFragments=lambda cd,t:{5:3,3:6},getNationalRequiredOptions=lambda cd,t:{5:3,3:6.0},
          getBlueprintDiscount=lambda cd,t,n:n*25,calculateCost=lambda raw,discount:raw*(100-discount)//100)
        items=types.SimpleNamespace(blueprints=bp,stats=types.SimpleNamespace(unlocks=set()))
        self.assertEqual(m.blueprint_creation_quotes(items,17,8,100,75),[
            {'fragments':1,'universal':10,'national':{'5':3},'xp':50},
            {'fragments':2,'universal':20,'national':{'5':3,'3':6},'xp':25}])
        device=types.SimpleNamespace(intCD=9,isRemovable=False,canUseDemountKit=True,mayRemove=lambda veh:(True,None),
            getRemovalPrice=lambda proxy:types.SimpleNamespace(price={'gold':10}))
        quote=m.equipment_removal_quote(items,object(),device)
        self.assertEqual(quote['cost']['gold'],10);self.assertTrue(quote['kit'])
        device.mayRemove=lambda veh:(False,'unavailable')
        self.assertIsNone(m.equipment_removal_quote(items,object(),device))

    def test_field_readback_distinguishes_received_available_and_purchased_pair(self):
        m=self.mod
        def step(i,received,pair=None,restricted=False):
            action=types.SimpleNamespace(isMultiAction=lambda:pair is not None,isPurchased=lambda:bool(pair),
                getPurchasedModification=lambda:types.SimpleNamespace(getTechName=lambda:pair))
            return types.SimpleNamespace(stepID=i,isRestricted=lambda:restricted,isReceived=lambda:received,action=action)
        model=types.SimpleNamespace(isDefined=lambda:True,isExists=lambda:True,
            iterUnorderedSteps=lambda:[step(1,True),step(2,True,'scout_option'),step(3,False),step(4,True,restricted=True)],
            isActive=lambda veh:True,isRoleSlotActive=lambda veh:False)
        veh=types.SimpleNamespace(postProgression=model)
        self.assertEqual(m.field_modification_state(veh),{'unlocked_steps':[1,2],'choices':{'2':'scout_option'},'active':True,'role_slot_active':False})
        model.iterUnorderedSteps=lambda:[step(1,False)]
        self.assertEqual(m.field_modification_state(veh)['unlocked_steps'],[])
        model.iterUnorderedSteps=lambda:[step(1,True),step(1,True)]
        probe=m.Probe()
        self.assertIsNone(probe.get('field_modification_status',lambda:m.field_modification_state(veh)))
        self.assertTrue(probe.errors)
        model.isDefined=lambda:False
        self.assertIsNone(m.field_modification_state(veh))

    def test_watched_stock_reads_native_synced_count(self):
        m=self.mod
        item=types.SimpleNamespace(intCD=17,userName="Shell",itemTypeName="shell",itemTypeID=5,inventoryCount=999,
            buyPrices=types.SimpleNamespace(itemPrice=types.SimpleNamespace(price={"credits":10},defPrice={"credits":10})))
        seen=[]
        inventory=types.SimpleNamespace(isSynced=lambda:True,getItems=lambda kind,cd:seen.append((kind,cd)) or 3)
        items=types.SimpleNamespace(inventory=inventory,getItemByCD=lambda cd:item)
        self.assertEqual(m.target_price(items,17,m.Probe())["inventoryCount"],3)
        self.assertEqual(seen,[(5,17)])
        inventory.getItems=lambda *args:None
        self.assertEqual(m.target_price(items,17,m.Probe())["inventoryCount"],0)
        inventory.isSynced=lambda:False
        self.assertIsNone(m.target_price(items,17,m.Probe())["inventoryCount"])

    def test_garage_only_priority_and_resume(self):
        self.tick(30);self.assertEqual(self.cache_reads,0);self.assertEqual(self.calls,[])
        self.assertEqual(self.snapshot()["status"],"outside_garage")
        self.in_garage=True;self.tick();self.assertEqual(self.calls,[])
        self.synced=True;self.tick();self.assertEqual(len(self.calls),1)
        self.tick(4);self.assertEqual(len(self.calls),1)
        self.tick();self.assertEqual(len(self.calls),2)
        self.in_garage=False;self.tick();self.assertIsNone(self.snapshot()["account"]);self.assertEqual(self.snapshot()["sections"],{})
        self.in_garage=True;self.tick();self.assertEqual(len(self.calls),3)
    def test_request_fencing_and_ack(self):
        self.in_garage=self.synced=True;self.tick()
        r=dict(installation="a"*32,region="eu",account=self.c.account,session="b"*32,issued_at=self.now,
               tank_ids=[7],crew_ids=[8],item_ids=[9],watch_roster=True,manual="c"*32)
        p=Path(self.temp.name)/"priority.json";p.write_text(json.dumps(r))
        self.tick();self.assertEqual(self.calls[-1][1]["tank_ids"],[7]);self.assertEqual(self.snapshot()["manual_ack"],"c"*32)
        r["session"]="d"*32;p.write_text(json.dumps(r))
        self.assertIsNone(self.mod.request_context(self.temp.name,"a"*32,"eu",self.c.account,"b"*32,self.now))
    def test_real_collectors_empty_synced_inventory(self):
        from src.core.connector import validate_snapshot
        m=self.mod
        stats=types.SimpleNamespace(isSynced=lambda:True,credits=500,gold=1,crystal=2,freeXP=3,
          isPremium=False,vehiclesXPs={},unlocks=set(),initialUnlocks=set(),
          eventCoin=0,bpcoin=0,equipCoin=0,postProgressionXP=0,vehicleSlots=10,tankmenBerthsCount=16,freeTankmenLeft=16)
        inventory=types.SimpleNamespace(isSynced=lambda:True,getInvIDsIterator=lambda:[],getFreeSlots=lambda slots:slots)
        shop=types.SimpleNamespace(isSynced=lambda:True,getVehicleDiscountDescriptions=lambda:{},personalVehicleDiscounts={})
        items=types.SimpleNamespace(stats=stats,inventory=inventory,shop=shop,getInventoryTankmen=lambda:{})
        current=types.SimpleNamespace(isPresent=lambda:False)
        resource,selected,sections=self.real_priority(types.SimpleNamespace(items=items),current,m.empty_context(),self.now)
        self.assertEqual(resource["credits"],500)
        self.assertEqual(sections["ownership"]["data"],{"inventory_ids":[]})
        self.assertEqual(sections["combat_xp"]["data"],{})
        self.c.account="d"*24;self.c.username="Pilot";self.c.resources=resource;self.c.resource_at=self.now
        self.c.selected=selected;self.c.samples=sections;self.c.publish("garage")
        validate_snapshot(self.snapshot(),"a"*32,"eu",self.now)

    def test_general_batch_and_60_seconds(self):
        m=self.mod
        m.owned_ids=lambda items:tuple(range(1,71))
        m.owned_row=lambda items,inv:{"inventory_id":inv,"tank_id":inv}
        m.configuration_row=lambda items,inv,p:{"inventory_id":inv,"tank_id":inv}
        m.inventory_stock=lambda items,name:{}
        items=types.SimpleNamespace(inventory=types.SimpleNamespace(isSynced=lambda:True,getFreeSlots=lambda x:1),
            stats=types.SimpleNamespace(isSynced=lambda:True,vehicleSlots=71),getInventoryTankmen=lambda:{})
        current=types.SimpleNamespace(isPresent=lambda:False)
        g=m.GeneralCycle()
        self.assertEqual(g.step(items,current,"2.4.2.2",self.now),{})
        self.assertEqual(len(g.garage),32)
        self.assertEqual(g.step(items,current,"2.4.2.2",self.now+1),{})
        data=g.step(items,current,"2.4.2.2",self.now+2)
        self.assertEqual(len(data["garage"]["data"]["rows"]),70)
        self.assertFalse(g.active);self.assertEqual(g.step(items,current,"2.4.2.2",self.now+59),{})
        g.step(items,current,"2.4.2.2",self.now+60);self.assertTrue(g.active)

if __name__=="__main__":unittest.main()

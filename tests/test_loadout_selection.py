import unittest
from src.core.loadout_selection import choose_build,build_order,family
from src.core.configuration import observed_fields

def item(i,name,fam,val,cat=[]):
 return dict(id=i,name=name,internal=name,family=fam,category="equipment",count=1,tags=[],categories=cat,effects=[dict(type="mul",name="vehicleCircularVisionRadius",value=val,specValue=1.115 if cat else val)])
def row(items,usage,wr):
 return dict(items=items,usage_pct=usage,adjusted_wr_pp=wr,battles=100)
class LoadoutTests(unittest.TestCase):
 def test_positive_compatibility_and_fallback(self):
  items=[item(1,"coatedOptics_tier1","coatedOptics_tier1",1.1,["stealth"]),item(2,"trophyUpgradedCoatedOptics","coatedOptics",1.125),item(3,"deluxCoatedOptics","coatedOptics",1.135)]
  entries=[dict(slot=0,item_id=i,category="equipment",allowed=True) for i in (1,2,3)]
  rows=[row(["unknown"],100,1),row(["coatedOptics"],80,-1),row(["coatedOptics"],20,.01)]
  r,b=choose_build({"rows":rows},items,entries,{}, {0:["stealth"]},"equipment")
  self.assertEqual(r["usage_pct"],20)
  self.assertEqual(list(build_order(b))[0][0]["id"],3)
  r,_=choose_build({"rows":rows[:2]},items,entries,{},{},"equipment")
  self.assertEqual(r["adjusted_wr_pp"],-1)
  self.assertEqual(family(item(4,"modernizedFoo1","coatedOptics",1.2)),"modernizedFoo")
 def test_fields_only_exact_ids(self):
  c=dict(name="role_pair_1",effects=[],cost={"credits":150})
  plan=dict(steps=[dict(id=1,type="pair_modification",choices=[c],choice=None)],credits=0,xp=0,effects=[])
  self.assertIsNone(observed_fields(plan,{"rows":[row(["unknown"],90,1)]}))
  self.assertEqual(observed_fields(plan,{"rows":[row(["role_pair_1"],20,.5)]})["usage_pct"],20)
  self.assertEqual(plan["credits"],150)

 def test_exact_variant_and_display_identity(self):
  items=[item(1,"tankRammer_tier1","tankRammer",1.1),item(2,"coatedOptics_tier1","coatedOptics",1.1)]
  items[0]["name"]="Gun Rammer Class 1"
  entries=[dict(slot=0,item_id=1,category="equipment",allowed=True)]
  r=dict(row(["Gun Rammer Class 1"],80,.5),item_keys=["tankRammer_tier1"])
  self.assertEqual(choose_build({"rows":[r]},items,entries,{},{}, "equipment")[1][0][0]["id"],1)
  r["item_keys"]=["unrecognised"]
  r["items"]=["Gun Rammer"]
  self.assertTrue(choose_build({"rows":[r]},items,entries,{},{}, "equipment")[1])
  r["items"]=["Unknown equipment"]
  self.assertFalse(choose_build({"rows":[r]},items,entries,{},{}, "equipment")[1])
 def test_tomato_rammer_icon_maps_to_native_family(self):
  items=[item(1,"tankRammer_tier1","tankRammer",1.1)]
  entries=[dict(slot=0,item_id=1,category="equipment",allowed=True)]
  r=dict(row(["rammer"],27.94,1.06),item_keys=["rammer"])
  self.assertEqual(choose_build({"rows":[r]},items,entries,{},{},"equipment")[1][0][0]["id"],1)
  self.assertFalse(choose_build({"rows":[r]},items,[],{},{},"equipment")[1])
 def test_role_field_recommendation_without_statistics(self):
  from src.core.field_advice import recommend_fields
  from src.ui.presentation import field_sections
  v=dict(**{"class":"mediumTank"},game_tags=["role_MT_universal"])
  def choice(n,value):
   return dict(name=n,effects=[dict(name="vehicleGunShotFullDispersion",type="mul",value=value)],cost={"credits":15000})
  plan=dict(status="reference_plan",steps=[dict(id=202,level=4,type="pair_modification",choices=[choice("raw1",1.02),choice("raw2",.98)],choice=None,cost={"xp":0})],credits=0,xp=20000,effects=[])
  recommend_fields(plan,v)
  self.assertEqual(plan["steps"][0]["choice"]["name"],"raw2")
  self.assertEqual(plan["credits"],15000)
  text=str(field_sections({"field_plan":plan}))
  self.assertIn("Level 4",text);self.assertIn("Option 2",text);self.assertIn("-2% gun dispersion",text)
  self.assertNotIn("202",text);self.assertNotIn("raw2",text)
 def test_disabled_field_icon_is_not_selection(self):
  c=dict(name="x",effects=[],cost={"credits":5})
  p=dict(steps=[dict(id=1,type="pair_modification",choices=[c],choice=None)],credits=0,xp=0,effects=[])
  self.assertIsNone(observed_fields(p,{"rows":[dict(row(["x"],20,.2),disabled_indices=[0])]}))

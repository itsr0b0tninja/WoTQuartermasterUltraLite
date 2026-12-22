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

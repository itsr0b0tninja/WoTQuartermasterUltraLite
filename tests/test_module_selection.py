import unittest
from src.core.module_selection import select_modules,gun_ammo_match

def candidate(gun,**attrs):
    return {"modules":{"chassis":1,"engine":2,"radio":3,"fuelTank":4,"turrets":[[5,gun]]},"attrs":attrs}
class ModuleSelectionTests(unittest.TestCase):
    def test_role_and_tradeoffs(self):
        v={"class":"lightTank","tier":8,"game_tags":["role_LT_scout"]}
        base=candidate(6,still=20,moving=20,view=400,power=20)
        a=candidate(7,still=21,moving=20,view=399,power=20)
        b=candidate(8,still=20,moving=20,view=410,power=21)
        opts=[base,a,b]
        self.assertEqual(select_modules(v,opts,(1,2,3,4,5,6),"Minimal"),[])
        self.assertEqual(select_modules(v,opts,(1,2,3,4,5,6),"Optimal"),[select_modules(v,opts,(1,2,3,4,5,6),"Best")[1]])
        best=select_modules(v,opts,(1,2,3,4,5,6),"Best")
        self.assertEqual(best[0]["tradeoffs"],["view"])
        self.assertEqual(best[1]["improvements"],["view","power"])
    def test_gun_evidence_requires_unique(self):
        obs=lambda v:{"value":v,"status":"observed"}
        def gun(i):return {"compactDescr":obs(i),"maxAmmo":obs(30),"shots":[{"shell":{"kind":obs("ARMOR_PIERCING")}}]}
        pro={"ammo":[{"type":"AP","count":30}]}
        n={"turret_groups":[[{"guns":[gun(1)]}]]}
        self.assertEqual(gun_ammo_match(n,pro),1)
        n["turret_groups"][0][0]["guns"].append(gun(2))
        self.assertIsNone(gun_ammo_match(n,pro))

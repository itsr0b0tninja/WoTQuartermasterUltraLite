import tempfile,unittest
from src.core.statistics_cache import StatisticsCache,TTL
from src.core.official_roles import resolve
from src.core.tomato_dom import EvidenceUnavailable
def setup_data(tank):
    return {"tank_id":tank,"region":"EU","tables":{"Equipment (In-game)":{"rows":[{"items":["optics"],"usage_pct":50.0,"battles":123,"adjusted_wr_pp":0.1}]}},"gaps":[]}
class CacheTests(unittest.TestCase):
    def test_on_demand_independence_and_stale(self):
        with tempfile.TemporaryDirectory() as root:
            now=[100000.]; calls=[]
            def fetch(tank,kind):
                calls.append((tank,kind))
                return {"tank_id":tank,"region":"EU","differential_pp":0.0,"period_days":30,"cohort":"52–56%"} if kind=="stats" else setup_data(tank)
            cache=StatisticsCache(root,lambda:now[0])
            self.assertEqual(calls,[])
            self.assertEqual(cache.demand(1,"stats",fetch).data["differential_pp"],0)
            now[0]+=1
            cache.demand(1,"loadouts",fetch)
            cache=StatisticsCache(root,lambda:now[0])
            cache.demand(1,"stats",fetch)
            self.assertEqual(len(calls),2)
            now[0]+=TTL-1
            def fail(*_):raise EvidenceUnavailable("offline")
            self.assertEqual(cache.demand(1,"stats",fail).status,"stale")
            self.assertEqual(cache.demand(1,"loadouts",fail).status,"fresh")
            self.assertEqual(cache.demand(2,"stats",fail).status,"missing")
            self.assertEqual(cache.demand(1,"stats",fetch).status,"fresh")
            self.assertEqual(len(calls),3)
    def test_partial_refresh_preserves_old(self):
        with tempfile.TemporaryDirectory() as root:
            now=[1];c=StatisticsCache(root,lambda:now[0]);d=setup_data(9)
            c.demand(9,"loadouts",lambda *_:d)
            now[0]+=TTL
            r=c.demand(9,"loadouts",lambda *_:{**d,"gaps":["Crew"]})
            self.assertEqual(r.status,"stale");self.assertEqual(r.data,d)
    def test_wrong_identity_and_invalid_metric(self):
        with tempfile.TemporaryDirectory() as root:
            c=StatisticsCache(root)
            for d in ({"tank_id":2,"region":"EU"},{"tank_id":1,"region":"EU","differential_pp":float("nan"),"period_days":30,"cohort":"52–56%"}):
                self.assertEqual(c.demand(1,"stats",lambda *_:d).status,"missing")
    def test_malformed_setup_and_overlap(self):
        with tempfile.TemporaryDirectory() as root:
            c=StatisticsCache(root);calls=[]
            def fetch(tank,kind):
                calls.append(tank);return setup_data(tank)
            for tank in (1,2,2,3):self.assertEqual(c.demand(tank,"loadouts",fetch).status,"fresh")
            self.assertEqual(calls,[1,2,3])
            malformed=setup_data(4);malformed["tables"]["Equipment (In-game)"]["rows"][0]["usage_pct"]=float("nan")
            self.assertEqual(c.demand(4,"loadouts",lambda *_:malformed).status,"missing")
            self.assertEqual(c.demand(4,"pro-loadouts",lambda *_:{"tank_id":4,"region":"EU","ammo":[{"type":"AP","count":-1}]}).status,"missing")
    def test_official_roles(self):
        t={"class":"lightTank","tier":10,"game_tags":["role_LT_scout"]}
        self.assertEqual(resolve(t).role,"Scout")
        self.assertEqual(resolve(t|{"game_tags":[]}).status,"missing")
        self.assertEqual(resolve(t|{"game_tags":[],"tier":5}).status,"class-only")
        self.assertEqual(resolve(t|{"game_tags":["role_HT_assault"]}).status,"unknown")
        self.assertEqual(resolve(t|{"game_tags":["role_LT_scout","role_LT_support"]}).status,"ambiguous")
        self.assertEqual(resolve({"class":"SPG","tier":6,"game_tags":["role_SPG"]}).role,"SPG")
if __name__=="__main__":unittest.main()

class ActualRoleCoverage(unittest.TestCase):
    def test_all_reference_roles(self):
        import os
        from pathlib import Path
        import json
        from collections import Counter
        from src.core.qmpack import Pack
        from src.core.compatibility import projection
        manifest=os.environ.get("ULTRALITE_TEST_MANIFEST")
        if not manifest:self.skipTest("Official package fixture not supplied")
        p=Path(manifest);m=json.loads(p.read_text())
        with Pack(p.parent/m["name"]) as pack:
            vehicles=[v for kind,_,v in projection(pack) if kind=="vehicle" and v["researchable"]]
        self.assertEqual(len(vehicles),429)
        counts=Counter(resolve(v).status for v in vehicles)
        self.assertEqual(counts,{"verified":330,"class-only":99})
        self.assertEqual(len([v for v in vehicles if v["tier"]==11 and resolve(v).status=="verified"]),27)

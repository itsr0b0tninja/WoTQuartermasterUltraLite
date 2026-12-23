import tempfile,unittest
from src.core.ranking import RankingSearch,candidates,role_options,ordered,slug
from src.core.statistics_cache import StatisticsCache,TTL
from src.core.tomato_dom import EvidenceUnavailable

def tank(i,**kw):
    return dict(id=i,name=f"Tank {i}",tier=6,nation="UK",researchable=True,**{"class":"lightTank"},game_tags=["role_LT_scout"])|kw
def measurement(v,metric):
    return {"tank_id":v["id"],"region":"EU","period_days":30,"cohort":"52–56%","differential_pp":metric}
class RankingTests(unittest.TestCase):
    def test_filters(self):
        vs=[tank(1),tank(2,tier=5,game_tags=[]),tank(3,nation="France"),
            tank(4,researchable=False),tank(5,game_tags=["role_LT_wheeled"]),tank(6,**{"class":"mediumTank","game_tags":["role_MT_support"]})]
        self.assertEqual([v["id"] for v in candidates(vs,"Light Tank","role_LT_scout","UK",{6})],[1])
        self.assertEqual([v["id"] for v in candidates(vs,"Light Tank","class-only",tiers={5})],[2])
        self.assertEqual([v["id"] for v in candidates(vs,"Light Tank")],[1,2,3,5])
        self.assertIn(("Wheeled","role_LT_wheeled"),role_options(vs,"Light Tank"))
        self.assertEqual(slug(tank(99,name="Jg.Pz. E 100")),"jg-pz-e-100")
    def test_ties_and_negative(self):
        rows=[{"id":i,"differential_pp":-1,"cohort_battles":i} for i in range(1,13)]
        self.assertEqual([r["id"] for r in ordered(rows)],list(range(12,2,-1)))
        rows[0]["cohort_battles"]=None
        self.assertEqual([r["id"] for r in ordered(rows)],list(range(1,11)))
    def test_tie_prefers_players_then_battles_then_id(self):
        rows=[dict(id=1,differential_pp=1,cohort_players=100,cohort_battles=5000),
              dict(id=2,differential_pp=1,cohort_players=101,cohort_battles=30),
              dict(id=3,differential_pp=1,cohort_players=101,cohort_battles=40)]
        self.assertEqual([r["id"] for r in ordered(rows)],[3,2,1])
        rows[2]["cohort_battles"]=None
        self.assertEqual([r["id"] for r in ordered(rows)],[2,3,1])
        rows[2].update(cohort_players=None,cohort_battles=40)
        self.assertEqual([r["id"] for r in ordered(rows)],[1,3,2])
    def test_stale_missing_and_global_failure(self):
        with tempfile.TemporaryDirectory() as root:
            now=[1];cache=StatisticsCache(root,lambda:now[0]);vs=[tank(i) for i in range(1,5)]
            cache.demand(2,"stats",lambda *_:measurement(vs[1],-1.0));now[0]+=TTL
            cache.demand(3,"stats",lambda *_:measurement(vs[2],0.0));calls=[]
            def fetch(v,k):calls.append(v["id"]);raise EvidenceUnavailable("net::ERR_CONNECTION_RESET")
            s=RankingSearch(vs,cache,fetch)
            while not s.done:s.step()
            self.assertEqual(calls,[1]);self.assertEqual(s.missing,2);self.assertEqual(s.stale,1)
            self.assertEqual([r["id"] for r in s.top()],[3,2])
            self.assertEqual(s.top()[0]["differential_pp"],0)
    def test_no_fetch_when_cancelled(self):
        with tempfile.TemporaryDirectory() as root:
            s=RankingSearch([tank(1)],StatisticsCache(root),lambda *_:self.fail("unexpected fetch"))
            s.cancelled=True;s.step();self.assertEqual(s.index,0)

class ActualRankingFilters(unittest.TestCase):
    def test_verified_catalogue_partition(self):
        import os,json
        from pathlib import Path
        from src.core.qmpack import Pack
        from src.core.compatibility import projection
        from src.core.official_roles import CLASSES, ROLE_DESCRIPTIONS, role_description
        fixture=os.environ.get("ULTRALITE_TEST_MANIFEST")
        if not fixture:self.skipTest("Official package fixture not supplied")
        p=Path(fixture);m=json.loads(p.read_text())
        with Pack(p.parent/m["name"]) as pack:
            vehicles=[v for kind,_,v in projection(pack) if kind=="vehicle"]
        eligible=[v for v in vehicles if v["researchable"]]
        ids=[]
        for cls in CLASSES.values():
            group=candidates(vehicles,cls)
            ids.extend(v["id"] for v in group)
            tagged=[]
            for _,tag in role_options(vehicles,cls)[1:]:
                if tag!="class-only":self.assertIn(tag,ROLE_DESCRIPTIONS)
                self.assertNotIn("No playstyle explanation",role_description(cls,tag))
                tagged.extend(v["id"] for v in candidates(vehicles,cls,tag))
            self.assertEqual(sorted(tagged),sorted(v["id"] for v in group))
        self.assertEqual(sorted(ids),sorted(v["id"] for v in eligible))
        self.assertEqual(len(ids),429)

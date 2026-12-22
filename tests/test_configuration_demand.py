import unittest
from types import SimpleNamespace
from src.core.configuration_demand import ConfigurationDemand,evidence_identity
from src.core.crew import seat_statistics

class DemandTests(unittest.TestCase):
    def test_once_per_context_and_current_transition(self):
        d=ConfigurationDemand();context=(1,"account",9,"ref")
        first=d.pending(context,[9,9,5]);self.assertEqual(len(first),4)
        for t,k in first:d.mark(context,t,k)
        self.assertFalse(d.pending(context,[9,5]))
        self.assertEqual(d.pending(context,[9,6]),[(6,"loadouts"),(6,"pro-loadouts")])
        self.assertEqual(len(d.pending((2,"account2",9,"ref"),[9])),2)
    def test_timestamp_fence(self):
        s=SimpleNamespace(evidence=lambda tid,kind:SimpleNamespace(retrieved_at=100,status="fresh"))
        a=evidence_identity(s,[5,5]);self.assertEqual(len(a),2)
        s.evidence=lambda tid,kind:SimpleNamespace(retrieved_at=100,status="stale")
        self.assertNotEqual(a,evidence_identity(s,[5]))
        s.evidence=lambda tid,kind:SimpleNamespace(retrieved_at=200,status="fresh")
        self.assertNotEqual(a,evidence_identity(s,[5]))
    def test_unique_seat_mapping_and_missing(self):
        layout=[dict(slot=0,role="commander",secondary=["radioman","gunner"]),dict(slot=1,role="driver",secondary=["loader"])]
        rows=[dict(roles=["driver","loader"],perks=[{"id":"a"}]),dict(roles=["commander","gunner","radioman"],perks=[{"id":"b"}])]
        self.assertEqual(seat_statistics(layout,rows)[0],rows[1])
        self.assertEqual(seat_statistics(layout,rows[:1]),{1:rows[0]})
        self.assertEqual(seat_statistics(layout,[dict(roles=["commander"],perks=[{"id":"z"}])]),{})

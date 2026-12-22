import copy
import json
import logging
import tempfile
import unittest
from pathlib import Path
from src.core.accounts import Accounts, RESOURCE_FIELDS
from src.core.connector import ConnectorClient, atomic_json, validate_snapshot, VERSION
from src.core.database import Database

class ConnectorTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.clock=1000.
        self.accounts=Accounts(Database(self.temp.name),logging.getLogger("connector"))
        self.c=ConnectorClient(self.temp.name,self.accounts,logging.getLogger("connector"),lambda:self.clock)
        self.c.configure_region("eu")
        self.path=self.c.folder/"connector.json"
        self.s=dict(schema=1,connector_version=VERSION,installation=self.c.token,region="eu",
                    game_version="2.4.2.2",session="1"*32,revision=1,heartbeat_at=self.clock,
                    status="garage",account="a"*24,username="Pilot",resources=dict.fromkeys(RESOURCE_FIELDS)|{"credits":500},
                    resource_at=self.clock,selected_tank=None,sections={"ownership":{"sampled_at":self.clock,"status":"ok","data":{"inventory_ids":[17]},"errors":{}}},
                    manual_ack=None,manual_complete=None,error=None)
    def tearDown(self):self.temp.cleanup()
    def publish(self):
        atomic_json(self.path,self.s)
        return self.c.poll()
    def advance(self,n=1):
        self.clock+=n;self.s["revision"]+=1;self.s["heartbeat_at"]=self.clock
    def test_initial_request_and_config(self):
        self.assertIn(b"ultralite_path=",self.c.config_bytes())
        self.assertTrue(self.publish());self.assertTrue(self.c.ready())
        r=json.loads((self.c.folder/"priority.json").read_text())
        self.assertEqual(r["account"],"a"*24);self.assertEqual(r["session"],"1"*32)
        self.assertEqual(self.accounts.view()["sections"]["ownership"]["synced_at"],1000)
        self.assertFalse(self.c.poll())
    def test_unavailable_and_repeated_samples_are_cached(self):
        self.publish();self.advance(5)
        self.s["sections"]["ownership"]={"sampled_at":self.clock,"status":"unavailable","data":None,"errors":{"collection":"ValueError"}}
        self.publish()
        sections=self.accounts.view()["sections"]
        self.assertEqual(sections["ownership"]["data"],{"inventory_ids":[17]})
        self.assertEqual(sections["ownership"]["synced_at"],1000)
        self.assertEqual(sections["sync_quality"]["data"]["sections"]["ownership"]["status"],"unavailable")
        self.assertEqual(sections["resources"]["synced_at"],1000)
    def test_manual_garage_only(self):
        with self.assertRaises(ValueError):self.c.manual_sync()
        self.publish();self.c.manual_sync();m=self.c.manual
        self.advance();self.s["manual_ack"]=m;self.publish()
        self.assertEqual(self.c.note,"Manual refresh in progress")
        self.advance();self.s["manual_complete"]=m;self.publish()
        self.assertIsNone(self.c.manual);self.assertIn("finished",self.c.note)
        self.advance();self.s.update(status="outside_garage",sections={})
        for field in ("account","username","resources","resource_at","selected_tank","manual_ack","manual_complete"):self.s[field]=None
        self.publish();self.assertTrue(self.accounts.connected);self.assertFalse(self.accounts.live)
        with self.assertRaises(ValueError):self.c.manual_sync()
    def test_rejected_wrong_installation_and_invalid_domain(self):
        self.publish();self.advance();self.s["installation"]="f"*32;self.publish()
        self.assertFalse(self.c.ready());self.assertEqual(len(self.accounts.summaries()),1)
        self.s["installation"]=self.c.token;self.s["sections"]["ownership"]["data"]={"inventory_ids":[True]}
        self.publish();self.assertFalse(self.c.ready())
        self.assertEqual(self.accounts.view()["sections"]["ownership"]["data"],{"inventory_ids":[17]})
    def test_identity_switch_clears_intentions_and_replay(self):
        self.publish();old=copy.deepcopy(self.s);self.c.set_priority(tank_ids=[123],crew_ids=[4])
        self.advance();self.s.update(account="b"*24,resource_at=self.clock,session="2"*32,revision=1)
        self.s["resources"]["credits"]=700;self.publish()
        self.assertEqual(self.c.priority["tank_ids"],[]);self.assertEqual(self.c.priority["crew_ids"],[])
        self.assertEqual(len(self.accounts.summaries()),2)
        self.s=old;self.publish();self.assertFalse(self.c.ready())
        self.assertEqual(self.accounts.view()["account_key"],"eu-"+"b"*24)
    def test_stale_and_non_garage_payload(self):
        self.publish();self.clock+=26;self.c.poll();self.assertFalse(self.c.ready())
        self.advance();self.s["status"]="outside_garage";self.publish()
        self.assertFalse(self.c.ready())
    def test_native_transaction_quote_validation(self):
        from src.core.connector import validate_domain
        row={"tank_id":1,"inventory_id":17,"equipment":[{"id":8,"name":"Equipment"}],
             "equipment_removals":[{"id":8,"free":False,"kit":True,"cost":{"gold":10}}],
             "research_quotes":[{"target_id":2,"xp_raw":100,"prerequisite_ids":[3],"blueprint_adjusted_xp":80,
                 "creation":[{"fragments":1,"universal":6,"national":{"5":2},"xp":60},{"fragments":2,"universal":12,"national":{"5":4},"xp":40}]}]}
        validate_domain("priority_configuration",{"1":row},"2.4.2.2",1000.)
        bad=copy.deepcopy(row);bad["equipment_removals"][0]["id"]=9
        with self.assertRaises(ValueError):validate_domain("priority_configuration",{"1":bad},"2.4.2.2",1000.)
        bad=copy.deepcopy(row);bad["research_quotes"][0]["creation"][1]["national"]={"5":1}
        with self.assertRaises(ValueError):validate_domain("priority_configuration",{"1":bad},"2.4.2.2",1000.)
        bad=copy.deepcopy(row);bad["research_quotes"][0]["creation"][1]["xp"]=81
        with self.assertRaises(ValueError):validate_domain("priority_configuration",{"1":bad},"2.4.2.2",1000.)

    def test_native_equipment_names_with_nonbreaking_spaces(self):
        # Native game UI uses NBSP before class numbers, not control characters.
        row={"tank_id":1,"inventory_id":17,"equipment":[
            {"id":8,"name":"Improved Ventilation Class\u00a03"},
            {"id":9,"name":"Coated Optics Class\u202f2"}]}
        self.s["sections"]["configuration"]={"sampled_at":self.clock,"status":"ok","data":{"rows":[row]},"errors":{}}
        self.assertTrue(self.publish());self.assertTrue(self.c.ready())
        self.assertEqual(self.accounts.view()["sections"]["configuration"]["data"]["rows"][0],row)
        for invalid in ("bad\nname","bad\tname","bad\u200bname","\u00a0"):
            self.advance();row["equipment"][0]["name"]=invalid
            self.publish();self.assertFalse(self.c.ready())
    def test_duplicate_keys(self):
        self.publish();self.path.write_text('{"status":"garage","status":"stopped"}')
        self.c.poll();self.assertFalse(self.c.ready())

if __name__=="__main__":unittest.main()

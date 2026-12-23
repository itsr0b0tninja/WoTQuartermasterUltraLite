"""Regression: live heartbeat timestamps must not rebuild expensive UI."""
import copy, logging, tempfile, threading, unittest
from types import SimpleNamespace
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from src.core.accounts import Accounts, RESOURCE_FIELDS
from src.core.connector import ConnectorClient, atomic_json, VERSION
from src.core.database import Database
from src.core.foundation import Settings
from src.ui.window import Window
from src.ui.sync_refresh import account_render_inputs

class SyncRefresh(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=self.tmp.name
        self.clock=1000.;self.db=Database(self.root);self.log=logging.getLogger("sync-regression")
        self.accounts=Accounts(self.db,self.log);self.c=ConnectorClient(self.root,self.accounts,self.log,lambda:self.clock)
        self.c.configure_region("eu");self.path=self.c.folder/"connector.json"
        self.w=Window(Settings(self.root,self.db),self.log,self.accounts,self.c)
        self.w.reference_cache=SimpleNamespace(reference=SimpleNamespace(active={"game_version":"2.4.2.2"}))
        self.w.reference_vehicles=[dict(id=i,name=f"Vehicle {i}",tier=6,nation="UK") for i in range(1,901)]
        self.s=dict(schema=1,connector_version=VERSION,installation=self.c.token,region="eu",
                    game_version="2.4.2.2",session="1"*32,revision=1,heartbeat_at=self.clock,
                    status="garage",account="a"*24,username="Pilot",resources=dict.fromkeys(RESOURCE_FIELDS)|{"credits":500},
                    resource_at=self.clock,selected_tank=None,
                    sections={"ownership":{"sampled_at":self.clock,"status":"ok","data":{"inventory_ids":[17]},"errors":{}}},
                    manual_ack=None,manual_complete=None,error=None)
    def tearDown(self):
        self.w.close();self.tmp.cleanup()
    def publish(self):
        atomic_json(self.path,self.s)
        self.w.poll_connector()
        self.w.connector_future.result(timeout=10)
        self.w.finish_connector_poll()
    def advance(self,n=5,refresh=True):
        self.clock+=n;self.s["revision"]+=1;self.s["heartbeat_at"]=self.clock
        if refresh:
            self.s["resource_at"]=self.clock
            for s in self.s["sections"].values():s["sampled_at"]=self.clock
    def test_unchanged_heartbeats_do_not_repaint(self):
        w=self.w
        self.publish()
        self.assertEqual(len(w.setup_tank._options),900)
        before=self.accounts.view()
        worker=[];owner=threading.get_ident();prepare=self.c.prepare
        def prepared(ctx):
            worker.append(threading.get_ident());return prepare(ctx)
        with patch.object(self.c,"prepare",side_effect=prepared),patch.object(w,"render_account",wraps=w.render_account) as redraw,patch.object(self.accounts,"view",wraps=self.accounts.view) as views,patch.object(w.setup_tank,"_filter",wraps=w.setup_tank._filter) as rebuild:
            for _ in range(6):self.advance();self.publish()
            self.assertTrue(worker and all(t!=owner for t in worker))
            self.assertEqual(redraw.call_count,0)
            self.assertEqual(views.call_count,6)
            self.assertEqual(rebuild.call_count,0)
            self.s["resources"]["credits"]=999
            self.advance();self.publish()
            self.assertEqual(redraw.call_count,1)
            self.assertEqual(rebuild.call_count,0) # same full tank list
            self.assertEqual(self.accounts.view()["sections"]["resources"]["data"]["credits"],999)
        self.assertGreater(self.accounts.view()["last_sync"],before["last_sync"])
    def test_quality_expiry_and_battle_transition(self):
        self.publish()
        with patch.object(self.w,"render_account",wraps=self.w.render_account) as redraw:
            self.advance(21,refresh=False);self.publish()
            self.assertEqual(redraw.call_count,1) # old values no longer actionable
            self.advance();self.publish()
            self.assertEqual(redraw.call_count,2) # fresh again
            self.advance();garage=copy.deepcopy(self.s)
            self.s.update(status="outside_garage",sections={})
            for field in ("account","username","resources","resource_at","selected_tank","manual_ack","manual_complete"):self.s[field]=None
            self.publish();self.assertFalse(self.accounts.live);self.assertTrue(self.accounts.connected)
            self.assertEqual(redraw.call_count,3)
            self.advance(refresh=False);self.publish();self.assertEqual(redraw.call_count,3)
            self.s=garage;self.s["revision"]+=2;self.advance();self.publish()
            self.assertTrue(self.accounts.live);self.assertEqual(redraw.call_count,4)
    def test_read_context_fences_region_change(self):
        # Prepare old EU observation before a newly selected region is applied.
        atomic_json(self.path,self.s);context=self.c.read_context();prepared=self.c.prepare(context)
        self.c.configure_region("na")
        self.assertFalse(self.c.poll(prepared,context))
        self.assertIsNone(self.accounts.view())
    def test_equal_content_with_different_relative_priority_is_meaningful(self):
        state={"account_key":"a","live":True,"sections":{
            "priority_prices":{"synced_at":100,"data":{}},
            "depot":{"synced_at":101,"data":{}},
            "sync_quality":{"data":{"game_version":"2.4.2.2","heartbeat_at":101,"sections":{
                "priority_prices":{"sampled_at":100,"status":"ok"},"depot":{"sampled_at":101,"status":"ok"}}}}}}
        next_state=copy.deepcopy(state)
        next_state["sections"]["priority_prices"]["synced_at"]=102
        next_state["sections"]["sync_quality"]["data"]["sections"]["priority_prices"]["sampled_at"]=102
        self.assertNotEqual(account_render_inputs(state,True,"2.4.2.2"),account_render_inputs(next_state,True,"2.4.2.2"))

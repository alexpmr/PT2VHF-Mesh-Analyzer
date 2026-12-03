"""PKI per-radio status and NodeDB import: issue #217."""
import base64
import tempfile
import unittest
from pathlib import Path
from mesh_analyzer.database import Database
from mesh_analyzer.transports import PacketIngestor
class NodePKI(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db=Database(Path(self.tmp.name)/"data.sqlite")
        self.addCleanup(self.db.close)
        self.ingest=PacketIngestor(self.db)
    def rows(self):
        return {(x["source_id"],x["node_num"]):x["status"] for x in self.db.node_pki_rows()}
    def test_present_absent_isolated_and_b64(self):
        key=bytes(range(32))
        self.assertEqual(self.db.set_node_pki(1,101,key),"known")
        self.assertEqual(self.db.set_node_pki(2,101,None),"absent")
        self.assertEqual(self.rows(),{(1,101):"known",(2,101):"absent"})
        self.assertEqual(self.db.set_node_pki(2,101,base64.b64encode(key).decode()),"known")
    def test_conflict(self):
        self.assertEqual(self.db.set_node_pki(1,202,bytes(range(32))),"known")
        self.assertEqual(self.db.set_node_pki(1,202,bytes(reversed(range(32)))),"conflict")
        self.assertEqual(self.db.set_node_pki(1,202,bytes(range(32))),"conflict")
        self.assertEqual(self.db.set_node_pki(2,202,"unrecognized"),"absent")
        self.assertEqual(self.db.set_node_pki(3,202,bytes(32)),"absent")
    def test_initial_seed_and_public_api_shape(self):
        class Interface:
            nodesByNum={301:{"user":{"longName":"A","publicKey":bytes(range(32))}},
                        302:{"user":{"longName":"B"}}}
        self.ingest.seed_from_interface(1,Interface())
        self.assertEqual(self.rows(),{(1,301):"known",(1,302):"absent"})
        self.assertEqual(set(self.db.node_pki_rows()[0]),{"source_id","node_num","status","updated_ms"})

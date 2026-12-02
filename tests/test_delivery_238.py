"""#238: quais nós participaram da entrega de uma mensagem.

O pacote Meshtastic só informa o último retransmissor (relayNode, 1 byte) e os saltos
(hopStart - hopLimit); o caminho completo depende de traceroute."""
import json
import tempfile
import unittest
from pathlib import Path

from mesh_analyzer.database import Database
from mesh_analyzer.delivery import message_delivery, resolve_relay

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "mesh_analyzer" / "ui.html").read_text(encoding="utf-8")
APP = (ROOT / "mesh_analyzer" / "app.py").read_text(encoding="utf-8")

OWN, THAYS, RPT_A, RPT_B, OTHER = 0x0FE80FE8, 0x139C139C, 0x111111AA, 0x222222AA, 0x333333BB


class Delivery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Database(Path(self.tmp.name) / "x.sqlite3")
        self.addCleanup(self.db.close)
        for num, name in ((OWN, "Yure Móvel"), (THAYS, "Thays Móvel"), (RPT_A, "Repetidor Serra"), (OTHER, "Outro")):
            with self.db._lock, self.db._db:
                self.db._db.execute("INSERT INTO nodes(node_num,node_id,long_name,first_seen_ms,last_seen_ms) VALUES(?,?,?,?,?)",
                                    (num, "!%08x" % num, name, 1, 1000))

    def packet(self, key, frm, to, port="TEXT_MESSAGE_APP", hop_start=3, hop_limit=2, relay=None,
               snr=6.25, rssi=-5, ts=1000, request=None, mqtt=0, direction="rx"):
        raw = {"from": frm, "to": to, "hopStart": hop_start, "hopLimit": hop_limit, "decoded": {"portnum": port}}
        if relay is not None:
            raw["relayNode"] = relay
        if request is not None:
            raw["decoded"]["requestId"] = request
        self.db.add_packet({"source_id": 1, "packet_id": key, "source_packet_key": key, "timestamp_ms": ts,
                            "from_node": frm, "to_node": to, "port": port, "channel": 0, "rx_snr": snr,
                            "rx_rssi": rssi, "hop_start": hop_start, "hop_limit": hop_limit, "via_mqtt": mqtt,
                            "direction": direction, "raw_json": json.dumps(raw)})

    def message(self, key, frm, to, direction="rx", packet_id="77", ts=1000):
        return self.db.add_message({"source_id": 1, "packet_key": key, "packet_id": packet_id, "timestamp_ms": ts,
                                    "from_node": frm, "to_node": to, "channel": 0, "direction": direction,
                                    "text": "oi", "state": "received" if direction == "rx" else "delivered"})

    def test_received_message_with_one_relay(self):
        self.packet("k1", THAYS, OWN, hop_start=3, hop_limit=2, relay=0xAA)
        out = message_delivery(self.db, self.message("k1", THAYS, OWN))
        self.assertEqual(out["basis"], "rx")
        self.assertEqual(out["hops"], 1)
        self.assertEqual(out["snr"], 6.25)
        self.assertEqual(out["rssi"], -5)
        self.assertEqual(out["relay"]["byte"], 0xAA)
        self.assertEqual(out["relay"]["node"], RPT_A)
        self.assertEqual(out["traceroute_target"], THAYS)
        self.assertFalse(out["via_mqtt"])

    def test_direct_reception(self):
        self.packet("k2", THAYS, OWN, hop_start=3, hop_limit=3, relay=0x9C)
        out = message_delivery(self.db, self.message("k2", THAYS, OWN))
        self.assertEqual(out["hops"], 0)

    def test_sent_message_uses_recipient_ack(self):
        self.message("tx1", OWN, THAYS, direction="tx", packet_id="4242", ts=2000)
        # ACK implícito do próprio rádio e ACK do destinatário com 2 saltos.
        self.packet("ack-local", OWN, OWN, port="ROUTING_APP", hop_start=3, hop_limit=3, ts=2100, request=4242)
        self.packet("ack-dest", THAYS, OWN, port="ROUTING_APP", hop_start=3, hop_limit=1, relay=0xAA, ts=2600, request=4242)
        self.packet("ack-other", THAYS, OWN, port="ROUTING_APP", hop_start=3, hop_limit=0, ts=2700, request=9999)
        mid = self.db._rows("SELECT id FROM messages WHERE packet_key='tx1'")[0]["id"]
        out = message_delivery(self.db, mid)
        self.assertEqual(out["basis"], "ack")
        self.assertEqual(out["hops"], 2)
        self.assertEqual(out["relay"]["node"], RPT_A)
        self.assertEqual(out["traceroute_target"], THAYS)

    def test_without_evidence(self):
        out = message_delivery(self.db, self.message("k3", THAYS, OWN))
        self.assertIsNone(out["basis"])
        self.assertIsNone(out["hops"])
        self.assertIsNone(out["relay"])

    def test_mqtt_is_flagged(self):
        self.packet("k4", THAYS, OWN, mqtt=1)
        self.assertTrue(message_delivery(self.db, self.message("k4", THAYS, OWN))["via_mqtt"])

    def test_unknown_message(self):
        with self.assertRaises(LookupError):
            message_delivery(self.db, 99999)


class RelayResolution(unittest.TestCase):
    NODES = [{"node_num": RPT_A, "last_seen_ms": 1000}, {"node_num": RPT_B, "last_seen_ms": 500},
             {"node_num": OTHER, "last_seen_ms": 900}]

    def test_unique_match(self):
        out = resolve_relay(0xBB, THAYS, 1, self.NODES)
        self.assertEqual(out["node"], OTHER)
        self.assertEqual(out["candidates"], [OTHER])
        self.assertFalse(out["ambiguous"])

    def test_two_nodes_share_the_byte(self):
        out = resolve_relay(0xAA, THAYS, 1, self.NODES)
        self.assertTrue(out["ambiguous"])
        self.assertEqual(sorted(out["candidates"]), sorted([RPT_A, RPT_B]))

    def test_no_match(self):
        out = resolve_relay(0x42, THAYS, 1, self.NODES)
        self.assertIsNone(out["node"])
        self.assertEqual(out["candidates"], [])

    def test_unknown_relay(self):
        for relay in (None, 0):
            self.assertIsNone(resolve_relay(relay, THAYS, 1, self.NODES))


class Wiring(unittest.TestCase):
    def test_route_and_ui(self):
        self.assertIn('"/api/messages/delivery"', APP)
        self.assertIn('id="messageDeliveryAction"', HTML)
        self.assertIn('id="messageDeliveryDialog"', HTML)
        self.assertIn("runNodeQuery(", HTML[HTML.index("function showMessageDelivery("):])


if __name__ == "__main__":
    unittest.main()

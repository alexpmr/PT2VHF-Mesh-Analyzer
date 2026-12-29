"""Ping, mensagens guardadas (Store & Forward), configurações prontas e precisão da posição."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from meshtastic.protobuf import channel_pb2, config_pb2, localonly_pb2, storeforward_pb2

from mesh_analyzer import ready_setups
from mesh_analyzer.device_config import prepare_all, read_device
from tests.test_android_parity import OTHER, OWN, PEER, MeshCoreBase, MeshtasticBase, FRIEND, node_num

SF = storeforward_pb2.StoreAndForward


class Queries(MeshtasticBase):
    def setUp(self):
        super().setUp()
        self.data = []

        def send(payload, **kwargs):
            self.data.append((payload, kwargs))
            return {"id": 5000 + len(self.data)}
        self.iface.sendData = send

    def state(self):
        return self.manager.queries.status(PEER)[0]

    def store(self, rr, packet_id=9, sender=PEER, to=OWN, text=b"", **history):
        data = SF(rr=rr)
        if history:
            data.history.history_messages = history["count"]
        if text:
            data.text = text
        self.manager._on_packet({"from": sender, "to": to, "id": packet_id, "decoded": {
            "portnum": "STORE_FORWARD_APP", "payload": data.SerializeToString()}}, self.iface)

    def test_ping_is_answered_by_the_node_and_not_by_a_neighbour(self):
        self.manager.queries.start(self.source, PEER, "ping")
        payload, kwargs = self.data[0]
        self.assertEqual((payload, kwargs["portNum"], kwargs["wantAck"], kwargs["wantResponse"]), (b"ping", 32, True, False))
        self.ack(5001, OWN)
        self.assertEqual(self.state()["state"], "awaiting_reply")
        self.ack(5001, PEER)
        self.assertEqual(self.state()["state"], "replied")
        self.assertGreaterEqual(self.state()["elapsed_ms"], 0)

    def test_ping_without_confirmation(self):
        self.manager.queries.start(self.source, PEER, "ping")
        self.ack(5001, OWN, "MAX_RETRANSMIT")
        self.assertEqual(self.state()["state"], "timeout")

    def test_stored_messages_are_asked_for_and_not_repeated(self):
        self.hear(700, "já tenho", sender=OTHER)
        self.manager.queries.start(self.source, PEER, "history")
        asked, kwargs = self.data[0]
        self.assertEqual((asked.rr, asked.history.window, kwargs["portNum"]), (SF.CLIENT_HISTORY, 1440, 65))
        self.store(SF.ROUTER_HEARTBEAT)
        self.assertEqual(self.state()["state"], "awaiting_reply")
        self.store(SF.ROUTER_HISTORY, 10, count=2)
        self.assertEqual((self.state()["state"], self.state()["history_messages"]), ("replied", 2))
        self.store(SF.ROUTER_TEXT_BROADCAST, 700, sender=OTHER, to=0xFFFFFFFF, text="já tenho".encode())
        self.store(SF.ROUTER_TEXT_BROADCAST, 701, sender=OTHER, to=0xFFFFFFFF, text=b"perdida")
        self.store(SF.ROUTER_TEXT_BROADCAST, 701, sender=OTHER, to=0xFFFFFFFF, text=b"perdida")
        self.assertEqual(sorted(r["text"] for r in self.db.message_rows()), ["já tenho", "perdida"])

    def test_position_precision_is_written_to_the_channel(self):
        channels = [channel_pb2.Channel(index=0, role=1), channel_pb2.Channel(index=1, role=0)]
        channels[0].settings.psk = b"\x01"
        written = []
        self.iface.localNode = SimpleNamespace(channels=channels, writeChannel=written.append)
        row = self.manager.set_channel_precision(self.source, 0, 13)["channels"][0]
        self.assertEqual((written, row["precision"], row["public"]), ([0], 13, True))
        for index, bits in ((0, 9), (1, 13), (5, 13)):
            with self.assertRaises(ValueError):
                self.manager.set_channel_precision(self.source, index, bits)


class Trails(MeshtasticBase):
    def hear(self, packet_id, sender, **fields):
        self.manager._on_packet({"from": sender, "to": 0xFFFFFFFF, "id": packet_id, "decoded": {"portnum": "POSITION_APP"}, **fields}, self.iface)
        return next(r for r in self.db.packet_rows() if r["packet_id"] == str(packet_id)).get("trails")

    def test_only_known_stretches(self):
        self.manager._update_device_name(self.source, SimpleNamespace(myInfo=SimpleNamespace(my_node_num=OWN), nodesByNum={}))
        for num in (0x1AA, 0x2BB, 0x3BB):
            self.db.upsert_node(num, self.source, timestamp_ms=1)
        self.assertEqual(self.hear(1, PEER, hopStart=3, hopLimit=3), [[PEER, OWN]])
        self.assertEqual(self.hear(2, PEER, hopStart=3, hopLimit=1, relayNode=0xAA), [[0x1AA, OWN]])
        self.assertIsNone(self.hear(3, PEER, hopStart=3, hopLimit=1, relayNode=0xBB), "dois nós combinam")
        self.assertIsNone(self.hear(4, PEER, hopStart=3, hopLimit=1, relayNode=0xCC))
        self.assertIsNone(self.hear(5, PEER, hopStart=3, hopLimit=3, viaMqtt=True))
        self.assertEqual(self.hear(6, PEER, to=OWN, decoded={"portnum": "TRACEROUTE_APP", "requestId": 9, "traceroute": {
            "route": [0x1AA, 0xFFFFFFFF], "routeBack": [0x2BB]}}), [[OWN, 0x1AA, None, PEER], [PEER, 0x2BB, OWN]])


class ReadySetups(unittest.TestCase):
    def setUp(self):
        self.node = SimpleNamespace(localConfig=localonly_pb2.LocalConfig(), moduleConfig=localonly_pb2.LocalModuleConfig(), channels=[])
        self.config = self.node.localConfig
        for part in ("lora", "device", "position", "power"):
            getattr(self.config, part).SetInParent()
        self.config.position.gps_mode = config_pb2.Config.PositionConfig.GpsMode.DISABLED

    def plan(self, setup="with_me"):
        return ready_setups.plan(read_device(self.node), setup, "<-03>3")

    def test_new_radio_gets_the_usual_values_and_the_plan_can_be_written(self):
        plan = self.plan("home_base")
        edits = {}
        for step in plan["steps"]:
            edits.setdefault(step["group"], {})[step["name"]] = step["to"]
        self.assertEqual((edits["lora"]["region"], edits["device"]["role"], edits["position"]["gps_mode"], edits["device"]["tzdef"]),
                         ("ANZ", "CLIENT_BASE", "ENABLED", "<-03>3"))
        prepare_all(self.node, plan["revision"], edits)
        self.assertEqual((self.plan("home_base")["steps"], plan["notes"]), ([], []))

    def test_other_region_and_fixed_position_are_kept_with_a_warning(self):
        self.config.lora.region = config_pb2.Config.LoRaConfig.RegionCode.US
        self.config.lora.use_preset = True
        self.config.position.fixed_position = True
        self.config.position.gps_mode = config_pb2.Config.PositionConfig.GpsMode.NOT_PRESENT
        plan = self.plan("near_base")
        self.assertEqual(plan["notes"], ["region_kept", "fixed_kept"])
        names = {s["name"] for s in plan["steps"]}
        self.assertFalse(names & {"region", "modem_preset", "gps_mode"})
        with self.assertRaises(ValueError):
            self.plan("outra")

    def test_time_zone_the_way_the_radio_takes_it(self):
        import os
        import time
        if not hasattr(time, "tzset"):
            self.skipTest("fuso do processo não muda no Windows")
        for zone, expected in (("America/Sao_Paulo", "<-03>3"), ("Asia/Kolkata", "<+0530>-5:30"), ("Europe/Lisbon", None)):
            with patch.dict(os.environ, TZ=zone):
                time.tzset()
                self.assertEqual(ready_setups.posix_zone(2027), expected)
        time.tzset()


class MeshCoreNovelties(MeshCoreBase):
    def test_brazil_setup_lists_what_changes(self):
        plan = self.manager.ready_setup(self.sid, "core_brazil")
        self.assertEqual({s["name"]: s["to"] for s in plan["steps"]}["radio_freq"], 923.125)

    def test_ping_is_offered(self):
        self.assertIn("ping", self.manager.queries.capabilities(self.sid)["supported"])
        self.assertTrue(node_num(FRIEND))


if __name__ == "__main__":
    unittest.main()

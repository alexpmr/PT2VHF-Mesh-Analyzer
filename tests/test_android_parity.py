"""Novidades do Mesh Analyzer para Android trazidas ao PC: reações, novas tentativas, room servers,
administração e ajustes MeshCore, rotas com SNR e conferência dos ajustes Meshtastic."""
import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from meshcore import EventType
from meshtastic.protobuf import localonly_pb2, mesh_pb2

from mesh_analyzer import meshcore_admin, meshcore_settings, reactions, transports
from mesh_analyzer.alerts import AlertCenter
from mesh_analyzer.database import Database, now_ms
from mesh_analyzer.device_config import read_device
from mesh_analyzer.meshcore_data import MeshCoreAutomation
from mesh_analyzer.meshcore_driver import MeshCoreInterface, node_num
from mesh_analyzer.message_pieces import pieces_of
from mesh_analyzer.message_retry import MAX_TRIES, MINUTE, MessageRetry
from mesh_analyzer.msgauto import MessageAutomation
from mesh_analyzer.transports import SourceManager
from tests.test_release_v0646 import FRIEND, REP_A, REP_FAR, REP_HUB, SELF_KEY, FakeMeshCore, event

OWN, PEER, OTHER, ALL = 100, 200, 300, 0xFFFFFFFF


class MeshtasticBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "m.db")
        self.source = self.db.upsert_source({"name": "USB", "kind": "serial", "config": {"port": "COM1"}, "enabled": True})["id"]
        self.manager = SourceManager(self.db)
        self.sent, self.packets = [], []

        def send(text, **kwargs):
            self.sent.append((text, kwargs["destinationId"], kwargs["channelIndex"]))
            return {"id": 1000 + len(self.sent)}
        self.iface = SimpleNamespace(myInfo={"my_node_num": OWN}, sendText=send, nodesByNum={},
                                     _sendPacket=lambda packet, to, wantAck: self.packets.append((packet, to, wantAck)))
        self.manager._interfaces[self.source] = self.iface
        self.manager._set(self.source, "connected")
        self.retry = MessageRetry(self.db, self.manager)
        self.manager.retry = self.manager.message_receipts.retry = self.retry

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def ack(self, request, sender=PEER, error=0):
        self.manager._on_packet({"from": sender, "to": OWN, "id": request * 7 + sender, "decoded": {
            "portnum": "ROUTING_APP", "requestId": request, "routing": {"errorReason": error}}}, self.iface)

    def hear(self, packet_id, text, sender=PEER, to=ALL, **decoded):
        self.manager._on_packet({"from": sender, "to": to, "id": packet_id, "channel": 0,
                                 "decoded": {"portnum": "TEXT_MESSAGE_APP", "text": text, **decoded}}, self.iface)

    def row(self):
        return self.db.message_rows()[0]


class ReactionFormat(unittest.TestCase):
    def test_codes_match_the_shared_vectors(self):
        self.assertEqual(reactions.message_hash("olá: tudo?", 1799999000), "5t8gmqr5")
        self.assertEqual(reactions.message_hash("bom dia"), "3ka67p9h")

    def test_round_trip_in_every_kind_of_conversation(self):
        for kind, author in (("dm", ""), ("channel", "PY2 [móvel] ]x"), ("room", 0x0A0B0C0D)):
            text = reactions.encode_meshcore(kind, "👍🏽", "oi", 1799999000, author)
            parsed = reactions.parse_meshcore(text, kind)
            self.assertEqual(parsed["emoji"], "👍🏽", kind)
            self.assertEqual(parsed["hash"], reactions.message_hash("oi", None if kind == "room" else 1799999000))
        self.assertTrue(text.startswith("@[0A0B0C0D]"))

    def test_old_order_and_lookalike_letters_are_read(self):
        self.assertEqual(reactions.parse_meshcore("👍@[Ana]\nOIL00000", "channel"),
                         {"emoji": "👍", "hash": "01100000", "author": "Ana"})

    def test_ordinary_text_is_not_a_reaction(self):
        for text in ("oi\n5t8gmqr5", "👍", "👍👍\n5t8gmqr5", "👍\n5t8gmqr", "👍\n5t8gmqru"):
            self.assertIsNone(reactions.parse_meshcore(text, "dm"), text)


class MeshtasticReactions(MeshtasticBase):
    def test_received_reaction_joins_the_message_and_is_not_a_conversation(self):
        self.hear(500, "Bom dia")
        self.hear(501, "👍", sender=OTHER, emoji=1, replyId=500)
        self.hear(502, "👍", sender=OTHER, emoji=1, replyId=500)
        rows = self.db.message_rows()
        self.assertEqual([r["text"] for r in rows], ["Bom dia"])
        self.assertEqual(rows[0]["reactions"], [{"emoji": "👍", "count": 1, "nodes": [OTHER], "own": False}])

    def test_reaction_to_an_unknown_message_is_kept_as_text(self):
        self.hear(501, "👍", emoji=1, replyId=999)
        self.assertEqual(self.row()["text"], "👍")

    def test_reply_without_emoji_flag_stays_a_message(self):
        self.hear(500, "Bom dia")
        self.hear(501, "👍", sender=OTHER, replyId=500)
        self.assertEqual(len(self.db.message_rows()), 2)

    def test_sending_uses_the_protocol_fields_and_refuses_repeats(self):
        self.hear(500, "Oi", to=OWN)
        message = self.row()["id"]
        self.manager.react(message, "❤️")
        packet, to, want_ack = self.packets[0]
        self.assertEqual((packet.decoded.emoji, packet.decoded.reply_id, packet.decoded.payload.decode()), (1, 500, "❤️"))
        self.assertEqual((to, want_ack), ("!%08x" % PEER, True))
        self.assertTrue(self.row()["reactions"][0]["own"])
        with self.assertRaisesRegex(ValueError, "já reagiu"):
            self.manager.react(message, "❤️")
        with self.assertRaisesRegex(ValueError, "emoji"):
            self.manager.react(message, "ok")

    def test_reaction_to_a_resent_message_finds_it_by_any_attempt(self):
        self.manager.send_text(self.source, PEER, "Oi")
        self.ack(1001, OWN, "MAX_RETRANSMIT")
        self.retry.tick(now_ms() + 3 * MINUTE)
        self.hear(700, "🎉", to=OWN, emoji=1, replyId=1001)
        self.assertEqual(self.row()["reactions"][0]["emoji"], "🎉")

    def test_bridge_does_not_relay_reactions(self):
        self.manager.bridge = Mock()
        self.hear(500, "Bom dia")
        self.hear(501, "👍", sender=OTHER, emoji=1, replyId=500)
        self.assertEqual(self.manager.bridge.observe.call_count, 1)

    def test_deleting_messages_deletes_what_hangs_from_them(self):
        self.hear(500, "Bom dia")
        self.hear(501, "👍", sender=OTHER, emoji=1, replyId=500)
        self.manager.send_text(self.source, PEER, "Oi")
        self.db.purge("messages")
        for table in ("message_reactions", "message_sends"):
            self.assertEqual(self.db._rows("SELECT * FROM " + table), [], table)


class Pieces(unittest.TestCase):
    def test_same_cuts_as_the_android_app(self):
        self.assertEqual(pieces_of("Bom dia", 220), ["Bom dia"])
        family = "👨\u200d👩\u200d👧"
        pieces = pieces_of(family * 20, 100)
        self.assertEqual("".join(p[4:] for p in pieces), family * 20)
        self.assertTrue(all(p[4:].startswith("👨") for p in pieces))
        answer = pieces_of("↪ Ana: Tudo bem?\n" + ("sim " * 100).strip(), 160)
        self.assertTrue(answer[0].startswith("↪ Ana: Tudo bem?\n1/3 sim"))
        self.assertTrue(all(len(p.encode()) <= 160 for p in answer) and not any("↪" in p for p in answer[1:]))
        self.assertEqual(len(pieces_of("a" * 9 * 216, 220)), 9)
        self.assertIsNone(pieces_of("a" * (9 * 216 + 1), 220))
        self.assertIsNone(pieces_of("↪ Ana: " + "b" * 60 + "\n" + "c" * 100, 90))
        self.assertTrue(all(len(p.encode()) <= 100 for p in pieces_of("e" + "\u0301" * 200, 100)))


class Retry(MeshtasticBase):
    def test_private_message_waits_longer_each_time_and_stops_at_the_limit(self):
        clock, gaps = now_ms(), []
        with patch("mesh_analyzer.message_retry.now_ms", lambda: clock), patch("mesh_analyzer.message_receipts.now_ms", lambda: clock), \
                patch("mesh_analyzer.transports.now_ms", lambda: clock):
            self.manager.send_text(self.source, PEER, "Oi")
            last = clock
            for _ in range(24 * 60 * 2):
                clock += MINUTE // 2
                if self.retry.tick(clock):
                    gaps.append((clock - last) / MINUTE)
                    last = clock
        self.assertEqual(len(self.sent), MAX_TRIES)
        # A primeira espera é a da confirmação, que passa de 3 min; daí em diante vale a tabela.
        self.assertEqual(gaps, [3.5, 5, 15, 45, 120, 240, 480])
        self.assertEqual((self.row()["state"], self.row()["next_try_ms"]), ("failed", None))

    def test_radio_giving_up_queues_and_hearing_the_node_sends_at_once(self):
        self.manager.send_text(self.source, PEER, "Oi")
        self.ack(1001, OWN, "MAX_RETRANSMIT")
        self.assertEqual(self.row()["state"], "queued")
        self.assertEqual(self.retry.tick(), 0)
        self.manager._on_packet({"from": PEER, "to": ALL, "id": 9, "viaMqtt": True, "decoded": {"portnum": "POSITION_APP"}}, self.iface)
        self.assertEqual(self.retry.tick(), 0, "ouvir pela internet não conta")
        self.manager._on_packet({"from": PEER, "to": ALL, "id": 10, "decoded": {"portnum": "POSITION_APP"}}, self.iface)
        self.assertEqual(self.retry.tick(), 1)
        self.assertEqual((self.row()["state"], self.row()["tries"]), ("accepted_by_radio", 2))

    def test_confirmation_of_an_earlier_attempt_counts(self):
        self.manager.send_text(self.source, PEER, "Oi")
        self.ack(1001, OWN, "MAX_RETRANSMIT")
        self.retry.tick(now_ms() + 3 * MINUTE)
        self.ack(1001)
        self.assertEqual((self.row()["state"], self.row()["next_try_ms"]), ("delivered", None))

    def test_propagated_private_message_is_still_insisted_on(self):
        self.manager.send_text(self.source, PEER, "Oi")
        self.ack(1001, OWN)
        self.assertEqual(self.row()["state"], "mesh_propagated")
        self.assertEqual(self.retry.tick(now_ms() + 3 * MINUTE), 1)
        self.assertEqual(self.row()["state"], "mesh_propagated")
        self.ack(1002)
        self.assertEqual(self.row()["state"], "delivered")

    def test_channel_message_goes_again_with_the_same_packet_number(self):
        self.manager.send_text(self.source, "^all", "A", 2)
        self.ack(1001, OWN, "MAX_RETRANSMIT")
        self.assertEqual(self.row()["state"], "queued")
        self.assertEqual(self.retry.tick(now_ms() + 3 * MINUTE), 1)
        packet, to, _ = self.packets[0]
        self.assertEqual((packet.id, packet.channel, packet.decoded.payload, to), (1001, 2, b"A", "^all"))
        self.ack(1001, OWN)
        self.assertEqual((self.row()["state"], self.row()["next_try_ms"], self.row()["tries"]), ("mesh_propagated", None, 2))

    def test_hopeless_errors_automatic_messages_and_the_switch(self):
        self.manager.send_text(self.source, PEER, "A")
        self.ack(1001, OWN, "TOO_LARGE")
        self.assertEqual(self.row()["state"], "failed")
        self.manager.send_text(self.source, PEER, "B", once=True)
        self.ack(1002, OWN, "MAX_RETRANSMIT")
        self.assertEqual(self.row()["state"], "failed")
        self.manager.send_text(self.source, PEER, "C")
        self.ack(1003, OWN, "MAX_RETRANSMIT")
        self.assertEqual(self.row()["state"], "queued")
        self.db.set_system_settings({"message_retry": False})
        self.assertEqual(self.retry.tick(now_ms() + 3 * MINUTE), 0)
        self.assertEqual(self.row()["state"], "failed")

    def test_message_written_without_radio_survives_closing_and_leaves_in_order(self):
        self.manager._set(self.source, "disconnected")
        self.manager._interfaces.clear()
        with self.db._lock, self.db._db:
            self.db._db.execute("UPDATE sources SET config=? WHERE id=?", ('{"port":"COM1","node_num":%d}' % OWN, self.source))
        first = self.manager.write_message(None, PEER, "um")
        self.manager.write_message(self.source, PEER, "dois")
        self.assertEqual((first["state"], self.row()["next_try_ms"] is None), ("waiting_radio", False))
        self.db.close()
        self.db = Database(Path(self.tmp.name) / "m.db")
        self.manager = SourceManager(self.db)
        self.retry = self.manager.retry = self.manager.message_receipts.retry = MessageRetry(self.db, self.manager)
        self.assertEqual(self.retry.tick(), 0)
        self.manager._interfaces[self.source] = self.iface
        self.manager._set(self.source, "connected")
        self.iface.myInfo = {"my_node_num": OTHER}
        self.assertEqual(self.retry.tick(), 0, "nunca por outro rádio")
        self.iface.myInfo = {"my_node_num": OWN}
        self.assertEqual([self.retry.tick(), self.retry.tick(), self.retry.tick()], [1, 1, 0])
        self.assertEqual([t for t, _, _ in self.sent], ["um", "dois"])
        self.assertEqual({r["state"] for r in self.db.message_rows()}, {"accepted_by_radio"})

    def test_waiting_message_follows_the_same_radio_to_another_connection(self):
        self.manager._set(self.source, "disconnected")
        self.manager.write_message(self.source, PEER, "um")
        other = self.db.upsert_source({"name": "BLE", "kind": "ble", "config": {"address": "AA"}, "enabled": True})["id"]
        self.manager._interfaces.clear()
        self.manager._interfaces[other] = self.iface
        self.manager._set(other, "connected")
        self.assertEqual(self.retry.tick(), 1)
        self.assertEqual(self.row()["source_id"], other)
        self.ack(1001)
        self.assertEqual(self.row()["state"], "delivered")

    def test_waiting_message_ends_after_three_days_or_when_stopped(self):
        self.manager._set(self.source, "disconnected")
        self.manager.write_message(self.source, PEER, "um")
        self.db.set_system_settings({"message_retry": False})
        self.retry.tick(now_ms() + 71 * 60 * MINUTE)
        self.assertEqual(self.row()["state"], "waiting_radio")
        self.retry.tick(now_ms() + 73 * 60 * MINUTE)
        self.assertEqual(self.row()["state"], "failed")
        self.manager.write_message(self.source, PEER, "dois")
        self.retry.stop_message(self.row()["id"])
        self.assertEqual((self.row()["state"], self.row()["next_try_ms"]), ("failed", None))

    def test_long_message_goes_in_numbered_blocks_with_a_pause(self):
        result = self.manager.write_message(self.source, "^all", "palavra " * 60)
        self.assertEqual((result["pieces"], len(self.sent)), (3, 1))
        self.assertEqual(self.retry.tick(), 0)
        self.assertEqual(self.retry.tick(now_ms() + 5100), 1)
        self.assertEqual(self.retry.tick(now_ms() + 10100), 1)
        self.assertEqual([t[:4] for t, _, _ in self.sent], ["1/3 ", "2/3 ", "3/3 "])
        with self.assertRaisesRegex(ValueError, "longa demais"):
            self.manager.write_message(self.source, "^all", "a" * 2000)

    def test_packets_that_arrive_while_connecting_are_kept(self):
        other = SimpleNamespace()
        self.manager._on_packet({"from": PEER, "id": 1}, other)
        self.assertFalse(self.manager._early, "fora de uma conexão, não há o que guardar")

        def opened(*_args):
            self.manager._on_packet({"from": PEER, "to": OWN, "id": 77, "decoded": {
                "portnum": "TEXT_MESSAGE_APP", "text": "guardada"}}, self.iface)
            return self.iface
        self.manager._interfaces.clear()
        self.manager.bridge = Mock()
        self.iface.close = lambda: None
        with patch.object(self.manager, "_open_serial", opened), patch.object(self.manager, "_ensure_pubsub"):
            self.manager.connect(self.source)
            for _ in range(100):
                if self.db.message_rows():
                    break
                time.sleep(.05)
            self.manager.close()
        self.assertEqual([r["text"] for r in self.db.message_rows()], ["guardada"])
        self.manager.bridge.observe.assert_not_called()

    def test_user_can_stop_or_hurry(self):
        self.manager.send_text(self.source, PEER, "Oi")
        with self.assertRaises(ValueError):
            self.retry.stop_message(self.row()["id"])
        self.ack(1001, OWN, "MAX_RETRANSMIT")
        self.retry.send_now(self.row()["id"])
        self.assertEqual(self.retry.tick(), 1)
        self.ack(1002, OWN, "MAX_RETRANSMIT")
        self.retry.stop_message(self.row()["id"])
        self.assertEqual(self.row()["state"], "failed")
        self.assertEqual(self.retry.tick(now_ms() + 60 * MINUTE), 0)

    def test_waits_for_the_radio_and_for_a_free_channel(self):
        self.manager.send_text(self.source, PEER, "Oi")
        self.ack(1001, OWN, "MAX_RETRANSMIT")
        later = now_ms() + 3 * MINUTE
        self.manager._set(self.source, "disconnected")
        self.assertEqual(self.retry.tick(later), 0)
        self.manager._set(self.source, "connected")
        self.db.add_rf_sample(self.source, OWN, now_ms(), channel_util=60.0)
        self.assertEqual(self.retry.tick(later), 0)
        self.assertEqual(self.retry.tick(now_ms() + 20 * MINUTE), 1)


class MeshCoreFake(FakeMeshCore):
    """O rádio simulado, com ajustes que se gravam, CLI de repetidor e ACK por tentativa."""

    def __init__(self):
        super().__init__()
        self.self_info.update(radio_cr=5, max_tx_power=22, telemetry_mode_base=2, telemetry_mode_loc=0, telemetry_mode_env=0,
                              adv_loc_policy=1, multi_acks=0)
        self.node = {"name": "Torre", "tx": "20", "repeat": "on", "radio": "915.8000000,250.00,10,5"}
        self.tags, self.stuck, self.mute = True, set(), set()

    async def reply(self, contact, text):
        await self.subs[EventType.CONTACT_MSG_RECV](event(EventType.CONTACT_MSG_RECV, {
            "pubkey_prefix": contact["public_key"][:12], "txt_type": 1, "text": text, "sender_timestamp": int(time.time())}))

    def run_cli(self, command):
        verb, _, rest = command.partition(" ")
        name, _, value = rest.partition(" ")
        if verb == "get":
            return "> " + self.node[name] if name in self.node else "??: " + name
        if verb == "set":
            if name not in self.stuck:
                self.node[name] = value
            return "OK"
        if verb == "password":
            return "password now: " + rest
        return "OK"

    async def answer(self, name, args, kwargs):
        if name in self.fail:
            return event(EventType.ERROR, {})
        if name == "send_msg":
            return event(EventType.MSG_SENT, {"expected_ack": bytes([1, 2, 3, kwargs["attempt"]])})
        if name == "send_appstart":
            return event(EventType.SELF_INFO, dict(self.self_info))
        if name == "set_name":
            self.self_info["name"] = args[0]
        elif name == "set_tx_power" and "tx" not in self.stuck:
            self.self_info["tx_power"] = args[0]
        elif name == "set_radio":
            self.self_info.update(radio_freq=int(args[0] * 1000) / 1000, radio_bw=int(args[1] * 1000) / 1000, radio_sf=args[2], radio_cr=args[3])
        elif name == "set_other_params_from_infos":
            self.self_info.update(args[0])
        elif name == "send_path_discovery_sync":
            return event(EventType.PATH_RESPONSE, {"out_path": "77", "out_path_len": 1, "out_path_hash_len": 1,
                                                   "in_path": "99", "in_path_len": 1, "in_path_hash_len": 1})
        elif name == "send_cmd":
            contact, command = args[0], args[1]
            if command == "reboot" or command.split("|")[-1] in self.mute:
                return event(EventType.MSG_SENT, {})
            tag, plain = (command[:3], command[3:]) if command[2:3] == "|" else ("", command)
            text = tag + self.run_cli(plain) if self.tags or not tag else "Unknown command"
            asyncio.get_running_loop().call_later(0.01, lambda: asyncio.ensure_future(self.reply(contact, text)))
            return event(EventType.MSG_SENT, {})
        else:
            return await super().answer(name, args, kwargs)
        return event(EventType.OK, {})


class MeshCoreBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "m.db")
        self.sid = self.db.upsert_source({"name": "MeshCore", "kind": "serial", "config": {"port": "COM9", "protocol": "meshcore"},
                                          "enabled": False})["id"]
        self.manager = SourceManager(self.db)
        self.fake = MeshCoreFake()

        async def factory(kind, conf):
            return self.fake
        self.iface = MeshCoreInterface("serial", {"port": "COM9"}, on_packet=self.manager._on_packet, factory=factory,
                                       on_event=self.manager._on_meshcore_event, source_id=self.sid)
        self.manager._interfaces[self.sid] = self.iface
        self.manager._set(self.sid, "connected")
        self.manager.ingest.seed_from_interface(self.sid, self.iface)
        self.retry = MessageRetry(self.db, self.manager)
        self.manager.retry = self.manager.message_receipts.retry = self.retry

    def tearDown(self):
        self.iface.close()
        self.db.close()
        self.tmp.cleanup()

    def push(self, kind, payload):
        asyncio.run_coroutine_threadsafe(self.fake.subs[kind](event(kind, payload)), self.iface._loop).result(5)

    def calls(self, name):
        return [c for c in self.fake.calls if c[0] == name]

    def post(self, text, author=FRIEND, ts=1799990000):
        self.push(EventType.CONTACT_MSG_RECV, {"pubkey_prefix": REP_HUB[:12], "txt_type": 2, "signature": author[:8],
                                               "text": text, "sender_timestamp": ts})


class MeshCoreMessages(MeshCoreBase):
    def test_everything_kept_by_the_radio_is_read_on_connecting_but_not_when_probing(self):
        kept = [event(EventType.CONTACT_MSG_RECV, {"pubkey_prefix": FRIEND[:12], "text": "m%d" % i, "sender_timestamp": 1799990000 + i})
                for i in range(3)]

        class Kept(MeshCoreFake):
            async def answer(self, name, args, kwargs):
                if name != "get_msg":
                    return await super().answer(name, args, kwargs)
                if not kept:
                    return event(EventType.NO_MORE_MSGS, {})
                message = kept.pop(0)
                await self.subs[EventType.CONTACT_MSG_RECV](message)
                return message

        async def factory(kind, conf):
            return Kept()
        got = []
        MeshCoreInterface("serial", {"port": "COM9"}, on_packet=None, factory=factory).close()
        self.assertEqual(len(kept), 3)
        iface = MeshCoreInterface("serial", {"port": "COM9"}, on_packet=lambda packet, interface: got.append(packet["decoded"].get("text")),
                                  factory=factory)
        for _ in range(60):
            if not kept:
                break
            time.sleep(.05)
        iface.close()
        self.assertEqual([t for t in got if t], ["m0", "m1", "m2"])

    def test_resend_keeps_the_time_and_raises_the_attempt(self):
        self.manager.send_text(self.sid, node_num(FRIEND), "Oi")
        self.retry.tick(now_ms() + 4 * MINUTE)
        self.retry.tick(now_ms() + 4 * MINUTE)
        sends = self.calls("send_msg")
        self.assertEqual([c[2]["attempt"] for c in sends], [0, 1])
        self.assertEqual(sends[0][2]["timestamp"], sends[1][2]["timestamp"])
        self.push(EventType.ACK, {"code": "01020301"})
        self.assertEqual(self.db.message_rows()[0]["state"], "delivered")

    def test_reactions_in_private_and_channel(self):
        self.manager.send_text(self.sid, node_num(FRIEND), "Tudo bem?")
        stamp = self.calls("send_msg")[0][2]["timestamp"]
        code = reactions.message_hash("Tudo bem?", stamp)
        self.push(EventType.CONTACT_MSG_RECV, {"pubkey_prefix": FRIEND[:12], "txt_type": 0, "text": "👍\n" + code.upper(),
                                               "sender_timestamp": stamp + 9})
        rows = self.db.message_rows()
        self.assertEqual((len(rows), rows[0]["reactions"][0]["nodes"]), (1, [node_num(FRIEND)]))
        self.push(EventType.CHANNEL_MSG_RECV, {"text": "Zé: olá: tudo?", "channel_idx": 1, "sender_timestamp": 1799999000})
        message = next(r for r in self.db.message_rows() if r["text"] == "olá: tudo?")
        self.manager.react(message["id"], "🎉")
        self.assertEqual(self.calls("send_chan_msg")[0][1], (1, "@[Zé]🎉\n5t8gmqr5"))
        self.push(EventType.CHANNEL_MSG_RECV, {"text": "Ana: @[Zé]🎉\n5t8gmqr5", "channel_idx": 1, "sender_timestamp": 1799999100})
        message = next(r for r in self.db.message_rows() if r["text"] == "olá: tudo?")
        self.assertEqual((message["reactions"][0]["count"], message["reactions"][0]["own"]), (2, True))
        self.assertEqual(len(self.db.message_rows()), 2)

    def test_room_posts_keep_their_author_and_are_not_private(self):
        alerts, auto = AlertCenter(self.db, self.manager), MessageAutomation(self.db, self.manager)
        own = {node_num(SELF_KEY)}
        config = {"direct_messages": True, "mentions": True}
        alerts._messages(config, own, now_ms())
        auto.save_config({"enabled": True})
        auto.save_reply({"trigger": "teste", "response": "ok"})
        auto.run_replies()
        self.post("teste", ts=int(time.time()))
        row = self.db.message_rows()[0]
        self.assertEqual((row["from_node"], row["author_node"]), (node_num(REP_HUB), node_num(FRIEND)))
        self.assertEqual(alerts._messages(config, own, now_ms()), [])
        self.assertEqual(auto.run_replies(), 0)
        self.post("PT2VHF Base, na escuta?", ts=int(time.time()))
        self.assertEqual(alerts._messages(config, own, now_ms())[0]["kind"], "mention")

    def test_two_posts_in_the_same_second_are_both_kept(self):
        self.post("um")
        self.post("dois", author=REP_A)
        self.assertEqual(len(self.db.message_rows()), 2)

    def test_room_reaction_names_the_author_key(self):
        self.post("bom dia")
        self.manager.react(self.db.message_rows()[0]["id"], "👍")
        self.assertEqual(self.calls("send_msg")[0][1][1], "@[%s]👍\n3ka67p9h" % FRIEND[:8].upper())
        self.post("@[%s]👍\n3ka67p9h" % FRIEND[:8].upper(), author=REP_A)
        self.assertEqual(self.db.message_rows()[0]["reactions"][0]["nodes"][-1], node_num(REP_A))

    def test_marked_rooms_are_entered_again_on_each_connection(self):
        auto, room = MeshCoreAutomation(self.db, self.manager), node_num(REP_HUB)
        auto.set_password(room, "secreta")
        auto.set_auto_room(room, True)
        self.assertEqual(auto.enter_rooms(), room)
        self.assertIsNone(auto.enter_rooms())
        self.iface.logins.clear()
        auto.set_password(room, "errada")
        now = now_ms()
        self.assertEqual(auto.enter_rooms(now), room)
        self.assertIsNone(auto.enter_rooms(now + MINUTE), "recua depois de falhar")
        self.assertEqual(auto.enter_rooms(now + 6 * MINUTE), room)
        auto.set_auto_room(room, False)
        self.assertEqual(auto.auto_rooms(), [])


class MeshCoreAdmin(MeshCoreBase):
    def setUp(self):
        super().setUp()
        self.torre = node_num(REP_A)

    def test_read_write_and_confirm(self):
        self.assertEqual(meshcore_admin.read_field(self.iface, self.torre, "tx")["value"], "20")
        self.assertFalse(meshcore_admin.read_field(self.iface, self.torre, "cad")["supported"])
        result = meshcore_admin.write_field(self.iface, self.torre, "tx", "17")
        self.assertEqual((result["value"], result["confirmed"]), ("17", True))
        self.fake.stuck.add("tx")
        self.assertFalse(meshcore_admin.write_field(self.iface, self.torre, "tx", "10")["confirmed"])
        radio = meshcore_admin.write_field(self.iface, self.torre, "radio", "915.8, 125, 9, 5")
        self.assertTrue(radio["confirmed"] and radio["reboot"])

    def test_old_firmware_without_command_tags(self):
        self.fake.tags = False
        self.assertEqual(meshcore_admin.read_field(self.iface, self.torre, "name")["value"], "Torre")

    def test_late_reply_is_not_taken_for_the_next_command(self):
        self.fake.mute.add("get name")
        with self.assertRaisesRegex(RuntimeError, "Sem resposta"):
            self.iface.admin_command(self.torre, "get name", timeout=0.05)
        self.fake.mute.add("get tx")
        contact = self.iface.contact(self.torre)
        self.iface._loop.call_soon_threadsafe(lambda: (
            self.iface._loop.call_later(0.1, lambda: asyncio.ensure_future(self.fake.reply(contact, "01|> Torre"))),
            self.iface._loop.call_later(0.2, lambda: asyncio.ensure_future(self.fake.reply(contact, "02|> 20")))))
        self.assertEqual(self.iface.admin_command(self.torre, "get tx", timeout=3), "> 20")

    def test_invalid_values_never_reach_the_air(self):
        before = len(self.fake.calls)
        for name, value in (("tx", "99"), ("tx", "1\nreboot"), ("repeat", "talvez"), ("radio", "915.8"), ("advert.interval", "10"),
                            ("allow.read.only", "on"), ("prv.key", "x"), ("name", "")):
            with self.assertRaises(ValueError, msg=name):
                meshcore_admin.write_field(self.iface, self.torre, name, value)
        with self.assertRaises(ValueError):
            meshcore_admin.action(self.iface, self.torre, "erase")
        with self.assertRaises(ValueError):
            meshcore_admin.read_field(self.iface, node_num(FRIEND), "tx")
        self.assertEqual(len(self.fake.calls), before)
        self.assertEqual(meshcore_admin.clean_value(meshcore_admin.BY_NAME["advert.interval"], "0"), "0")

    def test_password_and_reboot(self):
        self.assertEqual(meshcore_admin.set_admin_password(self.iface, self.torre, "nova"), {"ok": True})
        self.assertEqual(meshcore_admin.action(self.iface, self.torre, "reboot"), {"reply": ""})


class MeshCoreSettings(MeshCoreBase):
    def test_only_what_changed_is_written_and_everything_is_read_back(self):
        current = meshcore_settings.read(self.iface)["values"]
        result = meshcore_settings.apply(self.iface, {**current, "name": "Casa", "radio_freq": 869.618, "telemetry_mode_loc": 1})
        self.assertTrue(result["ok"], result["results"])
        self.assertEqual({r["field"]: r["state"] for r in result["results"]},
                         {"name": "confirmed", "telemetry_mode_loc": "confirmed", "radio_freq": "confirmed"})
        self.assertEqual(self.calls("set_tx_power"), [])
        self.assertEqual(self.fake.self_info["telemetry_mode_base"], 2, "os demais do mesmo comando não mudam")

    def test_value_the_radio_did_not_keep_and_refusal(self):
        self.fake.stuck.add("tx")
        result = meshcore_settings.apply(self.iface, {"tx_power": 10})
        self.assertEqual((result["ok"], result["results"][0]["state"]), (False, "different"))
        self.fake.fail.add("set_name")
        result = meshcore_settings.apply(self.iface, {"name": "Casa", "radio_sf": 9})
        self.assertEqual([r["state"] for r in result["results"]], ["refused", "skipped"])
        self.assertEqual(self.calls("set_radio"), [])

    def test_invalid_settings_are_refused(self):
        for changes in ({}, {"name": ""}, {"tx_power": 23}, {"radio_sf": 13}, {"radio_bw": 100}, {"ble_pin": "12"},
                        {"latitude": 91}, {"private_key": "x"}, {"path_hash_mode": 3}, {"tx_power": 20}):
            with self.assertRaises(ValueError, msg=str(changes)):
                meshcore_settings.apply(self.iface, changes)


class Routes(MeshCoreBase):
    def answer(self, target, kind):
        self.manager.queries.last_sent.clear()
        self.manager.queries.start(self.sid, target, kind)
        for _ in range(200):
            row = self.manager.queries.status(target)[0]
            if row["state"] != "awaiting_reply":
                return row
            time.sleep(0.01)
        self.fail("sem resposta")

    def test_repeater_route_has_the_snr_of_every_step(self):
        detail = self.answer(node_num(REP_FAR), "traceroute")["route_detail"]
        hub, far, own = node_num(REP_HUB), node_num(REP_FAR), node_num(SELF_KEY)
        self.assertEqual([(h["node"], h["snr_db"]) for h in detail["towards"]], [(own, None), (hub, 5.25), (far, 3.0)])
        self.assertEqual([(h["node"], h["snr_db"]) for h in detail["back"]], [(far, None), (hub, 4.5), (own, 6.0)])

    def test_companion_route_shows_an_unknown_repeater_by_its_prefix(self):
        detail = self.answer(node_num(FRIEND), "traceroute")["route_detail"]
        self.assertEqual([h["node"] for h in detail["towards"]], [node_num(SELF_KEY), node_num(REP_HUB), node_num(FRIEND)])
        self.assertEqual((detail["back"][1]["node"], detail["back"][1]["hash"]), (None, "99"))

    def test_telemetry_feeds_the_node_voltage(self):
        self.assertEqual(self.answer(node_num(REP_A), "telemetry")["response"]["lpp"][0]["value"], 4.05)
        row = self.db._rows("SELECT voltage FROM nodes WHERE node_num=?", (node_num(REP_A),))[0]
        self.assertEqual(row["voltage"], 4.05)

    def test_what_meshcore_does_not_have_and_failures(self):
        with self.assertRaisesRegex(ValueError, "não suportada"):
            self.manager.queries.start(self.sid, node_num(REP_A), "nodeinfo")
        self.fake.fail.add("send_trace")
        self.assertEqual(self.answer(node_num(REP_FAR), "traceroute")["state"], "error")


class MeshtasticRoute(MeshtasticBase):
    def test_snr_is_converted_and_unknown_values_are_told_apart(self):
        self.iface.sendData = lambda *a, **k: {"id": 5555}
        self.iface.sendTraceRoute = lambda *a, **k: None
        self.manager.queries.start(self.source, PEER, "traceroute")
        self.manager._on_packet({"from": PEER, "to": OWN, "id": 1, "decoded": {"portnum": "TRACEROUTE_APP", "requestId": 5555,
            "traceroute": {"route": [OTHER, ALL], "snrTowards": [22, -128, -30], "routeBack": [], "snrBack": [8]}}}, self.iface)
        detail = self.manager.queries.status(PEER)[0]["route_detail"]
        self.assertEqual([(h["node"], h["snr_db"]) for h in detail["towards"]],
                         [(OWN, None), (OTHER, 5.5), (None, None), (PEER, -7.5)])
        self.assertEqual([(h["node"], h["snr_db"]) for h in detail["back"]], [(PEER, None), (OWN, 2.0)])


class MeshtasticSettings(MeshtasticBase):
    def radio(self, name="Base", hops=3, mqtt=False):
        node = SimpleNamespace(localConfig=localonly_pb2.LocalConfig(), moduleConfig=localonly_pb2.LocalModuleConfig(),
                               channels=[], calls=[])
        node.localConfig.lora.hop_limit = hops
        node.moduleConfig.mqtt.enabled = mqtt
        node.writeConfig = node.calls.append
        node.setOwner = lambda *a, **k: node.calls.append(("owner", a, k))
        node.beginSettingsTransaction = lambda: node.calls.append("begin")
        node.commitSettingsTransaction = lambda: node.calls.append("commit")
        user = {"longName": name, "shortName": "BASE", "isLicensed": True}
        return SimpleNamespace(myInfo={"my_node_num": OWN}, localNode=node, metadata=None, nodesByNum={OWN: {"user": user}})

    def setUp(self):
        super().setUp()
        self.iface = self.manager._interfaces[self.source] = self.radio()

    def apply(self, changes):
        data = self.manager.radio_config(self.source)
        return self.manager.update_device(self.source, data["full_revision"], changes)

    def test_owner_and_modules_go_in_one_transaction(self):
        sections = self.manager.radio_config(self.source)["editable_sections"]
        self.assertEqual(sections["owner"][0]["value"], "Base")
        self.assertIn("mqtt", sections)
        result = self.apply({"owner": {"long_name": "Casa"}, "mqtt": {"enabled": True}, "lora": {"hop_limit": 5}})
        self.assertTrue(result["success"])
        calls = self.iface.localNode.calls
        self.assertEqual((calls[0], calls[-1]), ("begin", "commit"))
        self.assertEqual(set(calls[1:3]), {"mqtt", "lora"})
        self.assertEqual(calls[3], ("owner", ("Casa", "BASE"), {"is_licensed": True, "is_unmessagable": None}))

    def test_new_connection_confirms_or_points_the_difference(self):
        self.apply({"owner": {"long_name": "Casa"}, "mqtt": {"enabled": True}})
        self.manager._verify_config(self.source, self.iface)
        self.assertEqual(self.manager.config_check(self.source)["state"], "waiting", "a mesma conexão não prova nada")
        self.manager._verify_config(self.source, self.radio("Casa", mqtt=True))
        self.assertEqual(self.manager.config_check(self.source)["state"], "confirmed")
        self.apply({"lora": {"hop_limit": 5}})
        self.manager._verify_config(self.source, self.radio(hops=3))
        self.assertEqual(self.manager.config_check(self.source), {"state": "different", "different": ["lora.hop_limit"]})

    def test_reconnects_when_the_radio_did_not_restart_and_gives_up_later(self):
        self.apply({"lora": {"hop_limit": 5}})
        self.assertFalse(self.manager._config_check_due(self.source, self.iface))
        with patch.object(transports, "CONFIG_RECONNECT_S", 0), patch.object(transports, "CONFIG_CHECK_LIMIT_S", -1):
            self.assertTrue(self.manager._config_check_due(self.source, self.iface))
            self.assertEqual(self.manager.config_check(self.source)["state"], "unknown")

    def test_invalid_values_change_nothing(self):
        for changes in ({"owner": {"short_name": "LONGO"}}, {"owner": {"id": "x"}}, {"mqtt": {"enabled": "sim"}},
                        {"mqtt": {"enabled": True, "password": ""}}, {"owner": {"long_name": "Base"}}):
            with self.assertRaises(ValueError, msg=str(changes)):
                self.apply(changes)
        self.assertEqual(self.iface.localNode.calls, [])
        self.assertFalse(self.iface.localNode.moduleConfig.mqtt.enabled)

    def test_failure_restores_what_was_not_sent(self):
        self.iface.localNode.writeConfig = Mock(side_effect=OSError)
        result = self.apply({"mqtt": {"enabled": True}})
        self.assertFalse(result["success"])
        self.assertFalse(self.iface.localNode.moduleConfig.mqtt.enabled)

    def test_mqtt_password_is_never_shown(self):
        self.iface.localNode.moduleConfig.mqtt.password = "segredo"
        self.assertNotIn("segredo", str(read_device(self.iface.localNode, None, self.manager._owner(self.iface))))


if __name__ == "__main__":
    unittest.main()

"""#220: ponte ligada ao SourceManager e ao enlace MQTT (rádios e broker simulados)."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from mesh_analyzer import bridge
from mesh_analyzer.bridge import BridgeMessage
from mesh_analyzer.bridge_service import BridgeService, MqttBridgeLink
from mesh_analyzer.database import Database
from mesh_analyzer.transports import SourceManager


class FakeRadio:
    def __init__(self, num, meshcore=False, nodes=None, fail=False):
        self.myInfo = {"my_node_num": num}
        self.localNode = SimpleNamespace(nodeNum=num)
        self.nodesByNum = nodes or {}
        self.is_meshcore = meshcore
        self.sent = []
        self.fail = fail
        self.event = threading.Event()

    def sendText(self, text, destinationId="^all", wantAck=False, channelIndex=0, onResponse=None):
        if self.fail:
            self.event.set()
            raise RuntimeError("rádio recusou")
        self.sent.append((text, destinationId, channelIndex))
        self.event.set()
        return {"id": len(self.sent)}

    def close(self):
        pass


class FakeLink:
    instances = []

    def __init__(self, conf, topic, gateway_id, on_message):
        self.conf, self.topic, self.gateway_id, self.on_message = conf, topic, gateway_id, on_message
        self.published = []
        FakeLink.instances.append(self)

    def start(self):
        pass

    def stop(self):
        pass

    def publish(self, channel, msg):
        self.published.append((channel, msg))
        return True

    def status(self):
        return {"state": "connected", "queued": 0}


def text_packet(text, frm, channel=0, to=0xFFFFFFFF, sender=None):
    p = {"from": frm, "to": to, "channel": channel, "id": int(time.time() * 1e6) & 0x7FFFFFFF,
         "decoded": {"portnum": "TEXT_MESSAGE_APP", "text": text}}
    if sender is not None:
        p["meshcore_sender"] = sender
    return p


def wait_for(predicate, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class BridgeServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.temp.name) / "b.db")
        self.mt_id = self.db.upsert_source({"name": "MT USB", "kind": "serial", "config": {"port": "COM1"}})["id"]
        self.mc_id = self.db.upsert_source({"name": "MC BLE", "kind": "ble",
                                            "config": {"address": "AA", "protocol": "meshcore"}})["id"]
        self.mq_id = self.db.upsert_source({"name": "Broker", "kind": "mqtt",
                                            "config": {"host": "localhost", "topic": "msh/#", "bridge": True}})["id"]
        self.sources = SourceManager(self.db)
        self.mt = FakeRadio(0x10, nodes={0x11: {"user": {"longName": "Alice"}}})
        self.mc = FakeRadio(0x20, meshcore=True)
        self.plug(self.mt_id, self.mt)
        self.plug(self.mc_id, self.mc)
        FakeLink.instances = []
        self.service = BridgeService(self.db, self.sources, link_factory=FakeLink)

    def tearDown(self):
        self.service.stop()
        self.sources._stop.set()
        self.db.close()
        self.temp.cleanup()

    def plug(self, sid, iface):
        self.sources._interfaces[sid] = iface
        self.sources._set(sid, "connected")

    def unplug(self, sid):
        self.sources._interfaces.pop(sid, None)
        self.sources._set(sid, "disconnected")

    def enable(self, routes, **extra):
        cfg = {"enabled": True, "gateway_id": "pc-analyzer", "meshtastic_source": self.mt_id,
               "meshcore_source": self.mc_id, "routes": routes, **extra}
        return self.service.save(cfg)

    def test_vem_desligada(self):
        self.assertFalse(self.db.bridge_settings()["enabled"])
        self.service.start()
        self.sources._on_packet(text_packet("bom dia", 0x11), interface=self.mt)
        time.sleep(0.1)
        self.assertEqual(self.mc.sent, [])

    def test_grupo_meshtastic_para_meshcore(self):
        self.enable([["meshtastic:0", "meshcore:0"]])
        self.sources._on_packet(text_packet("bom dia", 0x11), interface=self.mt)
        self.assertTrue(wait_for(lambda: self.mc.sent))
        self.assertEqual(self.mc.sent, [("[MT:Alice] bom dia", "^all", 0)])
        self.assertEqual(self.mt.sent, [])
        rows = self.db.message_rows()
        bridged = [r for r in rows if r["state"] == "bridged"]
        self.assertEqual(len(bridged), 1)
        self.assertEqual((bridged[0]["source_id"], bridged[0]["direction"], bridged[0]["text"]),
                         (self.mc_id, "tx", "[MT:Alice] bom dia"))
        st = self.service.status(log=True)
        self.assertEqual(st["counters"]["relayed"], 1)
        self.assertIn("meshtastic:0 -> meshcore:0 | Alice: bom dia", [x["line"] for x in st["log"]])

    def test_meshcore_para_meshtastic_corta_em_200(self):
        self.enable([["meshtastic:0", "meshcore:0"]])
        self.sources._on_packet(text_packet("é" * 150, 0x55, sender="Bob"), interface=self.mc)
        self.assertTrue(wait_for(lambda: self.mt.sent))
        text = self.mt.sent[0][0]
        self.assertTrue(text.startswith("[MC:Bob] éé"))
        self.assertLessEqual(len(text.encode()), 200)

    def test_prefixo_nao_e_repassado(self):
        self.enable([["meshtastic:0", "meshcore:0"]])
        self.sources._on_packet(text_packet("[MC:Bob] oi", 0x11), interface=self.mt)
        time.sleep(0.15)
        self.assertEqual(self.mc.sent, [])

    def test_mao_unica(self):
        self.enable([{"from": "meshcore:1", "to": "meshtastic:1"}])
        self.sources._on_packet(text_packet("oi", 0x11, channel=1), interface=self.mt)
        time.sleep(0.15)
        self.assertEqual(self.mc.sent, [])
        self.sources._on_packet(text_packet("oi", 0x55, channel=1, sender="Bob"), interface=self.mc)
        self.assertTrue(wait_for(lambda: self.mt.sent))
        self.assertEqual(self.mt.sent, [("[MC:Bob] oi", "^all", 1)])

    def test_dm_e_proprio_no_ignorados(self):
        self.enable([["meshtastic:0", "meshcore:0"]])
        self.sources._on_packet(text_packet("oi", 0x11, to=0x10), interface=self.mt)
        self.sources._on_packet(text_packet("oi", 0x10), interface=self.mt)
        time.sleep(0.15)
        self.assertEqual(self.mc.sent, [])

    def test_mqtt_publica_e_recebe(self):
        self.enable([["meshtastic:0", "meshcore:0", "mqtt:publico"]], mqtt_source=self.mq_id)
        link = FakeLink.instances[-1]
        self.assertEqual((link.topic, link.gateway_id), ("meshgateway", "pc-analyzer"))
        self.sources._on_packet(text_packet("bom dia", 0x11), interface=self.mt)
        self.assertEqual(link.published, [("publico", BridgeMessage("MT", "Alice", "bom dia"))])
        # Vinda de outro gateway (MeshCore remoto): vai só para o Meshtastic local (§9.3).
        link.on_message("publico", BridgeMessage("MC", "Carla", "olá"))
        self.assertTrue(wait_for(lambda: self.mt.sent))
        self.assertEqual(self.mt.sent, [("[MC:Carla] olá", "^all", 0)])
        self.assertEqual(self.mc.sent[:1], [("[MT:Alice] bom dia", "^all", 0)])
        time.sleep(0.1)
        self.assertEqual(len(self.mc.sent), 1)

    def test_radio_fora_do_ar_pausa_e_retoma(self):
        self.enable([["meshtastic:0", "meshcore:0"]])
        self.unplug(self.mc_id)
        self.sources._on_packet(text_packet("perdida", 0x11), interface=self.mt)
        self.assertEqual(self.service.status()["counters"]["paused"], 1)
        # Na fila antes da queda: espera o rádio voltar.
        self.plug(self.mc_id, self.mc)
        box = self.service.outboxes["meshcore"]
        self.unplug(self.mc_id)
        with self.service._lock:
            box.offer(("0", BridgeMessage("MT", "Alice", "na fila")))
        time.sleep(0.2)
        self.assertEqual(self.mc.sent, [])
        self.plug(self.mc_id, self.mc)
        self.assertTrue(wait_for(lambda: self.mc.sent, 3))
        self.assertEqual(self.mc.sent, [("[MT:Alice] na fila", "^all", 0)])

    def test_falha_ao_transmitir_conta_erro_e_segue(self):
        self.mc.fail = True
        self.enable([["meshtastic:0", "meshcore:0"]])
        self.sources._on_packet(text_packet("um", 0x11), interface=self.mt)
        self.assertTrue(wait_for(lambda: self.service.status()["counters"]["errors"] == 1))
        self.mc.fail = False
        self.sources._on_packet(text_packet("dois", 0x11), interface=self.mt)
        self.assertTrue(wait_for(lambda: self.mc.sent))
        self.assertEqual(self.mc.sent, [("[MT:Alice] dois", "^all", 0)])

    def test_fila_cheia_conta_descartadas(self):
        self.enable([["meshtastic:0", "meshcore:0"]],
                    limits={"meshcore": {"max_per_minute": 1, "burst": 1, "queue_size": 2}})
        for i in range(6):
            self.sources._on_packet(text_packet("m%d" % i, 0x11), interface=self.mt)
        self.assertTrue(wait_for(lambda: len(self.mc.sent) == 1))
        time.sleep(0.1)
        st = self.service.status()
        self.assertEqual(len(self.mc.sent), 1)
        self.assertEqual(st["counters"]["rate_dropped"] + st["queues"]["meshcore"] + 1, 6)
        self.assertGreaterEqual(st["counters"]["rate_dropped"], 3)

    def test_duplicada_contada(self):
        self.enable([["meshtastic:0", "meshcore:0"]])
        self.sources._on_packet(text_packet("igual", 0x11), interface=self.mt)
        self.sources._on_packet(text_packet("igual", 0x11), interface=self.mt)
        self.assertTrue(wait_for(lambda: self.mc.sent))
        self.assertEqual(self.service.status()["counters"]["duplicates"], 1)

    def test_desligar_para_de_repassar(self):
        self.enable([["meshtastic:0", "meshcore:0"]])
        self.service.save({"enabled": False})
        self.sources._on_packet(text_packet("depois", 0x11), interface=self.mt)
        time.sleep(0.15)
        self.assertEqual(self.mc.sent, [])


class SettingsAndRadioPairTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.temp.name) / "s.db")
        self.mt_id = self.db.upsert_source({"name": "MT", "kind": "serial", "config": {"port": "COM1"}})["id"]
        self.mc_id = self.db.upsert_source({"name": "MC", "kind": "tcp",
                                            "config": {"host": "10.0.0.2", "protocol": "meshcore"}})["id"]
        self.other = self.db.upsert_source({"name": "Outro", "kind": "tcp", "config": {"host": "10.0.0.3"}})["id"]
        self.rx = self.db.upsert_source({"name": "RX", "kind": "mqtt", "config": {"host": "h", "topic": "msh/#"}})["id"]

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def test_perfil_mqtt_precisa_da_opcao_ponte(self):
        self.assertFalse(self.db.source(self.rx)["config"]["bridge"])
        with self.assertRaises(ValueError):
            self.db.set_bridge_settings({"mqtt_source": self.rx})
        self.db.upsert_source({"id": self.rx, "config": {"bridge": True}})
        self.assertEqual(self.db.set_bridge_settings({"mqtt_source": self.rx})["mqtt_source"], self.rx)

    def test_protocolo_do_radio_confere(self):
        with self.assertRaises(ValueError):
            self.db.set_bridge_settings({"meshcore_source": self.mt_id})
        with self.assertRaises(ValueError):
            self.db.set_bridge_settings({"meshtastic_source": self.mc_id})
        with self.assertRaises(ValueError):
            self.db.set_bridge_settings({"meshtastic_source": self.rx})

    def test_configuracao_gravada_invalida_fica_desligada(self):
        self.db._set_setting("bridge", {"enabled": True, "routes": [["x:0"]]})
        self.assertFalse(self.db.bridge_settings()["enabled"])

    def test_par_da_ponte_conecta_junto(self):
        sources = SourceManager(self.db)
        sources._interfaces[self.mt_id] = FakeRadio(1)
        sources._set(self.mt_id, "connected")
        with sources._lock:
            self.assertTrue(sources._radio_busy(self.mc_id), "sem ponte: um rádio por vez")
        self.db.set_bridge_settings({"enabled": True, "meshtastic_source": self.mt_id, "meshcore_source": self.mc_id,
                                     "routes": [["meshtastic:0", "meshcore:0"]]})
        with sources._lock:
            self.assertFalse(sources._radio_busy(self.mc_id))
            self.assertFalse(sources._blocked_by_priority(self.mc_id))
            self.assertTrue(sources._radio_busy(self.other), "outro rádio continua esperando")
        sources._interfaces[self.mc_id] = FakeRadio(2, meshcore=True)
        sources._set(self.mc_id, "connected")
        self.db.set_preferred_radio(self.mc_id)
        self.assertEqual(sources.active_radio(), self.mc_id)
        self.db.set_preferred_radio(self.mt_id)
        self.assertEqual(sources.active_radio(), self.mt_id)
        sources._stop.set()


class FakeInfo:
    def __init__(self, rc=0):
        self.rc = rc


class FakePaho:
    def __init__(self):
        self.published = []
        self.subscribed = []
        self.fail_publish = False

    def subscribe(self, topic, qos=0):
        self.subscribed.append((topic, qos))

    def publish(self, topic, payload, qos=0, retain=False):
        if self.fail_publish:
            return FakeInfo(4)
        self.published.append((topic, payload, qos, retain))
        return FakeInfo(0)

    def disconnect(self):
        pass


class MqttLinkTests(unittest.TestCase):
    def link(self, received=None):
        return MqttBridgeLink({"host": "broker", "port": 1883}, "meshgateway", "pc-analyzer",
                              lambda ch, m: received.append((ch, m)) if received is not None else None)

    def test_valida_configuracao(self):
        with self.assertRaises(ValueError):
            MqttBridgeLink({"host": ""}, "meshgateway", "gw", print)
        with self.assertRaises(ValueError):
            MqttBridgeLink({"host": "h", "port": 70000}, "meshgateway", "gw", print)
        with self.assertRaises(ValueError):
            MqttBridgeLink({"host": "h"}, "meshgateway", "", print)
        self.assertEqual(MqttBridgeLink({"host": "h", "tls": True}, "t", "gw", print).port, 8883)

    def test_broker_fora_guarda_200_e_publica_ao_voltar(self):
        link = self.link()
        for i in range(201):
            link.publish("publico", BridgeMessage("MT", "A", "m%d" % i))
        self.assertEqual(link.status()["queued"], 200)
        self.assertEqual(link.dropped, 1)
        client = FakePaho()
        link._client = client
        link._on_connect(client, None, {}, 0, None)
        self.assertEqual(client.subscribed, [("meshgateway/#", 0)])
        self.assertEqual(len(client.published), 200)
        topic, payload, qos, retain = client.published[0]
        self.assertEqual((topic, qos, retain), ("meshgateway/publico", 0, False))
        self.assertEqual(json.loads(payload), {"gw": "pc-analyzer", "origin": "MT", "sender": "A", "text": "m0"})
        self.assertEqual(json.loads(client.published[-1][1])["text"], "m199")
        self.assertEqual(link.status()["queued"], 0)

    def test_publicacao_recusada_volta_para_a_fila(self):
        link = self.link()
        client = FakePaho()
        link._client = client
        link._on_connect(client, None, {}, 0, None)
        client.fail_publish = True
        link.publish("x", BridgeMessage("MT", "A", "t"))
        self.assertEqual(link.status()["queued"], 1)
        client.fail_publish = False
        link._on_disconnect(client, None)
        link._on_connect(client, None, {}, 0, None)
        self.assertEqual(len(client.published), 1)

    def test_recebe_e_ignora_eco_e_malformado(self):
        got = []
        link = self.link(got)
        msg = lambda topic, data: SimpleNamespace(topic=topic, payload=data if isinstance(data, bytes) else json.dumps(data).encode())
        link._on_message(None, None, msg("meshgateway/publico", {"gw": "gw-casa", "origin": "mt", "sender": "A", "text": "oi"}))
        link._on_message(None, None, msg("meshgateway/publico", {"gw": "pc-analyzer", "origin": "MT", "sender": "A", "text": "eco"}))
        link._on_message(None, None, msg("meshgateway/publico", b"lixo"))
        link._on_message(None, None, msg("meshgateway/publico", {"gw": "g", "origin": "ZZ", "sender": "A", "text": "x"}))
        self.assertEqual(got, [("publico", BridgeMessage("MT", "A", "oi"))])
        self.assertEqual(link.ignored["echo"], 1)
        self.assertEqual(link.ignored["malformed"], 1)
        self.assertEqual(link.ignored["origin"], 1)

    def test_reconecta_apos_falha_inesperada(self):
        attempts = []

        class Boom:
            def connect(self, *a, **k):
                attempts.append(time.monotonic())
                raise OSError("host ausente")

            def disconnect(self):
                pass

        link = MqttBridgeLink({"host": "nao-existe"}, "meshgateway", "gw", print, client_factory=Boom)
        self.assertEqual(MqttBridgeLink.RECONNECT_S, 5)
        link.RECONNECT_S = 0.05
        link.start()
        self.assertTrue(wait_for(lambda: len(attempts) >= 3))
        link.stop()
        self.assertEqual(link.status()["state"], "stopped")
        self.assertIn("host ausente", link.error)


if __name__ == "__main__":
    unittest.main()


class BridgeApiTests(unittest.TestCase):
    def test_api_le_e_grava_com_csrf(self):
        import urllib.error
        import urllib.request
        from http.server import ThreadingHTTPServer
        from mesh_analyzer.app import build_handler
        temp = tempfile.TemporaryDirectory()
        db = Database(Path(temp.name) / "api.db")
        mt = db.upsert_source({"name": "MT", "kind": "serial", "config": {"port": "COM1"}})["id"]
        mc = db.upsert_source({"name": "MC", "kind": "tcp", "config": {"host": "h", "protocol": "meshcore"}})["id"]
        sources = SourceManager(db)
        service = BridgeService(db, sources, link_factory=FakeLink)
        server = ThreadingHTTPServer(("127.0.0.1", 0), build_handler(db, sources, "csrf", "<html/>", bridge=service))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = "http://127.0.0.1:%d" % server.server_address[1]
        try:
            with urllib.request.urlopen(url + "/api/bridge") as resp:
                data = json.loads(resp.read())["data"]
            self.assertFalse(data["enabled"])
            self.assertTrue(data["suggested_gateway_id"].endswith("-analyzer"))
            with urllib.request.urlopen(url + "/api/state") as resp:
                self.assertFalse(json.loads(resp.read())["bridge"]["enabled"])
            body = json.dumps({"enabled": True, "gateway_id": "pc-analyzer", "meshtastic_source": mt,
                               "meshcore_source": mc, "routes": [["meshtastic:0", "meshcore:0"]]}).encode()
            req = urllib.request.Request(url + "/api/bridge/config", data=body, method="POST",
                                         headers={"Content-Type": "application/json"})
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req)
            self.assertEqual(cm.exception.code, 403)
            req.add_header("X-PT2VHF-CSRF", "csrf")
            with urllib.request.urlopen(req) as resp:
                self.assertTrue(json.loads(resp.read())["data"]["running"])
            bad = urllib.request.Request(url + "/api/bridge/config", method="POST",
                                         data=json.dumps({"routes": [["radio:0"]]}).encode(),
                                         headers={"Content-Type": "application/json", "X-PT2VHF-CSRF": "csrf"})
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(bad)
            self.assertEqual(cm.exception.code, 400)
            self.assertTrue(db.bridge_settings()["enabled"])
        finally:
            server.shutdown()
            server.server_close()
            service.stop()
            sources.close()
            db.close()
            temp.cleanup()

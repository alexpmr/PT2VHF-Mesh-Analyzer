"""#220: integração do enlace MQTT da ponte com um broker MQTT local (amqtt).

Teste simulado: broker real em 127.0.0.1, rádios falsos. Não substitui o teste
de interoperabilidade com o Mesh Gateway 0.3.0 nem o teste com hardware.
Pulado quando ``amqtt`` não está instalado (dependência só de teste).
"""
import asyncio
import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

try:
    from amqtt.broker import Broker
except ImportError:  # pragma: no cover - depende do ambiente
    Broker = None

from mesh_analyzer.bridge import BridgeMessage
from mesh_analyzer.bridge_service import BridgeService, MqttBridgeLink
from mesh_analyzer.database import Database
from mesh_analyzer.transports import SourceManager
from tests.test_bridge_service import FakeRadio, text_packet, wait_for


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class LocalBroker:
    def __init__(self, port):
        self.port = port
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.broker = None

    def start(self):
        async def go():
            b = Broker({"listeners": {"default": {"type": "tcp", "bind": "127.0.0.1:%d" % self.port}}})
            await b.start()
            return b
        self.broker = asyncio.run_coroutine_threadsafe(go(), self.loop).result(15)

    def stop(self):
        if self.broker is not None:
            asyncio.run_coroutine_threadsafe(self.broker.shutdown(), self.loop).result(15)
            self.broker = None
        self.loop.call_soon_threadsafe(self.loop.stop)


class Spy:
    """Cliente paho cru, para ver exatamente o que chega ao broker."""

    def __init__(self, port, topic="meshgateway/#"):
        import paho.mqtt.client as mqtt
        self.got = []
        self.ready = threading.Event()
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.client.on_connect = lambda c, u, f, rc, p: (c.subscribe(topic), self.ready.set())
        self.client.on_message = lambda c, u, m: self.got.append((m.topic, json.loads(m.payload), m.retain, m.qos))
        self.client.connect("127.0.0.1", port)
        self.client.loop_start()
        self.ready.wait(5)
        time.sleep(0.2)

    def close(self):
        self.client.loop_stop()
        self.client.disconnect()


@unittest.skipIf(Broker is None, "amqtt não instalado")
class MqttBrokerIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.port = free_port()
        self.broker = LocalBroker(self.port)
        self.links = []
        self.temp = tempfile.TemporaryDirectory()

    def tearDown(self):
        for link in self.links:
            link.stop()
        self.broker.stop()
        self.temp.cleanup()

    def link(self, gw, received):
        link = MqttBridgeLink({"host": "127.0.0.1", "port": self.port}, "meshgateway", gw,
                              lambda ch, m: received.append((ch, m)))
        self.links.append(link)
        link.start()
        return link

    def test_dois_gateways_entregam_sem_eco(self):
        self.broker.start()
        got_a, got_b = [], []
        a = self.link("gw-a", got_a)
        b = self.link("gw-b", got_b)
        self.assertTrue(wait_for(lambda: a.connected and b.connected, 10))
        time.sleep(0.3)
        a.publish("publico", BridgeMessage("MT", "Alice", "bom dia ç🙂"))
        b.publish("publico", BridgeMessage("MC", "Bob", "oi"))
        self.assertTrue(wait_for(lambda: got_a and got_b, 5))
        time.sleep(0.5)
        self.assertEqual(got_b, [("publico", BridgeMessage("MT", "Alice", "bom dia ç🙂"))])
        self.assertEqual(got_a, [("publico", BridgeMessage("MC", "Bob", "oi"))])
        self.assertEqual(a.ignored["echo"], 1)
        self.assertEqual(b.ignored["echo"], 1)

    def test_contrato_no_broker(self):
        self.broker.start()
        spy = Spy(self.port)
        try:
            a = self.link("pc-analyzer", [])
            self.assertTrue(wait_for(lambda: a.connected, 10))
            a.publish("publico", BridgeMessage("MT", "Alice", "bom dia"))
            self.assertTrue(wait_for(lambda: spy.got, 5))
            topic, payload, retain, qos = spy.got[0]
            self.assertEqual(topic, "meshgateway/publico")
            self.assertEqual(payload, {"gw": "pc-analyzer", "origin": "MT", "sender": "Alice", "text": "bom dia"})
            self.assertFalse(retain)
            self.assertEqual(qos, 0)
        finally:
            spy.close()

    def test_broker_fora_do_ar_guarda_e_publica_ao_voltar(self):
        got = []
        a = self.link("gw-a", [])
        for i in range(3):
            a.publish("publico", BridgeMessage("MT", "Alice", "m%d" % i))
        time.sleep(0.5)
        self.assertFalse(a.connected)
        self.assertEqual(a.status()["queued"], 3)
        self.broker.start()
        b = self.link("gw-b", got)
        self.assertTrue(wait_for(lambda: b.connected, 10))
        # Reconexão a cada 5 s: em até ~6 s o primeiro enlace volta e publica a fila.
        self.assertTrue(wait_for(lambda: len(got) == 3, 12), got)
        self.assertEqual([m.text for _, m in got], ["m0", "m1", "m2"])

    def test_ponte_completa_radio_mqtt_radio(self):
        """Analyzer A (rádio Meshtastic) → broker → Analyzer B (rádio MeshCore)."""
        self.broker.start()
        services = []

        def analyzer(name, gw, mt=None, mc=None):
            db = Database(Path(self.temp.name) / (name + ".db"))
            sources = SourceManager(db)
            cfg = {"enabled": True, "gateway_id": gw, "routes": [], "mqtt_topic": "meshgateway"}
            mq = db.upsert_source({"name": "Broker", "kind": "mqtt",
                                   "config": {"host": "127.0.0.1", "port": self.port, "topic": "x/#", "bridge": True}})["id"]
            cfg["mqtt_source"] = mq
            if mt:
                sid = db.upsert_source({"name": "MT", "kind": "serial", "config": {"port": "COM1"}})["id"]
                sources._interfaces[sid] = mt
                sources._set(sid, "connected")
                cfg["meshtastic_source"] = sid
                cfg["routes"] = [["meshtastic:0", "mqtt:publico"]]
            if mc:
                sid = db.upsert_source({"name": "MC", "kind": "tcp", "config": {"host": "h", "protocol": "meshcore"}})["id"]
                sources._interfaces[sid] = mc
                sources._set(sid, "connected")
                cfg["meshcore_source"] = sid
                cfg["routes"] = [["meshcore:0", "mqtt:publico"]]
            service = BridgeService(db, sources)
            service.save(cfg)
            services.append((service, sources, db))
            return service, sid

        mt = FakeRadio(0x10, nodes={0x11: {"user": {"longName": "Alice"}}})
        mc = FakeRadio(0x20, meshcore=True)
        a, mt_sid = analyzer("a", "gw-a", mt=mt)
        b, _ = analyzer("b", "gw-b", mc=mc)
        try:
            self.assertTrue(wait_for(lambda: a.link.connected and b.link.connected, 10))
            time.sleep(0.3)
            a.sources._on_packet(text_packet("bom dia", 0x11), interface=mt)
            self.assertTrue(wait_for(lambda: mc.sent, 5))
            self.assertEqual(mc.sent, [("[MT:Alice] bom dia", "^all", 0)])
            time.sleep(0.5)
            self.assertEqual(mt.sent, [], "a mensagem não pode voltar ao rádio de origem")
            self.assertEqual(a.link.ignored["echo"], 1)
            self.assertEqual(b.link.ignored["echo"], 0)
        finally:
            for service, sources, db in services:
                service.stop()
                sources._stop.set()
                db.close()


if __name__ == "__main__":
    unittest.main()

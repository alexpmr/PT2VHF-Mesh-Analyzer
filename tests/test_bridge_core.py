"""#220: núcleo da ponte Meshtastic ⇄ MeshCore (sem I/O).

Cobre o §8 da especificação: formato e corte em bytes, higienização do autor,
reconhecimento do prefixo, rotas, deduplicação, balde de fichas e payload MQTT.
"""
import json
import unittest

from mesh_analyzer import bridge
from mesh_analyzer.bridge import BridgeMessage, BridgeCore, Deduplicator, Outbox


class FakeClock:
    def __init__(self, t=1000.0):
        self.t = float(t)

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


class FormatTests(unittest.TestCase):
    def test_formato_basico(self):
        msg = BridgeMessage("MT", "Alice", "bom dia")
        self.assertEqual(bridge.format_text(msg, 200), "[MT:Alice] bom dia")

    def test_corte_em_bytes_termina_em_reticencias(self):
        msg = BridgeMessage("MC", "Bob", "x" * 300)
        out = bridge.format_text(msg, 130)
        self.assertEqual(len(out.encode("utf-8")), 130)
        self.assertTrue(out.endswith("…"))
        self.assertTrue(out.startswith("[MC:Bob] xxx"))

    def test_corte_nao_parte_caractere_multibyte(self):
        # "ç" tem 2 bytes, "🙂" tem 4: nenhum corte pode gerar UTF-8 inválido.
        for text in ("ç" * 200, "🙂" * 100, "aç🙂" * 60):
            for limit in range(16, 80):
                out = bridge.format_text(BridgeMessage("MT", "Zé", text), limit)
                raw = out.encode("utf-8")
                self.assertLessEqual(len(raw), limit, (text[:3], limit))
                self.assertTrue(out.endswith("…"))
                self.assertNotIn("�", out)

    def test_texto_que_cabe_nao_e_cortado(self):
        msg = BridgeMessage("MT", "A", "ç" * 5)
        self.assertEqual(bridge.format_text(msg, len("[MT:A] ".encode()) + 10), "[MT:A] ççççç")

    def test_max_bytes_minimo_16(self):
        with self.assertRaises(ValueError):
            bridge.format_text(BridgeMessage("MT", "A", "oi"), 15)

    def test_higieniza_autor(self):
        self.assertEqual(bridge.sanitize_author("Ana]x"), "Ana)x")
        self.assertEqual(bridge.sanitize_author("Ana\nSilva\r"), "AnaSilva")
        self.assertEqual(bridge.sanitize_author(""), "?")
        self.assertEqual(bridge.sanitize_author(None), "?")
        out = bridge.format_text(BridgeMessage("MT", "a]b\nc", "oi"), 200)
        self.assertEqual(out, "[MT:a)bc] oi")
        self.assertTrue(bridge.is_bridged(out), "o prefixo emitido precisa ser reconhecido (anti-loop)")


class PrefixTests(unittest.TestCase):
    def test_regex_igual_ao_mesh_gateway(self):
        self.assertEqual(bridge.BRIDGE_PREFIX.pattern, r"^\[[A-Z]{2,4}:[^\]]*\] ")

    def test_reconhece(self):
        for text in ("[MT:Alice] oi", "[MC:Bob] oi", "[MC:] x", "[ABCD:x y] z"):
            self.assertTrue(bridge.is_bridged(text), text)

    def test_nao_reconhece(self):
        for text in ("oi", "[mt:Alice] oi", "[M:Alice] oi", "[ABCDE:x] y", "[MT:Alice]oi",
                     " [MT:Alice] oi", "[MT:a]b] oi", ""):
            self.assertFalse(bridge.is_bridged(text), text)


class RouteTests(unittest.TestCase):
    def test_grupo_bidirecional(self):
        t = bridge.build_routes([["meshtastic:0", "meshcore:0", "mqtt:publico"]])
        self.assertEqual(t[("meshtastic", "0")], [("meshcore", "0"), ("mqtt", "publico")])
        self.assertEqual(t[("meshcore", "0")], [("meshtastic", "0"), ("mqtt", "publico")])
        self.assertEqual(t[("mqtt", "publico")], [("meshtastic", "0"), ("meshcore", "0")])

    def test_mao_unica(self):
        t = bridge.build_routes([{"from": "meshcore:1", "to": "meshtastic:1"}])
        self.assertEqual(t, {("meshcore", "1"): [("meshtastic", "1")]})
        self.assertNotIn(("meshtastic", "1"), t)

    def test_mao_unica_com_listas(self):
        t = bridge.build_routes([{"from": ["meshcore:1", "mqtt:x"], "to": ["meshtastic:1", "mqtt:y"]}])
        self.assertEqual(t[("meshcore", "1")], [("meshtastic", "1"), ("mqtt", "y")])
        self.assertEqual(t[("mqtt", "x")], [("meshtastic", "1"), ("mqtt", "y")])

    def test_sobrepostas_somam_sem_duplicar_nem_voltar(self):
        t = bridge.build_routes([
            ["meshtastic:0", "meshcore:0"],
            {"from": "meshtastic:0", "to": ["meshcore:0", "mqtt:publico", "meshtastic:0"]},
        ])
        self.assertEqual(t[("meshtastic", "0")], [("meshcore", "0"), ("mqtt", "publico")])

    def test_invalidas(self):
        bad = [
            [],
            "meshtastic:0",
            [["meshtastic:0"]],                  # grupo com um ponto só
            [["meshtastic", "meshcore:0"]],      # sem canal
            [["meshtastic:", "meshcore:0"]],
            [["radio:0", "meshcore:0"]],         # conexão desconhecida
            [["meshtastic:8", "meshcore:0"]],    # canal Meshtastic vai de 0 a 7
            [["meshtastic:a", "meshcore:0"]],
            [["meshcore:-1", "meshtastic:0"]],
            [["mqtt:a/b", "meshcore:0"]],        # canal MQTT não pode ter / # +
            [["mqtt:#", "meshcore:0"]],
            [{"from": "meshtastic:0"}],
            [{"from": "meshtastic:0", "to": "meshcore:0", "x": 1}],
            [{"from": [], "to": "meshcore:0"}],
            [42],
        ]
        for routes in bad:
            with self.assertRaises(ValueError, msg=repr(routes)):
                bridge.build_routes(routes)


class DedupTests(unittest.TestCase):
    def test_duplicada_e_expiracao(self):
        clock = FakeClock()
        d = Deduplicator(60, clock)
        key = ("MT", "Alice", "oi")
        self.assertFalse(d.seen(key))
        clock.advance(59)
        self.assertTrue(d.seen(key))
        clock.advance(61)  # 120 s depois da primeira vez: expirou
        self.assertFalse(d.seen(key))
        self.assertFalse(d.seen(("MT", "Alice", "outra")))

    def test_zero_desliga(self):
        d = Deduplicator(0, FakeClock())
        self.assertFalse(d.seen("a"))
        self.assertFalse(d.seen("a"))


class OutboxTests(unittest.TestCase):
    def test_rajada_depois_ritmo(self):
        clock = FakeClock()
        box = Outbox(max_per_minute=10, burst=3, queue_size=20, clock=clock)
        for i in range(5):
            self.assertTrue(box.offer(i))
        got = [box.take()[0] for _ in range(3)]
        self.assertEqual(got, [0, 1, 2])
        item, wait = box.take()
        self.assertIsNone(item)
        self.assertAlmostEqual(wait, 6.0, places=3)
        clock.advance(6)
        self.assertEqual(box.take()[0], 3)
        self.assertIsNone(box.take()[0])

    def test_fila_cheia_descarta_a_nova(self):
        box = Outbox(10, 3, 2, FakeClock())
        self.assertTrue(box.offer("a"))
        self.assertTrue(box.offer("b"))
        self.assertFalse(box.offer("c"))
        self.assertEqual(box.dropped, 1)
        self.assertEqual([box.take()[0], box.take()[0]], ["a", "b"])

    def test_sem_limite(self):
        box = Outbox(0, 0, 200, FakeClock())
        for i in range(50):
            box.offer(i)
        self.assertEqual([box.take()[0] for _ in range(50)], list(range(50)))

    def test_criterio_de_aceite_30_em_10_segundos(self):
        """10/min, rajada 3, fila 20: 30 mensagens em 10 s."""
        clock = FakeClock(0)
        box = Outbox(10, 3, 20, clock)
        sent = []
        for i in range(30):
            box.offer(i)
            while True:
                item, _ = box.take()
                if item is None:
                    break
                sent.append((clock(), item))
            clock.advance(10 / 30)
        immediate = [i for t, i in sent if t < 1]
        self.assertEqual(immediate, [0, 1, 2])
        accepted = 30 - box.dropped
        self.assertGreater(box.dropped, 0)
        self.assertEqual(len(box), accepted - len(sent))
        self.assertLessEqual(len(box), 20)
        # O restante sai no ritmo do limite: uma a cada 6 s.
        while len(box):
            item, wait = box.take()
            if item is None:
                clock.advance(wait)
                continue
            sent.append((clock(), item))
        times = [t for t, _ in sent[3:]]
        for a, b in zip(times, times[1:]):
            self.assertAlmostEqual(b - a, 6.0, places=3)
        self.assertEqual(len(sent), accepted)


class MqttPayloadTests(unittest.TestCase):
    def test_valido(self):
        raw = json.dumps({"gw": "gw-casa", "origin": "MT", "sender": "Alice", "text": "bom dia"}).encode()
        msg, reason = bridge.parse_mqtt_payload(raw, "pc-analyzer")
        self.assertEqual(reason, "ok")
        self.assertEqual(msg, BridgeMessage("MT", "Alice", "bom dia"))

    def test_origin_minuscula_normalizada(self):
        raw = json.dumps({"gw": "g", "origin": "mc", "sender": "B", "text": "t"})
        self.assertEqual(bridge.parse_mqtt_payload(raw, "x")[0].origin, "MC")

    def test_eco(self):
        raw = json.dumps({"gw": "pc-analyzer", "origin": "MT", "sender": "A", "text": "t"})
        self.assertEqual(bridge.parse_mqtt_payload(raw, "pc-analyzer"), (None, "echo"))

    def test_malformado(self):
        for raw in (b"\xff\xfe", b"nao json", b"[]", b"1", json.dumps({"gw": "g", "origin": "MT", "sender": "A"}),
                    json.dumps({"gw": "g", "origin": "MT", "sender": 3, "text": "t"}),
                    json.dumps({"gw": None, "origin": "MT", "sender": "A", "text": "t"}),
                    json.dumps({"gw": "g", "origin": "MT", "sender": "A", "text": ""})):
            self.assertEqual(bridge.parse_mqtt_payload(raw, "x"), (None, "malformed"), raw)

    def test_origin_invalida(self):
        for origin in ("XX", "", "MTX", "M"):
            raw = json.dumps({"gw": "g", "origin": origin, "sender": "A", "text": "t"})
            self.assertEqual(bridge.parse_mqtt_payload(raw, "x"), (None, "origin"), origin)

    def test_texto_com_prefixo_vindo_do_mqtt_e_ignorado(self):
        raw = json.dumps({"gw": "g", "origin": "MT", "sender": "A", "text": "[MC:B] oi"})
        self.assertEqual(bridge.parse_mqtt_payload(raw, "x"), (None, "bridged"))

    def test_codifica_sem_prefixo_e_utf8(self):
        out = bridge.encode_mqtt_payload("pc-analyzer", BridgeMessage("MC", "Zé", "olá"))
        self.assertEqual(json.loads(out), {"gw": "pc-analyzer", "origin": "MC", "sender": "Zé", "text": "olá"})
        self.assertIn("olá", out)  # ensure_ascii=False, como o Mesh Gateway

    def test_topicos(self):
        self.assertEqual(bridge.mqtt_topic("meshgateway", "publico"), "meshgateway/publico")
        self.assertEqual(bridge.channel_from_topic("meshgateway", "meshgateway/publico"), "publico")
        self.assertIsNone(bridge.channel_from_topic("meshgateway", "outro/publico"))
        self.assertIsNone(bridge.channel_from_topic("meshgateway", "meshgateway/"))


class RadioParseTests(unittest.TestCase):
    NODES = {0x11: {"user": {"longName": "Alice", "shortName": "ALI"}},
             0x12: {"user": {"shortName": "BOB"}}, 0x13: {"user": {}}}

    def pkt(self, text, frm=0x11, to=0xFFFFFFFF, channel=0):
        return {"from": frm, "to": to, "channel": channel, "decoded": {"portnum": "TEXT_MESSAGE_APP", "text": text}}

    def test_meshtastic_autor(self):
        self.assertEqual(bridge.from_meshtastic(self.pkt("oi"), 0x99, self.NODES), (0, BridgeMessage("MT", "Alice", "oi")))
        self.assertEqual(bridge.from_meshtastic(self.pkt("oi", 0x12), 0x99, self.NODES)[1].sender, "BOB")
        self.assertEqual(bridge.from_meshtastic(self.pkt("oi", 0x13, channel=2), 0x99, self.NODES),
                         (2, BridgeMessage("MT", "!00000013", "oi")))

    def test_meshtastic_ignora(self):
        self.assertIsNone(bridge.from_meshtastic(self.pkt("oi", to=0x99), 0x99, self.NODES))     # DM
        self.assertIsNone(bridge.from_meshtastic(self.pkt("oi", frm=0x99), 0x99, self.NODES))    # próprio nó
        self.assertIsNone(bridge.from_meshtastic(self.pkt(""), 0x99, self.NODES))                # vazia
        self.assertIsNone(bridge.from_meshtastic(self.pkt("[MC:Bob] oi"), 0x99, self.NODES))     # já repassada
        other = self.pkt("oi");other["decoded"]["portnum"] = "POSITION_APP"
        self.assertIsNone(bridge.from_meshtastic(other, 0x99, self.NODES))
        self.assertIsNone(bridge.from_meshtastic({"from": 1, "to": 0xFFFFFFFF}, 0x99, self.NODES))

    def test_meshtastic_aceita_toId_all(self):
        p = self.pkt("oi");p.pop("to");p["toId"] = "^all"
        self.assertIsNotNone(bridge.from_meshtastic(p, 0x99, self.NODES))

    def test_meshcore_usa_nome_do_driver(self):
        p = self.pkt("oi: tudo bem", frm=0x55, channel=1);p["meshcore_sender"] = "Bob"
        self.assertEqual(bridge.from_meshcore(p, 0x99), (1, BridgeMessage("MC", "Bob", "oi: tudo bem")))

    def test_meshcore_sem_nome(self):
        p = self.pkt("sem autor", frm=None);p["meshcore_sender"] = ""
        self.assertEqual(bridge.from_meshcore(p, 0x99)[1], BridgeMessage("MC", "?", "sem autor"))

    def test_meshcore_ignora(self):
        p = self.pkt("[MT:Alice] oi", frm=0x55);p["meshcore_sender"] = "Gw"
        self.assertIsNone(bridge.from_meshcore(p, 0x99))
        p = self.pkt("oi", frm=0x55, to=0x99);p["meshcore_sender"] = "Bob"
        self.assertIsNone(bridge.from_meshcore(p, 0x99))
        p = self.pkt("oi", frm=0x99);p["meshcore_sender"] = "Eu"
        self.assertIsNone(bridge.from_meshcore(p, 0x99))


class ConfigTests(unittest.TestCase):
    def test_padrao_desligada(self):
        cfg = bridge.normalize_config({})
        self.assertFalse(cfg["enabled"])
        self.assertEqual(cfg["dedup_seconds"], 60)
        self.assertEqual(cfg["limits"]["meshtastic"], {"max_per_minute": 10, "burst": 3, "queue_size": 20, "max_bytes": 200})
        self.assertEqual(cfg["limits"]["meshcore"]["max_bytes"], 130)
        self.assertEqual(cfg["mqtt_topic"], "meshgateway")
        self.assertFalse(cfg["mqtt_to_same_network"])

    def test_ligada_exige_rotas_e_conexoes(self):
        with self.assertRaises(ValueError):
            bridge.normalize_config({"enabled": True, "gateway_id": "x", "routes": []})
        with self.assertRaises(ValueError):  # rota usa MeshCore, mas nenhum rádio MeshCore escolhido
            bridge.normalize_config({"enabled": True, "gateway_id": "x", "meshtastic_source": 1,
                                     "routes": [["meshtastic:0", "meshcore:0"]]})
        with self.assertRaises(ValueError):  # MQTT sem gateway_id
            bridge.normalize_config({"enabled": True, "gateway_id": "", "meshtastic_source": 1, "mqtt_source": 3,
                                     "routes": [["meshtastic:0", "mqtt:publico"]]})
        cfg = bridge.normalize_config({"enabled": True, "gateway_id": "pc-analyzer", "meshtastic_source": 1,
                                       "meshcore_source": 2, "routes": [["meshtastic:0", "meshcore:0"]]})
        self.assertTrue(cfg["enabled"])

    def test_limites_validos(self):
        for bad in ({"meshcore": {"max_bytes": 15}}, {"meshtastic": {"burst": 0}},
                    {"meshtastic": {"max_per_minute": -1}}, {"meshtastic": {"queue_size": 0}},
                    {"meshtastic": {"max_bytes": 300}}):
            with self.assertRaises(ValueError, msg=bad):
                bridge.normalize_config({"limits": bad})

    def test_topico_sem_barra_final_e_sem_curinga(self):
        self.assertEqual(bridge.normalize_config({"mqtt_topic": "meshgateway/"})["mqtt_topic"], "meshgateway")
        for bad in ("", "a/#", "a/+/b"):
            with self.assertRaises(ValueError):
                bridge.normalize_config({"mqtt_topic": bad})

    def test_mesmo_radio_nas_duas_redes(self):
        with self.assertRaises(ValueError):
            bridge.normalize_config({"meshtastic_source": 1, "meshcore_source": 1})


class CoreTests(unittest.TestCase):
    def core(self, routes, **extra):
        cfg = {"enabled": True, "gateway_id": "pc-analyzer", "meshtastic_source": 1, "meshcore_source": 2,
               "mqtt_source": 3, "routes": routes, **extra}
        self.clock = FakeClock()
        return BridgeCore(bridge.normalize_config(cfg), self.clock)

    def test_grupo_repassa(self):
        c = self.core([["meshtastic:0", "meshcore:0"]])
        self.assertEqual(c.route("meshtastic", 0, BridgeMessage("MT", "Alice", "bom dia")), [("meshcore", "0")])

    def test_mao_unica_nao_volta(self):
        c = self.core([{"from": "meshcore:1", "to": "meshtastic:1"}])
        self.assertEqual(c.route("meshtastic", 1, BridgeMessage("MT", "Alice", "x")), [])
        self.assertEqual(c.counters["duplicates"], 0)

    def test_dedup_so_depois_da_rota(self):
        c = self.core([["meshtastic:0", "meshcore:0"]])
        msg = BridgeMessage("MT", "Alice", "oi")
        self.assertEqual(c.route("meshtastic", 5, msg), [])  # sem rota: não marca como vista
        self.assertEqual(c.route("meshtastic", 0, msg), [("meshcore", "0")])
        self.assertEqual(c.route("meshtastic", 0, msg), [])
        self.assertEqual(c.counters["duplicates"], 1)
        self.clock.advance(61)
        self.assertEqual(c.route("meshtastic", 0, msg), [("meshcore", "0")])

    def test_mqtt_nao_volta_para_a_mesma_rede_por_padrao(self):
        c = self.core([["meshtastic:0", "meshcore:0", "mqtt:publico"]])
        self.assertEqual(c.route("mqtt", "publico", BridgeMessage("MC", "Bob", "oi")), [("meshtastic", "0")])
        c2 = self.core([["meshtastic:0", "meshcore:0", "mqtt:publico"]], mqtt_to_same_network=True)
        self.assertEqual(c2.route("mqtt", "publico", BridgeMessage("MC", "Bob", "oi")),
                         [("meshtastic", "0"), ("meshcore", "0")])

    def test_destino_fora_do_ar_pausa_rota(self):
        c = self.core([["meshtastic:0", "meshcore:0", "mqtt:publico"]])
        out = c.route("meshtastic", 0, BridgeMessage("MT", "A", "x"), available=lambda ep: ep != "meshcore")
        self.assertEqual(out, [("mqtt", "publico")])
        self.assertEqual(c.counters["paused"], 1)

    def test_desligada_nao_repassa(self):
        cfg = bridge.normalize_config({"enabled": False, "routes": [["meshtastic:0", "meshcore:0"]]})
        c = BridgeCore(cfg, FakeClock())
        self.assertEqual(c.route("meshtastic", 0, BridgeMessage("MT", "A", "x")), [])

    def test_linha_de_registro(self):
        line = bridge.log_line("meshtastic", "0", [("meshcore", "0"), ("mqtt", "publico")],
                               BridgeMessage("MT", "Alice", "bom dia"))
        self.assertEqual(line, "meshtastic:0 -> meshcore:0, mqtt:publico | Alice: bom dia")


if __name__ == "__main__":
    unittest.main()

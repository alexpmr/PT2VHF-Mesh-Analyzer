"""#3 Acesso web pela rede: senha, sessões e o que cada visitante pode ver.

Nenhum teste abre porta de rede: o Handler real recebe requisições prontas por um socket falso.
A derivação da senha roda com poucas iterações só aqui, para os testes serem rápidos.
"""
import io
import json
import tempfile
import types
import unittest
from pathlib import Path

from mesh_analyzer import webaccess
from mesh_analyzer.database import Database
from mesh_analyzer.webaccess import AuthError, WebAccess

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "radio-na-serra-2026"
BROADCAST = 0xFFFFFFFF


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Database(Path(self.tmp.name) / "x.sqlite3")
        self.addCleanup(self.db.close)
        self.clock = Clock()
        self.web = WebAccess(self.db, clock=self.clock, iterations=1000, local_port=8789)

    def enable(self, **sections):
        self.web.set_password(PASSWORD)
        return self.web.save({"enabled": True, "sections": sections} if sections else {"enabled": True})


class Configuration(Base):
    def test_disabled_by_default_and_nothing_public(self):
        config = self.web.config()
        self.assertFalse(config["enabled"])
        self.assertFalse(config["password_set"])
        self.assertFalse(self.web.active())
        self.assertEqual(config["port"], 8790)
        self.assertEqual(config["sections"], {"map": "auth", "traffic": "auth", "stats": "auth",
                                              "channel_messages": "off", "private_messages": "off", "send": "off"})
        self.assertNotIn("public", config["sections"].values())

    def test_cannot_enable_without_a_password(self):
        with self.assertRaisesRegex(ValueError, "senha"):
            self.web.save({"enabled": True})
        self.assertFalse(self.web.active())
        self.enable()
        self.assertTrue(self.web.active())

    def test_password_policy(self):
        for weak in ("", "curta", "123456789", "aaaaaaaaaaaa", "a" * 129, None, 12345678901):
            with self.assertRaises(ValueError, msg=repr(weak)):
                self.web.set_password(weak)
        self.assertFalse(self.web.config()["password_set"])

    def test_password_is_stored_only_as_a_salted_hash(self):
        self.web.set_password(PASSWORD)
        stored = json.dumps(self.db._setting("web_access"))
        self.assertNotIn(PASSWORD, stored)
        record = self.db._setting("web_access")["password"]
        self.assertEqual(record["algorithm"], "pbkdf2_sha256")
        self.assertEqual(len(bytes.fromhex(record["salt"])), 16)
        self.assertEqual(len(bytes.fromhex(record["hash"])), 32)
        other = WebAccess(self.db, clock=self.clock, iterations=1000, local_port=8789)
        other.set_password(PASSWORD)
        self.assertNotEqual(self.db._setting("web_access")["password"]["salt"], record["salt"])
        self.assertNotIn("hash", json.dumps(self.web.config()))
        self.assertNotIn("salt", json.dumps(self.web.config()))
        self.assertGreaterEqual(webaccess.PBKDF2_ITERATIONS, 600_000)

    def test_sensitive_sections_can_never_be_public(self):
        self.web.set_password(PASSWORD)
        for section in ("private_messages", "send"):
            with self.assertRaisesRegex(ValueError, "senha"):
                self.web.save({"sections": {section: "public"}})
        self.web.save({"sections": {"map": "public", "private_messages": "auth", "send": "auth"}})
        self.assertEqual(self.web.config()["sections"]["map"], "public")

    def test_rejects_unknown_options(self):
        self.web.set_password(PASSWORD)
        for bad in ({"sections": {"admin": "auth"}}, {"sections": {"map": "todos"}}, {"sections": []},
                    {"port": 80}, {"port": 70000}, {"port": "8790"}, {"port": True}, {"port": 8789},
                    {"enabled": "sim"}, {"password": PASSWORD}, {}, None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                self.web.save(bad)

    def test_settings_survive_restart(self):
        self.enable(map="public")
        self.web.save({"port": 9001})
        again = WebAccess(self.db, clock=self.clock, iterations=1000, local_port=8789)
        self.assertTrue(again.active())
        self.assertEqual(again.config()["port"], 9001)
        self.assertEqual(again.config()["sections"]["map"], "public")
        self.assertTrue(again.login("192.168.0.20", PASSWORD))

    def test_corrupted_storage_fails_closed(self):
        self.db._set_setting("web_access", {"enabled": True, "sections": {"send": "public"}, "password": "x"})
        again = WebAccess(self.db, clock=self.clock, iterations=1000, local_port=8789)
        self.assertFalse(again.active())
        self.assertEqual(again.config()["sections"]["send"], "off")


class Sessions(Base):
    def test_login_logout_and_expiry(self):
        self.enable()
        with self.assertRaises(AuthError):
            self.web.login("192.168.0.20", "senha-errada-123")
        token, csrf = self.web.login("192.168.0.20", PASSWORD)
        self.assertGreaterEqual(len(token), 40)
        self.assertNotEqual(token, csrf)
        self.assertEqual(self.web.session(token)["csrf"], csrf)
        self.assertIsNone(self.web.session("x" * len(token)))
        self.assertIsNone(self.web.session(""))
        self.assertIsNone(self.web.session(None))
        self.clock.now += webaccess.SESSION_SECONDS + 1
        self.assertIsNone(self.web.session(token))
        token, _ = self.web.login("192.168.0.20", PASSWORD)
        self.web.logout(token)
        self.assertIsNone(self.web.session(token))

    def test_tokens_are_not_kept_in_clear(self):
        self.enable()
        token, _ = self.web.login("192.168.0.20", PASSWORD)
        self.assertNotIn(token, repr(self.web._sessions))

    def test_password_change_and_disabling_end_every_session(self):
        self.enable()
        token, _ = self.web.login("192.168.0.20", PASSWORD)
        self.web.set_password(PASSWORD + "-nova")
        self.assertIsNone(self.web.session(token))
        token, _ = self.web.login("192.168.0.20", PASSWORD + "-nova")
        self.web.save({"enabled": False})
        self.assertIsNone(self.web.session(token))
        with self.assertRaises(AuthError):
            self.web.login("192.168.0.20", PASSWORD + "-nova")

    def test_repeated_failures_block_the_client_for_a_while(self):
        self.enable()
        for _ in range(webaccess.MAX_FAILURES):
            with self.assertRaises(AuthError):
                self.web.login("192.168.0.66", "senha-errada-123")
        with self.assertRaises(AuthError) as blocked:
            self.web.login("192.168.0.66", PASSWORD)             # nem a senha certa passa durante o bloqueio
        self.assertGreater(blocked.exception.retry_after, 0)
        self.assertTrue(self.web.login("192.168.0.20", PASSWORD))  # outro computador não é afetado
        self.clock.now += blocked.exception.retry_after + 1
        self.assertTrue(self.web.login("192.168.0.66", PASSWORD))

    def test_block_grows_and_success_resets_it(self):
        self.enable()

        def lock():
            for _ in range(webaccess.MAX_FAILURES):
                with self.assertRaises(AuthError):
                    self.web.login("192.168.0.66", "senha-errada-123")
            with self.assertRaises(AuthError) as blocked:
                self.web.login("192.168.0.66", PASSWORD)
            self.clock.now += blocked.exception.retry_after + 1
            return blocked.exception.retry_after
        first = lock()
        second = lock()
        self.assertGreater(second, first)
        self.assertLessEqual(second, webaccess.MAX_BLOCK_SECONDS)
        self.web.login("192.168.0.66", PASSWORD)
        self.assertEqual(lock(), first)

    def test_attempt_is_counted_before_the_password_is_checked(self):
        # Pedidos simultâneos não podem render mais tentativas do que o limite: cada um já entra
        # na conta (e no bloqueio) antes da verificação lenta da senha.
        self.enable()
        client, seen, real = "192.168.0.30", [], self.web._verify

        def verify(password):
            entry = self.web._failures.get(client) or {}
            seen.append((entry.get("count"), entry.get("until", 0) > self.clock.now))
            return real(password)
        self.web._verify = verify
        for _ in range(webaccess.MAX_FAILURES):
            with self.assertRaises(AuthError):
                self.web.login(client, "senha-errada-123")
        self.assertEqual(seen[0], (1, False))
        self.assertEqual(seen[-1], (0, True))            # na última tentativa o bloqueio já vale para as outras
        self.assertEqual(len(seen), webaccess.MAX_FAILURES)
        with self.assertRaises(AuthError):
            self.web.login(client, PASSWORD)
        self.assertEqual(len(seen), webaccess.MAX_FAILURES)   # bloqueado: nem chega a verificar

    def test_right_password_on_the_last_allowed_attempt_still_enters(self):
        self.enable()
        for _ in range(webaccess.MAX_FAILURES - 1):
            with self.assertRaises(AuthError):
                self.web.login("192.168.0.31", "senha-errada-123")
        token, _ = self.web.login("192.168.0.31", PASSWORD)
        self.assertIsNotNone(self.web.session(token))
        self.assertNotIn("192.168.0.31", self.web._failures)

    def test_many_clients_cannot_exhaust_memory(self):
        self.enable()
        for index in range(webaccess.MAX_TRACKED_CLIENTS + 50):
            with self.assertRaises(AuthError):
                self.web.login("10.0.%d.%d" % (index // 250, index % 250), "senha-errada-123")
        self.assertLessEqual(len(self.web._failures), webaccess.MAX_TRACKED_CLIENTS)


class Policy(Base):
    def decide(self, method, path, session=None):
        return self.web.decide(method, path, session)[0]

    def test_nothing_is_served_while_disabled(self):
        self.web.set_password(PASSWORD)
        for path in ("/", "/mapa", "/api/state", "/api/nodes", "/api/remote/session"):
            self.assertEqual(self.decide("GET", path), "deny", path)

    def test_public_auth_and_off(self):
        self.enable(map="public", traffic="auth", stats="off")
        session = {"csrf": "c"}
        self.assertEqual(self.decide("GET", "/api/nodes"), "allow")
        self.assertEqual(self.decide("GET", "/api/packets"), "login")
        self.assertEqual(self.decide("GET", "/api/packets", session), "allow")
        self.assertEqual(self.decide("GET", "/api/stats"), "deny")
        self.assertEqual(self.decide("GET", "/api/stats", session), "deny")
        self.assertEqual(self.decide("GET", "/api/insights/hourly", session), "deny")

    def test_everything_else_is_local_only_even_after_login(self):
        self.enable(map="public", traffic="public", stats="public", channel_messages="public",
                    private_messages="auth", send="auth")
        session = {"csrf": "c"}
        local_only = [("GET", p) for p in (
            "/health", "/api/system/settings", "/api/backup/download", "/api/backup/status", "/api/diagnostics/download",
            "/api/firmware/status", "/api/firmware/backups/download", "/api/device/config", "/api/nodes/pki",
            "/api/web-access", "/api/update/latest", "/api/bridge", "/api/ports", "/api/automation", "/api/alerts",
            "/api/msgauto", "/api/meshcore", "/api/discovery", "/api/retention", "/api/rota-que-nao-existe")]
        local_only += [("POST", p) for p in (
            "/api/system/settings", "/api/web-access/save", "/api/web-access/password", "/api/backup/restore",
            "/api/backup/export", "/api/firmware/start", "/api/update/install", "/api/sources/save",
            "/api/sources/delete", "/api/nodes/delete", "/api/retention/purge", "/api/device/apply",
            "/api/device/lora", "/api/bridge/config", "/api/channels/save", "/api/automation/run",
            "/api/meshcore/action", "/api/db/backup", "/api/nodes/favorite", "/api/report/pdf")]
        for method, path in local_only:
            self.assertEqual(self.decide(method, path, session), "deny", method + " " + path)
        for method in ("PUT", "DELETE", "PATCH", "OPTIONS"):
            self.assertEqual(self.decide(method, "/api/nodes", session), "deny", method)

    def test_page_and_session_routes_are_reachable_to_log_in(self):
        self.enable()
        for path in ("/", "/mapa", "/nos", "/trafego", "/mensagens", "/estatisticas", "/entrar"):
            self.assertEqual(self.decide("GET", path), "allow", path)
        for path in ("/configuracoes", "/configuracoes/sistema", "/ferramentas/firmware", "/automacoes"):
            self.assertEqual(self.decide("GET", path), "deny", path)
        self.assertEqual(self.decide("GET", "/api/remote/session"), "allow")
        self.assertEqual(self.decide("POST", "/api/remote/login"), "allow")
        self.assertEqual(self.decide("POST", "/api/remote/logout"), "allow")

    def test_sending_always_needs_a_session(self):
        self.enable(send="auth")
        for path in ("/api/messages/send", "/api/queries/send"):
            self.assertEqual(self.decide("POST", path), "login", path)
            self.assertEqual(self.decide("POST", path, {"csrf": "c"}), "allow", path)
        self.web.save({"sections": {"send": "off"}})
        self.assertEqual(self.decide("POST", "/api/messages/send", {"csrf": "c"}), "deny")

    def test_state_needs_something_visible(self):
        self.enable(map="off", traffic="off", stats="off")
        self.assertEqual(self.decide("GET", "/api/state"), "deny")
        self.web.save({"sections": {"stats": "auth"}})
        self.assertEqual(self.decide("GET", "/api/state"), "login")
        self.assertEqual(self.decide("GET", "/api/state", {"csrf": "c"}), "allow")
        self.web.save({"sections": {"map": "public"}})
        self.assertEqual(self.decide("GET", "/api/state"), "allow")

    def test_messages_route_follows_either_message_section(self):
        self.enable(channel_messages="public", private_messages="auth")
        self.assertEqual(self.decide("GET", "/api/messages"), "allow")
        self.web.save({"sections": {"channel_messages": "off"}})
        self.assertEqual(self.decide("GET", "/api/messages"), "login")
        self.web.save({"sections": {"private_messages": "off"}})
        self.assertEqual(self.decide("GET", "/api/messages", {"csrf": "c"}), "deny")

    def test_visitor_summary(self):
        self.enable(map="public", traffic="auth", send="auth")
        anonymous = self.web.visitor(None)
        self.assertEqual({name: anonymous[name] for name in ("authenticated", "login", "sections")}, {
            "authenticated": False, "login": True,
            "sections": {"map": True, "traffic": False, "stats": False, "channel_messages": False,
                         "private_messages": False, "send": False}})
        self.assertEqual(self.web.visitor({"csrf": "c"})["sections"],
                         {"map": True, "traffic": True, "stats": True, "channel_messages": False,
                          "private_messages": False, "send": True})

    def test_visitor_summary_lists_exactly_the_routes_it_may_call(self):
        # A interface usa esta lista para nem pedir o que não está publicado; a decisão é do servidor.
        self.enable(map="public", traffic="auth", stats="auth", send="off")
        anonymous = self.web.visitor(None)
        self.assertIn("GET /api/nodes", anonymous["routes"])
        self.assertIn("GET /api/state", anonymous["routes"])
        self.assertNotIn("GET /api/packets", anonymous["routes"])
        self.assertEqual(anonymous["prefixes"], [])
        token, _ = self.web.login("192.168.0.20", PASSWORD)
        member = self.web.visitor(self.web.session(token))
        self.assertIn("GET /api/packets", member["routes"])
        self.assertEqual(member["prefixes"], ["GET /api/insights/"])
        self.assertNotIn("POST /api/messages/send", member["routes"])
        for visitor in (anonymous, member):
            for route in visitor["routes"]:
                method, path = route.split(" ")
                self.assertEqual(self.web.decide(method, path, self.web.session(token) if visitor is member else None)[0],
                                 "allow", route)
            self.assertFalse([r for r in visitor["routes"] if "system" in r or "web-access" in r or "backup" in r])

    def test_host_header(self):
        self.enable()
        for good in ("192.168.0.10:8790", "192.168.0.10", "10.1.2.3:8790", "[fe80::1]:8790", "localhost:8790",
                     webaccess.machine_names()[0] + ":8790", webaccess.machine_names()[0].upper()):
            self.assertTrue(self.web.host_allowed(good), good)
        for bad in ("", None, "evil.example", "evil.example:8790", "192.168.0.10.evil.example",
                    "192.168.0.10@evil.example", "a b", "999.1.1.1"):
            self.assertFalse(self.web.host_allowed(bad), repr(bad))


class Filters(Base):
    ROWS = [{"id": 1, "to_node": BROADCAST, "channel": 0, "text": "cq geral"},
            {"id": 2, "to_node": None, "channel": 1, "text": "canal secundario"},
            {"id": 3, "to_node": 0x1234, "channel": 0, "text": "particular"},
            {"id": 4, "to_node": 0, "channel": 0, "text": "destino estranho"}]

    def test_messages_by_section(self):
        self.enable(channel_messages="public", private_messages="auth")
        self.assertEqual([m["id"] for m in self.web.messages(self.ROWS, None)], [1, 2])
        self.assertEqual([m["id"] for m in self.web.messages(self.ROWS, {"csrf": "c"})], [1, 2, 3, 4])
        self.web.save({"sections": {"channel_messages": "off"}})
        self.assertEqual([m["id"] for m in self.web.messages(self.ROWS, {"csrf": "c"})], [3, 4])
        self.web.save({"sections": {"private_messages": "off"}})
        self.assertEqual(self.web.messages(self.ROWS, {"csrf": "c"}), [])

    def test_traffic_never_leaks_message_text_that_is_not_published(self):
        self.enable(traffic="public", channel_messages="public")
        packets = [{"id": 1, "port": "TEXT_MESSAGE_APP", "to_node": BROADCAST, "text_preview": "cq", "summary": "cq"},
                   {"id": 2, "port": "TEXT_MESSAGE_APP", "to_node": 0x1234, "text_preview": "segredo", "summary": "segredo"},
                   {"id": 3, "port": "POSITION_APP", "to_node": BROADCAST, "text_preview": "", "summary": "posição"},
                   {"id": 4, "port": "TEXT_MESSAGE_COMPRESSED_APP", "to_node": 0x1234, "text_preview": "segredo", "summary": "segredo"},
                   {"id": 5, "port": "PRIVATE_APP", "to_node": 0x1234, "text_preview": "segredo", "summary": "segredo"}]
        seen = self.web.packets([dict(p) for p in packets], None)
        self.assertEqual(seen[0]["summary"], "cq")
        self.assertEqual(seen[2]["summary"], "posição")
        for index in (1, 3, 4):
            self.assertEqual((seen[index]["text_preview"], seen[index]["summary"]), ("", ""), index)
        self.assertNotIn("segredo", json.dumps(seen))
        self.assertTrue(self.web.packet_visible(packets[0], None))
        self.assertFalse(self.web.packet_visible(packets[1], None))
        self.assertTrue(self.web.packet_visible(packets[2], None))
        self.web.save({"sections": {"private_messages": "auth"}})
        self.assertIn("segredo", json.dumps(self.web.packets([dict(p) for p in packets], {"csrf": "c"})))

    def test_packet_detail_only_for_known_harmless_kinds(self):
        # O detalhe traz o pacote inteiro. Respostas de administração podem conter chaves e senhas
        # do rádio, então pela rede só sai o detalhe dos tipos conhecidos.
        self.enable(traffic="public", channel_messages="public")
        allowed = lambda port, to=BROADCAST, text="": self.web.packet_detail_allowed(
            {"port": port, "to_node": to, "text_preview": text}, None)
        for port in ("TELEMETRY_APP", "POSITION_APP", "NODEINFO_APP", "TRACEROUTE_APP", "ROUTING_APP", "NEIGHBORINFO_APP"):
            self.assertTrue(allowed(port), port)
        self.assertTrue(allowed("TEXT_MESSAGE_APP", text="cq"))
        self.assertFalse(allowed("TEXT_MESSAGE_APP", to=0x1234, text="particular"))
        for port in ("ADMIN_APP", "PRIVATE_APP", "REMOTE_HARDWARE_APP", "ATAK_PLUGIN", "", None, "67"):
            self.assertFalse(allowed(port), repr(port))

    def test_state_is_reduced_for_visitors(self):
        self.enable(map="public")
        state = {"success": True, "version": "9.9.9",
                 "sources": [{"id": 1, "name": "Base", "kind": "tcp", "enabled": True,
                              "config": {"host": "192.168.0.9", "pin": "123456"}, "address": "192.168.0.9"}],
                 "connections": {"1": {"status": "connected", "tx_capable": True, "local_node_num": 7,
                                       "address": "192.168.0.9", "error": "COM9 em C:\\Users\\alex"}},
                 "counts": {"nodes": 3}, "retention": {"days": 30},
                 "system": {"theme": "light", "language": "en", "auto_update": True, "open_browser_on_start": True},
                 "bridge": {"mqtt": {"password": "x"}}}
        seen = self.web.state(state, None)
        text = json.dumps(seen)
        for secret in ("192.168.0.9", "123456", "COM9", "password", "auto_update"):
            self.assertNotIn(secret, text)
        self.assertEqual(seen["sources"], [{"id": 1, "name": "Base", "kind": "tcp", "enabled": True}])
        self.assertEqual(seen["connections"], {"1": {"status": "connected", "tx_capable": True, "local_node_num": 7}})
        self.assertEqual(seen["system"], {"theme": "light", "language": "en"})
        self.assertIsNone(seen["bridge"])
        self.assertEqual(seen["remote"], self.web.visitor(None))
        self.assertEqual(seen["version"], "9.9.9")


class FakeSocket:
    def __init__(self, request: bytes):
        self._request, self.response = io.BytesIO(request), io.BytesIO()

    def makefile(self, mode, *_args, **_kwargs):
        return self._request

    def sendall(self, data):
        self.response.write(data)

    def settimeout(self, _value):
        pass

    def setsockopt(self, *_args):
        pass


class Http(Base):
    """O Handler real do app em dois modos: janela local e escuta da rede."""
    LOCAL_CSRF = "token-local-do-processo"
    MESSAGES = [{"id": 1, "to_node": BROADCAST, "channel": 0, "text": "cq geral"},
                {"id": 3, "to_node": 0x1234, "channel": 0, "text": "particular"}]

    def setUp(self):
        super().setUp()
        from mesh_analyzer.app import build_handler
        self.sent = []
        sources = types.SimpleNamespace(
            snapshot=lambda: {"1": {"status": "connected", "tx_capable": True, "address": "192.168.0.9"}},
            message_receipts=types.SimpleNamespace(expire=lambda: None),
            send_text=lambda *args, **kwargs: self.sent.append((args, kwargs)) or {"success": True})
        self.db.message_rows = lambda **_kwargs: [dict(m) for m in self.MESSAGES]
        self.handler = build_handler(
            self.db, sources, self.LOCAL_CSRF,
            '<html><head><meta name="pt2vhf-csrf" content="__CSRF_TOKEN__"></head></html>', web=self.web)

    def request(self, method, path, body=None, remote=True, host=None, cookie=None, csrf=None, origin=None,
                client="192.168.0.20"):
        host = host or ("192.168.0.10:8790" if remote else "127.0.0.1:8789")
        raw = json.dumps(body).encode() if body is not None else b""
        lines = ["%s %s HTTP/1.1" % (method, path), "Host: " + host]
        if body is not None:
            lines += ["Content-Type: application/json", "Content-Length: %d" % len(raw)]
        if cookie:
            lines.append("Cookie: " + cookie)
        if csrf:
            lines.append("X-PT2VHF-CSRF: " + csrf)
        if origin:
            lines.append("Origin: " + origin)
        sock = FakeSocket(("\r\n".join(lines) + "\r\n\r\n").encode() + raw)
        self.handler(sock, (client, 50000), types.SimpleNamespace(remote=remote))
        head, _, payload = sock.response.getvalue().partition(b"\r\n\r\n")
        text = head.decode("latin-1")
        headers = {}
        for line in text.split("\r\n")[1:]:
            name, _, value = line.partition(": ")
            headers.setdefault(name.lower(), []).append(value)
        return int(text.split()[1]), headers, payload

    def login(self, password=PASSWORD, **kwargs):
        status, headers, payload = self.request("POST", "/api/remote/login", {"password": password},
                                                origin="http://192.168.0.10:8790", **kwargs)
        cookie = (headers.get("set-cookie") or [""])[0]
        return status, cookie, json.loads(payload or b"{}"), headers

    def session(self):
        status, cookie, body, _ = self.login()
        self.assertEqual(status, 200)
        return cookie.split(";")[0], body["csrf"]

    def test_request_that_is_not_http_gets_400_and_does_not_break_the_handler(self):
        # #247: navegador tentando HTTPS nesta porta manda um ClientHello TLS, não uma linha HTTP.
        samples = (b"\x16\x03\x01\x02\x00\x01\x00\x01\xfc\x03\x03\r\n\r\n",   # uma parte só
                   b"\x16\x03\x01 \x02\x00 \x01\xfc\r\n\r\n",                   # três partes, versão inválida
                   b"um dois tres quatro\r\n\r\n",                               # partes demais
                   b"GET / " + b"x" * 5000 + b"\r\n\r\n")                        # versão inválida e longa
        for remote in (True, False):
            for raw in samples:
                sock = FakeSocket(raw)
                with self.assertLogs("pt2vhf.mesh", level="INFO") as logs:
                    self.handler(sock, ("192.168.0.20", 50000), types.SimpleNamespace(remote=remote))
                self.assertIn(b" 400 ", sock.response.getvalue().split(b"\r\n")[0], (remote, raw[:20]))
                # O conteúdo do pedido vem de quem está na rede: a linha do registro tem tamanho limitado.
                self.assertLessEqual(max(len(record.getMessage()) for record in logs.records), 300)

    def test_local_window_keeps_full_access_without_password(self):
        self.enable()
        status, _, payload = self.request("GET", "/api/system/settings", remote=False)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(payload)["success"])
        status, _, payload = self.request("GET", "/api/state", remote=False)
        self.assertNotIn("remote", json.loads(payload))
        status, _, payload = self.request("GET", "/", remote=False)
        self.assertIn(self.LOCAL_CSRF.encode(), payload)
        self.assertNotIn(b"pt2vhf-remote", payload)

    def test_network_listener_refuses_everything_while_disabled(self):
        for method, path in (("GET", "/"), ("GET", "/api/state"), ("GET", "/api/remote/session"),
                             ("POST", "/api/remote/login")):
            status, _, _ = self.request(method, path, {"password": PASSWORD} if method == "POST" else None)
            self.assertEqual(status, 403, path)

    def test_page_for_visitors_has_no_local_token(self):
        self.enable(map="public")
        status, headers, payload = self.request("GET", "/mapa")
        self.assertEqual(status, 200)
        self.assertIn(b'<meta name="pt2vhf-remote" content="1">', payload)
        self.assertNotIn(self.LOCAL_CSRF.encode(), payload)
        self.assertNotIn(b"__CSRF_TOKEN__", payload)
        self.assertEqual(headers["x-frame-options"], ["DENY"])

    def test_app_page_sends_only_the_origin_as_referrer_so_map_tiles_load(self):
        """O OpenStreetMap devolve a imagem "Access blocked" (403) a pedidos sem Referer: com
        ``no-referrer`` o mapa da página da rede ficava todo bloqueado. A página do aplicativo manda
        só a origem, nunca o caminho, igual à janela local; a página de entrada não manda nada."""
        self.enable(map="public")
        self.assertEqual(self.request("GET", "/mapa")[1]["referrer-policy"], ["strict-origin-when-cross-origin"])
        self.assertEqual(self.request("GET", "/entrar")[1]["referrer-policy"], ["no-referrer"])

    def visitor_meta(self, payload):
        import html as html_module
        marker = b'<meta name="pt2vhf-visitor" content="'
        raw = payload[payload.index(marker) + len(marker):].split(b'"', 1)[0]
        return json.loads(html_module.unescape(raw.decode("utf-8")))

    def test_page_tells_the_interface_what_this_visitor_sees(self):
        self.enable(map="public", traffic="auth")
        visitor = self.visitor_meta(self.request("GET", "/")[2])
        self.assertEqual((visitor["authenticated"], visitor["login"]), (False, True))
        self.assertEqual((visitor["sections"]["map"], visitor["sections"]["traffic"]), (True, False))
        cookie, csrf = self.session()
        payload = self.request("GET", "/", cookie=cookie)[2]
        self.assertTrue(self.visitor_meta(payload)["sections"]["traffic"])
        self.assertIn(csrf.encode(), payload)

    def test_visitor_who_sees_nothing_gets_only_the_login_page(self):
        self.enable()                                    # tudo com senha: nada para mostrar antes de entrar
        for path in ("/", "/mapa", "/entrar"):
            status, headers, payload = self.request("GET", path)
            self.assertEqual(status, 200, path)
            self.assertIn(b'type="password"', payload, path)
            self.assertNotIn(b"pt2vhf-csrf", payload, path)          # a aplicação não é entregue
            self.assertIn("default-src 'none'", headers["content-security-policy"][0])
            self.assertIn("frame-ancestors 'none'", headers["content-security-policy"][0])
            self.assertEqual(headers["cache-control"], ["no-store"])
        cookie, _ = self.session()
        payload = self.request("GET", "/mapa", cookie=cookie)[2]
        self.assertIn(b'<meta name="pt2vhf-remote" content="1">', payload)
        self.assertNotIn(b'type="password"', payload)

    def test_login_page_is_always_reachable_and_follows_the_language(self):
        self.enable(map="public")
        self.assertIn(b'type="password"', self.request("GET", "/entrar")[2])
        self.assertIn("Senha", self.request("GET", "/entrar")[2].decode("utf-8"))
        self.db.set_system_settings({"language": "en"})
        self.assertIn("Password", self.request("GET", "/entrar")[2].decode("utf-8"))

    def test_unknown_host_is_refused(self):
        self.enable(map="public")
        self.assertEqual(self.request("GET", "/api/nodes", host="evil.example:8790")[0], 403)
        self.assertEqual(self.request("GET", "/api/nodes")[0], 200)

    def test_section_with_password(self):
        self.enable()
        status, _, payload = self.request("GET", "/api/nodes")
        self.assertEqual(status, 401)
        self.assertEqual(json.loads(payload)["login_required"], True)
        cookie, _ = self.session()
        self.assertEqual(self.request("GET", "/api/nodes", cookie=cookie)[0], 200)
        self.assertEqual(self.request("GET", "/api/nodes", cookie="pt2vhf_session=" + "x" * 43)[0], 401)

    def test_local_only_routes_are_refused_even_after_login(self):
        self.enable()
        cookie, csrf = self.session()
        for path in ("/api/system/settings", "/api/web-access", "/api/backup/download", "/health", "/configuracoes"):
            self.assertEqual(self.request("GET", path, cookie=cookie)[0], 403, path)
        for path in ("/api/system/settings", "/api/web-access/save", "/api/web-access/password", "/api/sources/delete"):
            status, _, _ = self.request("POST", path, {"theme": "light"}, cookie=cookie, csrf=csrf,
                                        origin="http://192.168.0.10:8790")
            self.assertEqual(status, 403, path)
        self.assertEqual(self.db.system_settings()["theme"], "dark")

    def test_support_routes_are_local_only(self):
        """PT2VHF Support: a tela de apoio consulta o site e abre o navegador deste computador.
        Um visitante da rede não aciona nada disso, com ou sem senha."""
        self.enable(map="public")
        self.assertIn(self.request("GET", "/api/support/status")[0], (401, 403))
        cookie, csrf = self.session()
        self.assertEqual(self.request("GET", "/api/support/status", cookie=cookie)[0], 403)
        for path, body in (("/api/support/pix", {"amount": "10.00"}), ("/api/support/open", {"method": "bmc"})):
            status, _, _ = self.request("POST", path, body, cookie=cookie, csrf=csrf,
                                        origin="http://192.168.0.10:8790")
            self.assertEqual(status, 403, path)

    def test_login_cookie_and_logout(self):
        self.enable()
        status, cookie, body, headers = self.login()
        self.assertEqual(status, 200)
        self.assertRegex(cookie, r"^pt2vhf_session=[A-Za-z0-9_-]{40,}; ")
        for attribute in ("HttpOnly", "SameSite=Strict", "Path=/", "Max-Age=%d" % webaccess.SESSION_SECONDS):
            self.assertIn(attribute, cookie)
        self.assertNotIn(cookie.split(";")[0].split("=")[1], json.dumps(body))
        self.assertEqual(headers["cache-control"], ["no-store"])
        name = cookie.split(";")[0]
        status, _, payload = self.request("GET", "/api/remote/session", cookie=name)
        self.assertEqual(json.loads(payload)["remote"]["authenticated"], True)
        self.assertEqual(json.loads(payload)["csrf"], body["csrf"])
        status, headers, _ = self.request("POST", "/api/remote/logout", {}, cookie=name, csrf=body["csrf"],
                                          origin="http://192.168.0.10:8790")
        self.assertEqual(status, 200)
        self.assertIn("Max-Age=0", headers["set-cookie"][0])
        self.assertEqual(self.request("GET", "/api/nodes", cookie=name)[0], 401)

    def test_wrong_password_and_lockout(self):
        self.enable()
        for _ in range(webaccess.MAX_FAILURES):
            status, cookie, body, _ = self.login("senha-errada-123")
            self.assertEqual((status, cookie), (401, ""))
            self.assertNotIn("csrf", body)
        status, cookie, _, headers = self.login()
        self.assertEqual((status, cookie), (429, ""))
        self.assertGreater(int(headers["retry-after"][0]), 0)
        self.assertEqual(self.login(client="192.168.0.21")[0], 200)

    def test_login_body_is_validated(self):
        self.enable()
        for body in ({}, {"password": 5}, {"password": ["a"]}, {"password": "x" * 500}, []):
            status, headers, _ = self.request("POST", "/api/remote/login", body, origin="http://192.168.0.10:8790")
            self.assertIn(status, (400, 401), repr(body))
            self.assertNotIn("set-cookie", headers)

    def test_cross_site_posts_are_refused(self):
        self.enable(send="auth")
        cookie, csrf = self.session()
        body = {"source_id": 1, "text": "oi", "channel": 0}
        attempts = {"sem token": dict(cookie=cookie, origin="http://192.168.0.10:8790"),
                    "token local": dict(cookie=cookie, csrf=self.LOCAL_CSRF, origin="http://192.168.0.10:8790"),
                    "outra origem": dict(cookie=cookie, csrf=csrf, origin="http://evil.example"),
                    "login de outra origem": None}
        for name, kwargs in attempts.items():
            if kwargs is None:
                status, _, _ = self.request("POST", "/api/remote/login", {"password": PASSWORD},
                                            origin="http://evil.example")
            else:
                status, _, _ = self.request("POST", "/api/messages/send", body, **kwargs)
            self.assertEqual(status, 403, name)
        self.assertEqual(self.sent, [])

    def test_sending_needs_login_and_the_section(self):
        self.enable(send="auth")
        body = {"source_id": 1, "text": "oi", "channel": 0}
        origin = "http://192.168.0.10:8790"
        self.assertEqual(self.request("POST", "/api/messages/send", body, origin=origin)[0], 401)
        cookie, csrf = self.session()
        status, _, _ = self.request("POST", "/api/messages/send", body, cookie=cookie, csrf=csrf, origin=origin)
        self.assertNotIn(status, (401, 403))                      # passou pela porta; o envio é do app
        self.web.save({"sections": {"send": "off"}})
        cookie, csrf = self.session()
        self.assertEqual(self.request("POST", "/api/messages/send", body, cookie=cookie, csrf=csrf, origin=origin)[0], 403)

    def test_state_and_messages_are_filtered(self):
        self.enable(map="public", channel_messages="public", private_messages="auth")
        self.db.sources = lambda: [{"id": 1, "name": "Base", "kind": "tcp", "enabled": True,
                                    "config": {"host": "192.168.0.9"}}]
        status, _, payload = self.request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertNotIn(b"192.168.0.9", payload)
        self.assertEqual(json.loads(payload)["remote"]["authenticated"], False)
        status, _, payload = self.request("GET", "/api/messages")
        self.assertEqual([m["id"] for m in json.loads(payload)["data"]], [1])
        cookie, _ = self.session()
        status, _, payload = self.request("GET", "/api/messages", cookie=cookie)
        self.assertEqual([m["id"] for m in json.loads(payload)["data"]], [1, 3])
        status, _, payload = self.request("GET", "/api/activity")
        self.assertNotIn(b"192.168.0.9", payload)

    def test_statistics_do_not_reveal_connection_addresses(self):
        self.enable(stats="public")
        status, _, payload = self.request("GET", "/api/stats")
        self.assertEqual(status, 200)
        self.assertNotIn(b"192.168.0.9", payload)
        self.assertEqual(json.loads(payload)["connections"]["1"]["status"], "connected")

    def test_packet_detail_of_administration_is_refused(self):
        self.enable(traffic="public")
        ports, real = {7: "ADMIN_APP", 8: "TELEMETRY_APP"}, self.db._rows
        self.db._rows = lambda sql, args=(): (
            [{"port": ports[args[0]], "to_node": 0x1234, "text_preview": ""}] if "FROM packets WHERE id" in sql
            else real(sql, args))
        self.db.packet_detail = lambda packet_id: {"summary": "", "fields": [],
                                                   "json": '{"admin": {"session_passkey": "segredo"}}'}
        status, _, payload = self.request("GET", "/api/packet?id=7")
        self.assertEqual(status, 403)
        self.assertNotIn(b"segredo", payload)
        self.assertEqual(self.request("GET", "/api/packet?id=8")[0], 200)

    def test_terrain_profile_is_not_served_to_the_network(self):
        # Esse cálculo baixa dados de relevo da internet: visitante não dispara download.
        self.enable(stats="public")
        self.assertEqual(self.request("GET", "/api/insights/terrain?a=1&b=2")[0], 403)
        self.assertNotIn(self.request("GET", "/api/insights/routes")[0], (401, 403))

    def test_owner_manages_access_only_from_the_local_window(self):
        post = lambda path, body: self.request("POST", path, body, remote=False, csrf=self.LOCAL_CSRF,
                                               origin="http://127.0.0.1:8789")
        status, _, payload = self.request("GET", "/api/web-access", remote=False)
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(payload)["data"]["enabled"])
        self.assertEqual(post("/api/web-access/save", {"enabled": True})[0], 400)       # ainda sem senha
        self.assertEqual(post("/api/web-access/password", {"password": "curta"})[0], 400)
        status, _, payload = post("/api/web-access/password", {"password": PASSWORD})
        self.assertEqual(status, 200)
        self.assertNotIn(PASSWORD.encode(), payload)
        status, _, payload = post("/api/web-access/save", {"enabled": True, "sections": {"map": "public"}})
        data = json.loads(payload)["data"]
        self.assertTrue(data["enabled"] and data["password_set"])
        self.assertEqual(data["sections"]["map"], "public")
        self.assertNotIn(b"hash", payload)
        self.assertEqual(self.request("GET", "/api/nodes")[0], 200)                     # passou a valer na rede


class Wiring(unittest.TestCase):
    APP = (ROOT / "mesh_analyzer" / "app.py").read_text(encoding="utf-8")

    def test_main_address_still_refuses_the_network(self):
        from mesh_analyzer.app import main
        with self.assertRaises(SystemExit):
            main(["--host", "0.0.0.0", "--headless", "--no-browser"])

    def test_network_listener_is_separate_and_stopped_on_shutdown(self):
        self.assertIn("server.remote=False", self.APP)
        self.assertIn("lan.remote=True", self.APP)
        cleanup = self.APP[self.APP.index("def clean_up_once"):self.APP.index("def update_shutdown_coordinator")]
        self.assertIn("lan_listener.stop()", cleanup)

    def test_password_never_reaches_the_log(self):
        source = (ROOT / "mesh_analyzer" / "webaccess.py").read_text(encoding="utf-8")
        for line in source.splitlines():
            if "LOG." in line:
                self.assertNotIn("password", line)


if __name__ == "__main__":
    unittest.main()

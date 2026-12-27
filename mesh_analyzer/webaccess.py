"""#3 Acesso web pela rede: senha, sessões e o que cada visitante pode ver.

A janela local (127.0.0.1) continua com acesso completo e sem senha. Os outros computadores
entram por uma segunda escuta, separada, que nega tudo por padrão: só passa a rota listada em
``ROUTES``, e só quando a seção dela está publicada. Cada seção é "public" (aberta a quem
alcançar o endereço), "auth" (só com a senha) ou "off". Configurações, ferramentas, backup,
firmware e atualização nunca são publicados: ficam só na janela local.

A conexão é HTTP sem criptografia. Serve para a rede local de confiança; não deve ser
exposta à internet.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import ipaddress
import logging
import math
import secrets
import socket
import threading
import time

LOG = logging.getLogger(__name__)

SECTIONS = ("map", "traffic", "stats", "channel_messages", "private_messages", "send")
# Nunca abertas sem senha: leitura de conversas particulares e transmissão pelo rádio.
SENSITIVE = frozenset({"private_messages", "send"})
LEVELS = ("public", "auth", "off")
DEFAULT_SECTIONS = {"map": "auth", "traffic": "auth", "stats": "auth",
                    "channel_messages": "off", "private_messages": "off", "send": "off"}
DEFAULT_PORT = 8790
PBKDF2_ITERATIONS = 600_000
PASSWORD_MIN, PASSWORD_MAX = 10, 128
SESSION_SECONDS = 12 * 3600
MAX_SESSIONS = 200
MAX_FAILURES = 5
BLOCK_SECONDS = 60
MAX_BLOCK_SECONDS = 900
MAX_TRACKED_CLIENTS = 1000
COOKIE = "pt2vhf_session"
# Tipos cujo detalhe (o pacote inteiro) pode sair pela rede. Administração, aplicações privadas e
# tipos desconhecidos ficam de fora: podem carregar chaves e senhas do rádio.
SAFE_DETAIL_PORTS = frozenset({"TELEMETRY_APP", "POSITION_APP", "NODEINFO_APP", "TRACEROUTE_APP",
                               "ROUTING_APP", "NEIGHBORINFO_APP"})
BROADCAST = 0xFFFFFFFF

PAGES = ("/", "/mapa", "/nos", "/trafego", "/mensagens", "/estatisticas")
LOGIN_PAGE = "/entrar"
SESSION_ROUTES = frozenset({("GET", "/api/remote/session"), ("POST", "/api/remote/login"),
                            ("POST", "/api/remote/logout")})
# Única lista do que a rede alcança. O que não está aqui responde 403, com ou sem senha.
ROUTES = {
    ("GET", "/api/state"): "base", ("GET", "/api/activity"): "base",
    ("GET", "/api/nodes"): "map", ("GET", "/api/nodes/hops"): "map", ("GET", "/api/links"): "map",
    ("GET", "/api/waypoints"): "map", ("GET", "/api/communications"): "map",
    ("GET", "/api/packets"): "traffic", ("GET", "/api/packet"): "traffic",
    ("GET", "/api/stats"): "stats", ("GET", "/api/analytics"): "stats",
    ("GET", "/api/messages"): "messages", ("GET", "/api/messages/search"): "messages",
    ("GET", "/api/messages/context"): "messages", ("GET", "/api/messages/delivery"): "messages",
    ("GET", "/api/channels"): "messages",
    ("POST", "/api/messages/react"): "send", ("POST", "/api/messages/retry"): "send",
    ("POST", "/api/messages/send"): "send", ("POST", "/api/queries/send"): "send",
    ("GET", "/api/queries"): "send",
}
PREFIXES = {("GET", "/api/insights/"): "stats"}
GROUPS = {"base": SECTIONS, "messages": ("channel_messages", "private_messages")}


LOGIN_TEXT = {
    "pt": {"intro": "Informe a senha criada pelo dono desta estação.", "password": "Senha", "submit": "Entrar",
           "wrong": "Senha incorreta.", "wait": "Muitas tentativas. Tente de novo em {s} s.",
           "fail": "Não foi possível entrar. Tente de novo.", "back": "Continuar sem entrar",
           "nothing": "Nenhuma seção está publicada para a rede neste momento.",
           "note": "Conexão sem criptografia: use somente na rede local de confiança."},
    "en": {"intro": "Enter the password created by the owner of this station.", "password": "Password",
           "submit": "Sign in", "wrong": "Wrong password.", "wait": "Too many attempts. Try again in {s} s.",
           "fail": "Could not sign in. Try again.", "back": "Continue without signing in",
           "nothing": "No section is published to the network right now.",
           "note": "Unencrypted connection: use it only on a trusted local network."},
    "es": {"intro": "Escriba la contraseña creada por el dueño de esta estación.", "password": "Contraseña",
           "submit": "Entrar", "wrong": "Contraseña incorrecta.", "wait": "Demasiados intentos. Intente de nuevo en {s} s.",
           "fail": "No fue posible entrar. Intente de nuevo.", "back": "Continuar sin entrar",
           "nothing": "Ninguna sección está publicada para la red en este momento.",
           "note": "Conexión sin cifrado: úsela solo en una red local de confianza."},
    "de": {"intro": "Geben Sie das vom Betreiber dieser Station festgelegte Passwort ein.", "password": "Passwort",
           "submit": "Anmelden", "wrong": "Falsches Passwort.", "wait": "Zu viele Versuche. Erneut versuchen in {s} s.",
           "fail": "Anmeldung nicht möglich. Bitte erneut versuchen.", "back": "Ohne Anmeldung fortfahren",
           "nothing": "Derzeit ist kein Bereich für das Netzwerk freigegeben.",
           "note": "Unverschlüsselte Verbindung: nur in einem vertrauenswürdigen lokalen Netzwerk verwenden."},
    "fr": {"intro": "Saisissez le mot de passe créé par le propriétaire de cette station.", "password": "Mot de passe",
           "submit": "Se connecter", "wrong": "Mot de passe incorrect.", "wait": "Trop de tentatives. Réessayez dans {s} s.",
           "fail": "Connexion impossible. Réessayez.", "back": "Continuer sans se connecter",
           "nothing": "Aucune section n’est publiée sur le réseau pour le moment.",
           "note": "Connexion non chiffrée : à utiliser uniquement sur un réseau local de confiance."},
    "it": {"intro": "Inserisci la password creata dal proprietario di questa stazione.", "password": "Password",
           "submit": "Accedi", "wrong": "Password errata.", "wait": "Troppi tentativi. Riprova tra {s} s.",
           "fail": "Impossibile accedere. Riprova.", "back": "Continua senza accedere",
           "nothing": "Nessuna sezione è pubblicata sulla rete in questo momento.",
           "note": "Connessione non cifrata: usala solo in una rete locale affidabile."},
    "pl": {"intro": "Wpisz hasło ustawione przez właściciela tej stacji.", "password": "Hasło",
           "submit": "Zaloguj", "wrong": "Nieprawidłowe hasło.", "wait": "Zbyt wiele prób. Spróbuj ponownie za {s} s.",
           "fail": "Nie udało się zalogować. Spróbuj ponownie.", "back": "Kontynuuj bez logowania",
           "nothing": "Obecnie żadna sekcja nie jest udostępniona w sieci.",
           "note": "Połączenie nieszyfrowane: używaj tylko w zaufanej sieci lokalnej."},
    "ms": {"intro": "Masukkan kata laluan yang ditetapkan oleh pemilik stesen ini.", "password": "Kata laluan",
           "submit": "Log masuk", "wrong": "Kata laluan salah.", "wait": "Terlalu banyak cubaan. Cuba lagi dalam {s} s.",
           "fail": "Tidak dapat log masuk. Cuba lagi.", "back": "Teruskan tanpa log masuk",
           "nothing": "Tiada bahagian diterbitkan ke rangkaian buat masa ini.",
           "note": "Sambungan tanpa penyulitan: gunakan hanya dalam rangkaian setempat yang dipercayai."},
    "tr": {"intro": "Bu istasyonun sahibinin belirlediği parolayı girin.", "password": "Parola",
           "submit": "Giriş yap", "wrong": "Parola yanlış.", "wait": "Çok fazla deneme. {s} sn sonra tekrar deneyin.",
           "fail": "Giriş yapılamadı. Tekrar deneyin.", "back": "Giriş yapmadan devam et",
           "nothing": "Şu anda ağda yayımlanmış bir bölüm yok.",
           "note": "Şifrelenmemiş bağlantı: yalnızca güvenilir bir yerel ağda kullanın."},
}
LOGIN_HTML = """<!doctype html>
<html lang="__LANG__"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<title>PT2VHF Mesh Analyzer</title>
<style nonce="__NONCE__">
:root{color-scheme:dark light;--bg:#0f1720;--card:#17222e;--line:#2b3b4d;--text:#e8eef5;--muted:#9fb0c3;--accent:#2f9e6e;--bad:#ff8f8f}
@media (prefers-color-scheme:light){:root{--bg:#f2f5f8;--card:#fff;--line:#c9d3de;--text:#16202b;--muted:#51606f;--accent:#1c7a52;--bad:#b3261e}}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:grid;place-items:center;background:var(--bg);color:var(--text);font:16px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;padding:16px}
main{width:100%;max-width:380px;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:28px 24px}
h1{font-size:1.15rem;margin:0 0 4px}
p{margin:0 0 16px;color:var(--muted)}
label{display:block;font-weight:600;margin-bottom:6px}
input{width:100%;padding:11px 12px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--text);font:inherit}
button{width:100%;margin-top:14px;padding:11px 12px;border:0;border-radius:8px;background:#1c7a52;color:#fff;font:inherit;font-weight:600;cursor:pointer}
button:disabled{opacity:.6;cursor:progress}
input:focus-visible,button:focus-visible,a:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
#loginStatus{min-height:1.5em;margin:12px 0 0;color:var(--bad)}
a{color:var(--text)}
.note{font-size:.85rem;margin:18px 0 0}
</style></head><body><main>
<h1>PT2VHF Mesh Analyzer</h1>
__BODY__
<p class="note">__NOTE__</p>
</main>
<script nonce="__NONCE__">
(function(){var f=document.getElementById('loginForm');if(!f)return;
var p=document.getElementById('password'),b=document.getElementById('loginSubmit'),s=document.getElementById('loginStatus');
f.addEventListener('submit',function(e){e.preventDefault();b.disabled=true;s.textContent='';
fetch('/api/remote/login',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:p.value})})
.then(function(r){return r.json().catch(function(){return {};}).then(function(d){
if(r.ok&&d.success){location.replace(location.pathname==='/entrar'?'/':location.pathname);return;}
s.textContent=r.status===429?f.dataset.wait.replace('{s}',String(Number(d.retry_after)||60)):(r.status===401?f.dataset.wrong:f.dataset.fail);
b.disabled=false;p.select();});})
.catch(function(){s.textContent=f.dataset.fail;b.disabled=false;});});})();
</script></body></html>
"""
LOGIN_FORM = """<p>__INTRO__</p>
<form id="loginForm" data-wrong="__WRONG__" data-wait="__WAIT__" data-fail="__FAIL__">
<label for="password">__PASSWORD__</label>
<input id="password" name="password" type="password" autocomplete="current-password" maxlength="128" required autofocus>
<button id="loginSubmit" type="submit">__SUBMIT__</button>
<p id="loginStatus" role="alert"></p>
</form>"""


def login_page(language, nonce, visitor):
    """Página de entrada, pequena e sem a aplicação: quem ainda não pode ver nada só recebe isto."""
    text = LOGIN_TEXT.get(language) or LOGIN_TEXT["pt"]
    safe = {name: html.escape(value, quote=True) for name, value in text.items()}
    browsing = any(visitor["sections"].values())
    if visitor["login"] and not visitor["authenticated"]:
        body = LOGIN_FORM
        for name in ("intro", "wrong", "wait", "fail", "password", "submit"):
            body = body.replace("__%s__" % name.upper(), safe[name])
    else:
        body = "" if browsing else "<p>%s</p>" % safe["nothing"]
    if browsing:
        body += '\n<p class="note"><a href="/">%s</a></p>' % safe["back"]
    lang = language if language in LOGIN_TEXT else "pt"
    return (LOGIN_HTML.replace("__BODY__", body).replace("__NOTE__", safe["note"])
            .replace("__LANG__", lang).replace("__NONCE__", html.escape(nonce, quote=True)))


class AuthError(Exception):
    """Senha recusada. ``retry_after`` > 0 quando o computador está bloqueado por tentativas."""

    def __init__(self, message="Senha incorreta", retry_after=0):
        super().__init__(message)
        self.retry_after = int(retry_after)


def machine_names():
    """Nomes pelos quais este computador pode ser chamado na rede local."""
    try:
        name = socket.gethostname().strip().lower()
    except OSError:
        name = ""
    name = name or "localhost"
    return [name, name.split(".")[0] + ".local", "localhost"]


def local_addresses():
    """Endereços IPv4 desta máquina na rede, para mostrar o link ao dono. Não envia pacotes."""
    found = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))          # endereço de documentação: só escolhe a interface
            found.append(probe.getsockname()[0])
    except OSError:
        pass
    try:
        found.extend(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    result = []
    for address in found:
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            continue
        if ip.version == 4 and not ip.is_loopback and not ip.is_unspecified and address not in result:
            result.append(address)
    return result


def is_channel_message(row):
    """Mesma regra da interface: sem destino ou destino geral é canal; o resto é particular."""
    return row.get("to_node") is None or row.get("to_node") == BROADCAST


def _message_like(packet):
    return "TEXT_MESSAGE" in str(packet.get("port") or "") or str(packet.get("port")) in ("1", "7") \
        or bool(packet.get("text_preview"))


class WebAccess:
    def __init__(self, db, clock=time.time, iterations=PBKDF2_ITERATIONS, local_port=None):
        self.db = db
        self.clock = clock
        self.iterations = int(iterations)
        self.local_port = local_port
        self.on_change = None
        self.status = dict            # o app troca pelo estado da escuta (porta aberta, endereços)
        self._lock = threading.RLock()
        self._sessions = {}
        self._failures = {}
        self._data = self._load()

    # --- configuração -------------------------------------------------------------------
    def _load(self):
        stored = self.db._setting("web_access")
        stored = stored if isinstance(stored, dict) else {}
        sections = dict(DEFAULT_SECTIONS)
        given = stored.get("sections") if isinstance(stored.get("sections"), dict) else {}
        for name in SECTIONS:
            level = given.get(name)
            if level in LEVELS and not (level == "public" and name in SENSITIVE):
                sections[name] = level
        record = stored.get("password")
        valid = (isinstance(record, dict) and record.get("algorithm") == "pbkdf2_sha256"
                 and type(record.get("iterations")) is int and 1 <= record["iterations"] <= 5_000_000
                 and self._hex(record.get("salt"), 16) and self._hex(record.get("hash"), 32))
        port = stored.get("port")
        port = port if type(port) is int and 1024 <= port <= 65535 and port != self.local_port else DEFAULT_PORT
        return {"enabled": stored.get("enabled") is True and bool(valid), "port": port,
                "sections": sections, "password": dict(record) if valid else None}

    @staticmethod
    def _hex(value, size):
        try:
            return isinstance(value, str) and len(bytes.fromhex(value)) == size
        except ValueError:
            return False

    def _store(self):
        self.db._set_setting("web_access", self._data)

    def config(self):
        """O que a tela de Configurações mostra. Nunca inclui o hash nem o sal da senha."""
        with self._lock:
            return {"enabled": self._data["enabled"], "port": self._data["port"],
                    "sections": dict(self._data["sections"]),
                    "password_set": self._data["password"] is not None}

    def active(self):
        with self._lock:
            return self._data["enabled"] and self._data["password"] is not None

    def save(self, changes):
        if not isinstance(changes, dict) or not changes or set(changes) - {"enabled", "port", "sections"}:
            raise ValueError("Informe as opções do acesso pela rede")
        with self._lock:
            data = {**self._data, "sections": dict(self._data["sections"])}
            if "enabled" in changes:
                if type(changes["enabled"]) is not bool:
                    raise ValueError("Acesso pela rede deve ser ligado ou desligado")
                data["enabled"] = changes["enabled"]
            if "port" in changes:
                port = changes["port"]
                if type(port) is not int or not 1024 <= port <= 65535:
                    raise ValueError("Porta do acesso pela rede: de 1024 a 65535")
                if port == self.local_port:
                    raise ValueError("Escolha uma porta diferente da usada pela janela local")
                data["port"] = port
            if "sections" in changes:
                sections = changes["sections"]
                if not isinstance(sections, dict) or set(sections) - set(SECTIONS):
                    raise ValueError("Seção desconhecida")
                for name, level in sections.items():
                    if level not in LEVELS:
                        raise ValueError("Cada seção deve ser aberta, com senha ou desligada")
                    if level == "public" and name in SENSITIVE:
                        raise ValueError("Mensagens particulares e envio pelo rádio só podem ser publicados com senha")
                    data["sections"][name] = level
            if data["enabled"] and data["password"] is None:
                raise ValueError("Crie a senha antes de ligar o acesso pela rede")
            if not data["enabled"]:
                self._sessions.clear()
            self._data = data
            self._store()
        self._changed()
        return self.config()

    def set_password(self, password):
        if not isinstance(password, str) or not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
            raise ValueError("A senha deve ter de %d a %d caracteres" % (PASSWORD_MIN, PASSWORD_MAX))
        if len(set(password)) < 4:
            raise ValueError("Use uma senha menos repetitiva")
        salt = secrets.token_bytes(16)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, self.iterations)
        with self._lock:
            self._data = {**self._data, "password": {"algorithm": "pbkdf2_sha256", "iterations": self.iterations,
                                                     "salt": salt.hex(), "hash": digest.hex()}}
            self._sessions.clear()
            self._store()
        self._changed()

    def _changed(self):
        if self.on_change:
            try:
                self.on_change()
            except Exception:
                LOG.exception("Acesso pela rede: falha ao aplicar a mudança")

    # --- sessões ------------------------------------------------------------------------
    def _verify(self, password):
        record = self._data["password"]
        if record is None or not isinstance(password, str) or len(password) > PASSWORD_MAX:
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(record["salt"]),
                                     record["iterations"])
        return hmac.compare_digest(digest, bytes.fromhex(record["hash"]))

    def login(self, client, password):
        """Devolve ``(token, csrf)``. Levanta ``AuthError`` se a senha for recusada ou houver bloqueio."""
        client = str(client or "")[:64]
        with self._lock:
            if not self.active():
                raise AuthError("Acesso pela rede desligado")
            now = self.clock()
            entry = self._failures.get(client)
            if entry and now < entry["until"]:
                raise AuthError("Muitas tentativas. Aguarde para tentar de novo.", math.ceil(entry["until"] - now))
            # A tentativa entra na conta antes da verificação: pedidos simultâneos do mesmo
            # computador não rendem mais palpites do que o limite.
            if entry is None:
                while len(self._failures) >= MAX_TRACKED_CLIENTS:
                    self._failures.pop(min(self._failures, key=lambda k: self._failures[k]["seen"]))
                entry = self._failures[client] = {"count": 0, "level": 0, "until": 0.0, "seen": now}
            entry["count"] += 1
            entry["seen"] = now
            if entry["count"] >= MAX_FAILURES:
                entry["count"] = 0
                entry["level"] += 1
                entry["until"] = now + min(BLOCK_SECONDS * 2 ** (entry["level"] - 1), MAX_BLOCK_SECONDS)
                LOG.warning("Acesso pela rede: %s bloqueado por tentativas repetidas", client)
        ok = self._verify(password)           # fora do bloqueio: a derivação é lenta de propósito
        with self._lock:
            if ok:
                self._failures.pop(client, None)
                token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
                while len(self._sessions) >= MAX_SESSIONS:
                    self._sessions.pop(min(self._sessions, key=lambda k: self._sessions[k]["expires"]))
                self._sessions[self._key(token)] = {"csrf": csrf, "expires": self.clock() + SESSION_SECONDS}
                return token, csrf
            raise AuthError()

    @staticmethod
    def _key(token):
        return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()

    def session(self, token):
        if not isinstance(token, str) or not token:
            return None
        with self._lock:
            key = self._key(token)
            found = self._sessions.get(key)
            if found is None:
                return None
            if self.clock() >= found["expires"] or not self.active():
                self._sessions.pop(key, None)
                return None
            return {"csrf": found["csrf"]}

    def logout(self, token):
        if isinstance(token, str) and token:
            with self._lock:
                self._sessions.pop(self._key(token), None)

    # --- política -----------------------------------------------------------------------
    def _visible(self, section, session):
        level = self._data["sections"][section]
        return level == "public" or (level == "auth" and bool(session))

    def decide(self, method, path, session):
        """``("allow"|"login"|"deny", seção)`` para uma requisição que chegou pela rede."""
        with self._lock:
            if not self.active():
                return "deny", None
            if method == "GET" and (path in PAGES or path == LOGIN_PAGE or path.startswith("/estatisticas/")):
                return "allow", "page"
            if (method, path) in SESSION_ROUTES:
                return "allow", "session"
            section = ROUTES.get((method, path))
            if section is None:
                section = next((name for (verb, prefix), name in PREFIXES.items()
                                if verb == method and path.startswith(prefix)), None)
            if section is None:
                return "deny", None
            names = GROUPS.get(section, (section,))
            if any(self._visible(name, session) for name in names):
                return "allow", section
            if not session and any(self._data["sections"][name] == "auth" for name in names):
                return "login", section
            return "deny", section

    def visitor(self, session):
        """O que este visitante enxerga agora: usado pela interface para montar o menu."""
        with self._lock:
            allowed = lambda table: sorted("%s %s" % key for key in table
                                           if self.decide(key[0], key[1], session)[0] == "allow")
            return {"authenticated": bool(session),
                    "login": any(level == "auth" for level in self._data["sections"].values()),
                    "sections": {name: self._visible(name, session) for name in SECTIONS},
                    # A interface só pede o que está aqui; quem decide de fato é ``decide``, a cada requisição.
                    "routes": allowed(ROUTES), "prefixes": allowed(PREFIXES)}

    def host_allowed(self, header):
        """Só endereço IP ou o nome desta máquina: fecha a porta para DNS rebinding."""
        if not isinstance(header, str) or not header or any(c.isspace() for c in header):
            return False
        host = header.strip().lower()
        if host.startswith("["):
            host = host[1:].split("]")[0]
        elif host.count(":") == 1:
            host = host.split(":")[0]
        try:
            ipaddress.ip_address(host)
            return True
        except ValueError:
            return host in machine_names()

    # --- filtros das respostas ----------------------------------------------------------
    def messages(self, rows, session):
        with self._lock:
            channel = self._visible("channel_messages", session)
            private = self._visible("private_messages", session)
        return [row for row in rows if (channel if is_channel_message(row) else private)]

    def packet_visible(self, packet, session):
        """O conteúdo de um pacote de texto só aparece se a conversa dele estiver publicada."""
        if not _message_like(packet):
            return True
        return bool(self.messages([packet], session))

    def packet_detail_allowed(self, packet, session):
        """O detalhe é o pacote inteiro: só para conversa publicada ou tipo conhecido e inofensivo."""
        if _message_like(packet):
            return bool(self.messages([packet], session))
        return str(packet.get("port") or "") in SAFE_DETAIL_PORTS

    def packets(self, rows, session):
        for row in rows:
            if not self.packet_visible(row, session):
                row["text_preview"] = ""
                row["summary"] = ""
        return rows

    @staticmethod
    def connections(snapshot):
        return {str(key): {name: value[name] for name in ("status", "tx_capable", "local_node_num") if name in value}
                for key, value in (snapshot or {}).items() if isinstance(value, dict)}

    def state(self, state, session):
        """Estado geral sem endereços, credenciais nem preferências do dono."""
        system = state.get("system") or {}
        return {"success": True, "version": state.get("version"),
                "sources": [{name: source.get(name) for name in ("id", "name", "kind", "enabled")}
                            for source in state.get("sources") or []],
                "connections": self.connections(state.get("connections")),
                "counts": state.get("counts"), "retention": state.get("retention"),
                "system": {name: system[name] for name in ("theme", "language") if name in system},
                "bridge": None, "remote": self.visitor(session)}

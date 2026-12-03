"""#220: núcleo da ponte de texto de canal Meshtastic ⇄ MeshCore (sem I/O).

Compatível com o Mesh Gateway 0.3.0 (contrato do §4 da especificação):

- no rádio, a mensagem repassada é ``[MT:autor] texto`` ou ``[MC:autor] texto``;
- texto recebido por rádio que começa com o prefixo de ponte nunca é repassado
  (anti-loop), reconhecido pela mesma expressão do Mesh Gateway;
- no MQTT, cada mensagem é um JSON ``{"gw","origin","sender","text"}`` publicado
  em ``<topic>/<canal>``, com ``text`` sem o prefixo.

Aqui ficam só regras puras (formato, rotas, deduplicação, limite de envio,
payload MQTT e validação da configuração). Conexões, threads e o broker ficam
em ``bridge_service``.
"""
from __future__ import annotations

import json
import re
import time
from collections import OrderedDict, deque
from dataclasses import dataclass

# Mesma expressão do Mesh Gateway 0.3.0 (mesh_gateway/message.py). Não alterar
# sem versão coordenada dos dois programas.
BRIDGE_PREFIX = re.compile(r"^\[[A-Z]{2,4}:[^\]]*\] ")

ORIGINS = ("MT", "MC")
ENDPOINTS = ("meshtastic", "meshcore", "mqtt")
NETWORK_OF = {"meshtastic": "MT", "meshcore": "MC"}
CHANNEL_RANGE = {"meshtastic": range(0, 8), "meshcore": range(0, 40)}
BROADCAST = 0xFFFFFFFF
MIN_BYTES = 16
MAX_BYTES = 228  # maior texto aceito por um pacote Meshtastic
ELLIPSIS = "…"   # 3 bytes em UTF-8
MQTT_QUEUE = 200

DEFAULT_LIMITS = {
    "meshtastic": {"max_per_minute": 10, "burst": 3, "queue_size": 20, "max_bytes": 200},
    "meshcore": {"max_per_minute": 10, "burst": 3, "queue_size": 20, "max_bytes": 130},
}

DEFAULT_CONFIG = {
    "enabled": False,            # R1: a ponte vem desligada
    "gateway_id": "",
    "meshtastic_source": None,   # id da conexão de rádio Meshtastic
    "meshcore_source": None,     # id da conexão de rádio MeshCore
    "mqtt_source": None,         # id do perfil MQTT marcado "usar para ponte"
    "mqtt_topic": "meshgateway",
    "routes": [],
    "limits": DEFAULT_LIMITS,
    "dedup_seconds": 60,
    # Pergunta em aberto §9.3: por padrão, o que chega do MQTT não volta para
    # um rádio da mesma rede de origem (MeshCore remoto → MeshCore local).
    "mqtt_to_same_network": False,
}


@dataclass(frozen=True)
class BridgeMessage:
    origin: str   # rede de origem: "MT" (Meshtastic) ou "MC" (MeshCore)
    sender: str   # autor na rede de origem
    text: str     # texto sem prefixo de ponte


# --- formato no rádio (R5, §4.1) -------------------------------------------------
def sanitize_author(name) -> str:
    """Troca ``]`` por ``)`` e remove quebras de linha: o prefixo precisa continuar reconhecível."""
    out = str(name or "").replace("]", ")").replace("\r", "").replace("\n", "").strip()
    return out or "?"


def is_bridged(text) -> bool:
    return bool(BRIDGE_PREFIX.match(str(text or "")))


def format_text(msg: BridgeMessage, max_bytes: int) -> str:
    """``[ORIGEM:autor] texto`` cortado em ``max_bytes`` bytes UTF-8, sem partir caractere."""
    if int(max_bytes) < MIN_BYTES:
        raise ValueError("max_bytes deve ser pelo menos %d" % MIN_BYTES)
    text = "[%s:%s] %s" % (msg.origin, sanitize_author(msg.sender), msg.text)
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    cut = raw[: int(max_bytes) - len(ELLIPSIS.encode("utf-8"))]
    return cut.decode("utf-8", "ignore") + ELLIPSIS


def log_line(endpoint, channel, targets, msg: BridgeMessage) -> str:
    """Registro do §5: ``origem:canal -> destinos | autor: texto``."""
    dest = ", ".join("%s:%s" % t for t in targets)
    return "%s:%s -> %s | %s: %s" % (endpoint, channel, dest, msg.sender, msg.text)


# --- leitura das mensagens de rádio (R2, R3, R6) -----------------------------------
def _number(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _channel_text(packet, own_num):
    """(canal, texto) de um texto de canal recebido; None para o que não se repassa."""
    if not isinstance(packet, dict):
        return None
    decoded = packet.get("decoded") or {}
    if decoded.get("portnum") not in ("TEXT_MESSAGE_APP", 1):
        return None
    text = decoded.get("text")
    if not isinstance(text, str) or not text.strip():
        return None
    to = _number(packet.get("to"))
    broadcast = to == BROADCAST or (to is None and packet.get("toId") == "^all")
    if not broadcast:
        return None
    if own_num is not None and _number(packet.get("from")) == _number(own_num):
        return None
    if is_bridged(text):
        return None
    channel = _number(packet.get("channel")) or 0
    return channel, text


def from_meshtastic(packet, own_num, nodes_by_num):
    """Autor: ``longName`` → ``shortName`` → ``!xxxxxxxx`` (R3)."""
    parsed = _channel_text(packet, own_num)
    if not parsed:
        return None
    channel, text = parsed
    num = _number(packet.get("from")) or 0
    entry = (nodes_by_num or {}).get(num) or {}
    user = entry.get("user") if isinstance(entry, dict) else None
    user = user if isinstance(user, dict) else {}
    sender = (str(user.get("longName") or "").strip() or str(user.get("shortName") or "").strip()
              or packet.get("fromId") or "!%08x" % (num & 0xFFFFFFFF))
    return channel, BridgeMessage("MT", str(sender), text)


def from_meshcore(packet, own_num):
    """O driver já separa ``"Nome: texto"`` e informa o nome em ``meshcore_sender`` (§6)."""
    parsed = _channel_text(packet, own_num)
    if not parsed:
        return None
    channel, text = parsed
    sender = str(packet.get("meshcore_sender") or "").strip() or "?"
    return channel, BridgeMessage("MC", sender, text)


# --- rotas (R4) --------------------------------------------------------------------
def parse_point(item):
    name, sep, channel = str(item).partition(":")
    name, channel = name.strip(), channel.strip()
    if not sep or not channel:
        raise ValueError("Ponto '%s' deve ser 'conexão:canal'" % item)
    if name not in ENDPOINTS:
        raise ValueError("Conexão desconhecida em '%s' (use meshtastic, meshcore ou mqtt)" % item)
    if name == "mqtt":
        if any(c in channel for c in "/#+") or len(channel) > 64:
            raise ValueError("Canal MQTT '%s' não pode ter / # + nem passar de 64 caracteres" % channel)
        return name, channel
    if not channel.isdigit() or int(channel) not in CHANNEL_RANGE[name]:
        r = CHANNEL_RANGE[name]
        raise ValueError("Canal de %s deve ir de %d a %d" % (name, r.start, r.stop - 1))
    return name, str(int(channel))


def _as_list(value):
    return value if isinstance(value, list) else [value]


def build_routes(routes):
    """Rotas da configuração → mapa origem → destinos.

    Lista ``[a:0, b:0, mqtt:x]``: grupo, o que chega em um ponto vai para todos os outros.
    Mapa ``{from: ..., to: ...}``: mão única. Rotas sobrepostas somam destinos, sem
    duplicar e sem voltar ao ponto de origem.
    """
    if not isinstance(routes, list) or not routes:
        raise ValueError("Informe pelo menos uma rota")
    table = {}

    def link(src, dsts):
        out = table.setdefault(src, [])
        out.extend(d for d in dsts if d != src and d not in out)

    for i, route in enumerate(routes, 1):
        try:
            if isinstance(route, list):
                points = [parse_point(p) for p in route]
                if len(set(points)) < 2:
                    raise ValueError("um grupo precisa de pelo menos dois pontos diferentes")
                for p in points:
                    link(p, points)
            elif isinstance(route, dict) and set(route) == {"from", "to"}:
                srcs = [parse_point(p) for p in _as_list(route["from"])]
                dsts = [parse_point(p) for p in _as_list(route["to"])]
                if not srcs or not dsts:
                    raise ValueError("informe origem e destino")
                for s in srcs:
                    link(s, dsts)
            else:
                raise ValueError("use um grupo [a:0, b:0] ou {from: ..., to: ...}")
        except ValueError as exc:
            raise ValueError("Rota %d: %s" % (i, exc)) from None
    return {k: v for k, v in table.items() if v}


def route_endpoints(routes):
    return {p[0] for src, dsts in build_routes(routes).items() for p in [src, *dsts]}


# --- deduplicação (R7) -------------------------------------------------------------
class Deduplicator:
    def __init__(self, seconds, clock=time.monotonic):
        self.seconds = float(seconds)
        self.clock = clock
        self._seen = OrderedDict()

    def seen(self, key) -> bool:
        if self.seconds <= 0:
            return False
        now = self.clock()
        while self._seen and next(iter(self._seen.values())) <= now - self.seconds:
            self._seen.popitem(last=False)
        if key in self._seen:
            return True
        self._seen[key] = now
        return False


# --- limite de envio por rádio (R8) ------------------------------------------------
class Outbox:
    """Balde de fichas: ``burst`` saem na hora, depois ``max_per_minute`` por minuto.

    O excesso espera na fila de ``queue_size``; com a fila cheia, a mensagem
    nova é descartada e contada em ``dropped``. ``max_per_minute=0`` = sem limite.
    """

    def __init__(self, max_per_minute=0, burst=0, queue_size=20, clock=time.monotonic):
        self.rate = float(max_per_minute) / 60.0
        self.capacity = max(1, int(burst))
        self.tokens = float(self.capacity)
        self.size = max(1, int(queue_size))
        self.clock = clock
        self._last = clock()
        self._queue = deque()
        self.dropped = 0

    def __len__(self):
        return len(self._queue)

    def offer(self, item) -> bool:
        if len(self._queue) >= self.size:
            self.dropped += 1
            return False
        self._queue.append(item)
        return True

    def _refill(self):
        now = self.clock()
        if self.rate:
            self.tokens = min(self.capacity, self.tokens + (now - self._last) * self.rate)
        self._last = now

    def take(self):
        """(item, 0) quando há ficha e mensagem; senão (None, segundos até a próxima ficha)."""
        if not self._queue:
            return None, None
        if not self.rate:
            return self._queue.popleft(), 0.0
        self._refill()
        if self.tokens >= 1 - 1e-9:  # tolera arredondamento do relógio
            self.tokens = max(0.0, self.tokens - 1)
            return self._queue.popleft(), 0.0
        return None, (1 - self.tokens) / self.rate

    def clear(self):
        self._queue.clear()


# --- enlace MQTT (§4.2) ------------------------------------------------------------
def encode_mqtt_payload(gateway_id, msg: BridgeMessage) -> str:
    return json.dumps({"gw": gateway_id, "origin": msg.origin, "sender": msg.sender, "text": msg.text},
                      ensure_ascii=False)


def parse_mqtt_payload(raw, gateway_id):
    """(mensagem, "ok") ou (None, motivo): "malformed", "echo", "origin" ou "bridged"."""
    try:
        if isinstance(raw, (bytes, bytearray)):
            raw = bytes(raw).decode("utf-8")
        data = json.loads(raw)
    except (UnicodeDecodeError, ValueError, TypeError):
        return None, "malformed"
    fields = ("gw", "origin", "sender", "text")
    if not isinstance(data, dict) or any(not isinstance(data.get(k), str) for k in fields):
        return None, "malformed"
    if not data["text"].strip():
        return None, "malformed"
    if data["gw"] == gateway_id:
        return None, "echo"  # R10
    origin = data["origin"].strip().upper()
    if origin not in ORIGINS:
        return None, "origin"
    if is_bridged(data["text"]):
        return None, "bridged"
    return BridgeMessage(origin, data["sender"], data["text"]), "ok"


def mqtt_topic(base, channel) -> str:
    return "%s/%s" % (str(base).rstrip("/"), channel)


def channel_from_topic(base, topic):
    prefix = str(base).rstrip("/") + "/"
    topic = str(topic)
    if not topic.startswith(prefix) or len(topic) == len(prefix):
        return None
    return topic[len(prefix):]


# --- configuração ------------------------------------------------------------------
def _int(value, low, high, label):
    if isinstance(value, bool):
        raise ValueError(label + " inválido")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(label + " inválido") from None
    if not low <= number <= high:
        raise ValueError("%s: use de %d a %d" % (label, low, high))
    return number


def _source_id(value, label):
    if value in (None, "", 0):
        return None
    return _int(value, 1, 10 ** 9, label)


def normalize_config(cfg):
    """Valida e completa a configuração da ponte (campos obrigatórios conforme as rotas, §6)."""
    if cfg is None:
        cfg = {}
    if not isinstance(cfg, dict):
        raise ValueError("Configuração da ponte inválida")
    unknown = set(cfg) - set(DEFAULT_CONFIG)
    if unknown:
        raise ValueError("Opção desconhecida da ponte: " + ", ".join(sorted(unknown)))
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULT_CONFIG.items()}
    out.update({k: v for k, v in cfg.items() if k != "limits"})
    if type(out["enabled"]) is not bool:
        raise ValueError("Ligar a ponte: informe sim ou não")
    if type(out["mqtt_to_same_network"]) is not bool:
        raise ValueError("Opção MQTT → mesma rede: informe sim ou não")
    out["gateway_id"] = str(out["gateway_id"] or "").strip()
    if len(out["gateway_id"]) > 64 or any(c in out["gateway_id"] for c in "/#+"):
        raise ValueError("gateway_id: até 64 caracteres, sem / # +")
    topic = str(out["mqtt_topic"] or "").strip().rstrip("/")
    if not topic or any(c in topic for c in "#+") or len(topic) > 120:
        raise ValueError("Tópico MQTT da ponte: informe um nome sem # nem + (padrão meshgateway)")
    out["mqtt_topic"] = topic
    for key, label in (("meshtastic_source", "Rádio Meshtastic"), ("meshcore_source", "Rádio MeshCore"),
                       ("mqtt_source", "Perfil MQTT")):
        out[key] = _source_id(out[key], label)
    if out["meshtastic_source"] and out["meshtastic_source"] == out["meshcore_source"]:
        raise ValueError("Escolha conexões diferentes para o rádio Meshtastic e o MeshCore")
    out["dedup_seconds"] = _int(out["dedup_seconds"], 0, 3600, "Deduplicação (segundos)")
    given = cfg.get("limits") or {}
    if not isinstance(given, dict) or set(given) - set(DEFAULT_LIMITS):
        raise ValueError("Limites da ponte inválidos")
    limits = {}
    for radio, defaults in DEFAULT_LIMITS.items():
        item = given.get(radio) or {}
        if not isinstance(item, dict) or set(item) - set(defaults):
            raise ValueError("Limites de %s inválidos" % radio)
        merged = {**defaults, **item}
        limits[radio] = {
            "max_per_minute": _int(merged["max_per_minute"], 1, 60, "Mensagens por minuto (%s)" % radio),
            "burst": _int(merged["burst"], 1, 20, "Rajada (%s)" % radio),
            "queue_size": _int(merged["queue_size"], 1, 200, "Fila (%s)" % radio),
            "max_bytes": _int(merged["max_bytes"], MIN_BYTES, MAX_BYTES, "Tamanho máximo em bytes (%s)" % radio),
        }
    out["limits"] = limits
    routes = out["routes"]
    if routes in (None, ""):
        routes = []
    if not isinstance(routes, list):
        raise ValueError("Rotas inválidas")
    out["routes"] = routes
    if routes or out["enabled"]:
        used = route_endpoints(routes)  # valida as rotas
        need = {"meshtastic": "meshtastic_source", "meshcore": "meshcore_source", "mqtt": "mqtt_source"}
        names = {"meshtastic": "um rádio Meshtastic", "meshcore": "um rádio MeshCore", "mqtt": "um perfil MQTT"}
        if out["enabled"]:
            for endpoint in sorted(used):
                if not out[need[endpoint]]:
                    raise ValueError("As rotas usam %s: escolha a conexão antes de ligar a ponte" % names[endpoint])
            if "mqtt" in used and not out["gateway_id"]:
                raise ValueError("Informe um gateway_id único para o enlace MQTT")
    return out


# --- decisão de repasse --------------------------------------------------------------
class BridgeCore:
    """Decide para onde vai cada mensagem e mantém os contadores."""

    def __init__(self, config, clock=time.monotonic):
        self.config = normalize_config(config)
        self.enabled = self.config["enabled"]
        self.table = build_routes(self.config["routes"]) if self.config["routes"] else {}
        self.dedup = Deduplicator(self.config["dedup_seconds"], clock)
        self.counters = {"relayed": 0, "rate_dropped": 0, "duplicates": 0, "errors": 0, "paused": 0}

    def route(self, endpoint, channel, msg: BridgeMessage, available=lambda endpoint: True):
        """Destinos ``[(conexão, canal)]`` de uma mensagem recebida em ``endpoint:canal``."""
        if not self.enabled:
            return []
        targets = list(self.table.get((endpoint, str(channel)), []))
        if endpoint == "mqtt" and not self.config["mqtt_to_same_network"]:
            targets = [t for t in targets if NETWORK_OF.get(t[0]) != msg.origin]
        if not targets:
            return []
        if self.dedup.seen((msg.origin, msg.sender, msg.text)):
            self.counters["duplicates"] += 1
            return []
        live = [t for t in targets if available(t[0])]
        self.counters["paused"] += len(targets) - len(live)
        return live

"""#220: ponte Meshtastic ⇄ MeshCore ligada aos rádios do SourceManager e ao MQTT.

O núcleo (rotas, formato, deduplicação, limite) fica em ``bridge``; aqui ficam
as threads de envio por rádio, o enlace MQTT e os contadores mostrados na tela.

- Rádios: usam as conexões que o Analyzer já mantém. Com a ponte ligada, o
  rádio Meshtastic e o MeshCore escolhidos ficam conectados ao mesmo tempo.
  Se um cair, as rotas para ele ficam pausadas e o que já estava na fila
  espera a conexão voltar (R11).
- MQTT: cliente próprio, com host/porta/usuário/senha/TLS do perfil marcado
  "usar para ponte (publicar)". Reconecta a cada 5 s e guarda até 200
  mensagens enquanto o broker estiver fora (R11).

O texto das mensagens não vai para o registro de eventos do banco nem para o
log do Python: o registro do §5 fica só na memória e aparece na aba Ponte.
"""
from __future__ import annotations

import logging
import socket
import threading
import time
import uuid
from collections import deque

from . import bridge as core
from .bridge import BridgeCore, BridgeMessage, Outbox
from .database import now_ms
from .net import ssl_context

LOG = logging.getLogger("pt2vhf.mesh.bridge")
RADIO_ENDPOINTS = ("meshtastic", "meshcore")


def suggested_gateway_id():
    """Padrão sugerido no §R10: nome da máquina + ``-analyzer``."""
    host = "".join(c for c in (socket.gethostname() or "pc").split(".")[0] if c.isalnum() or c in "-_")
    return (host or "pc")[:50].lower() + "-analyzer"


def _own_number(iface):
    info = getattr(iface, "myInfo", None)
    values = info if isinstance(info, dict) else {}
    for value in (values.get("my_node_num"), values.get("myNodeNum"), getattr(info, "my_node_num", None),
                  getattr(getattr(iface, "localNode", None), "nodeNum", None), getattr(iface, "myNodeNum", None)):
        try:
            if value:
                return int(value)
        except (TypeError, ValueError):
            continue
    return None


class MqttBridgeLink:
    """Enlace MQTT da ponte: ``<topic>/<canal>``, QoS 0, sem retain, JSON UTF-8 (§4.2)."""

    RECONNECT_S = 5
    QUEUE = core.MQTT_QUEUE

    def __init__(self, conf, topic, gateway_id, on_message, client_factory=None):
        conf = dict(conf or {})
        host = str(conf.get("host") or "").strip()
        if not host:
            raise ValueError("Perfil MQTT da ponte sem host")
        try:
            port = int(conf.get("port") or (8883 if conf.get("tls") else 1883))
        except (TypeError, ValueError):
            raise ValueError("Porta MQTT inválida") from None
        if not 1 <= port <= 65535:
            raise ValueError("Porta MQTT inválida")
        if not gateway_id:
            raise ValueError("Informe o gateway_id da ponte")
        self.host, self.port = host, port
        self.username = str(conf.get("username") or "") or None
        self.password = str(conf.get("password") or "") or None
        self.tls = bool(conf.get("tls"))
        self.topic = str(topic).rstrip("/")
        self.gateway_id = gateway_id
        self.on_message = on_message
        self._factory = client_factory
        self._lock = threading.RLock()
        self._queue = deque()
        self._stop = threading.Event()
        self._thread = None
        self._client = None
        self.connected = False
        self.state = "stopped"
        self.error = ""
        self.dropped = 0
        self.published = 0
        self.ignored = {"echo": 0, "malformed": 0, "origin": 0, "bridged": 0}

    # --- ciclo de vida ------------------------------------------------------------
    def start(self):
        self._stop.clear()
        self.state = "connecting"
        self._thread = threading.Thread(target=self._run, name="bridge-mqtt", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        client = self._client
        if client is not None:
            try:
                client.disconnect()
            except Exception:
                pass
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=8)
        self.connected = False
        self.state = "stopped"

    def _new_client(self):
        if self._factory:
            return self._factory()
        import paho.mqtt.client as mqtt
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                             client_id="%s-%s" % (self.gateway_id[:40], uuid.uuid4().hex[:6]))
        if self.username:
            client.username_pw_set(self.username, self.password)
        if self.tls:
            client.tls_set_context(ssl_context())  # #218: CAs também no .app do macOS
        client.reconnect_delay_set(self.RECONNECT_S, self.RECONNECT_S)
        return client

    def _run(self):
        # Qualquer falha (host ausente, recusa, erro inesperado) vira estado visível
        # e nova tentativa em 5 s, para a tarefa não morrer em silêncio (§6).
        while not self._stop.is_set():
            client = None
            try:
                client = self._new_client()
                client.on_connect = self._on_connect
                client.on_disconnect = self._on_disconnect
                client.on_message = self._on_message
                self._client = client
                self.state = "connecting"
                client.connect(self.host, self.port, keepalive=30)
                client.loop_forever(retry_first_connection=False)
            except Exception as exc:
                self.error = (str(exc) or type(exc).__name__)[:200]
                self.state = "error"
                LOG.warning("Ponte MQTT: %s; nova tentativa em %d s", type(exc).__name__, self.RECONNECT_S)
            finally:
                self.connected = False
                if client is not None:
                    try:
                        client.disconnect()
                    except Exception:
                        pass
            if self._stop.wait(self.RECONNECT_S):
                break

    # --- callbacks do paho (thread do cliente) ------------------------------------------
    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        failed = getattr(reason_code, "is_failure", None)
        if failed if failed is not None else int(reason_code or 0) != 0:
            self.state = "error"
            self.error = "Broker recusou a conexão: " + str(reason_code)
            return
        client.subscribe(self.topic + "/#", qos=0)
        with self._lock:
            self.connected = True
            self.state = "connected"
            self.error = ""
            self._flush(client)

    def _on_disconnect(self, client, userdata, flags=None, reason_code=None, properties=None):
        with self._lock:
            self.connected = False
            if not self._stop.is_set():
                self.state = "connecting"

    def _on_message(self, client, userdata, message):
        channel = core.channel_from_topic(self.topic, message.topic)
        if channel is None:
            return
        msg, reason = core.parse_mqtt_payload(message.payload, self.gateway_id)
        if msg is None:
            self.ignored[reason] = self.ignored.get(reason, 0) + 1
            return
        try:
            self.on_message(channel, msg)
        except Exception:
            LOG.exception("Ponte MQTT: falha ao tratar mensagem recebida")

    # --- envio --------------------------------------------------------------------
    def _publish_now(self, client, topic, payload):
        info = client.publish(topic, payload, qos=0, retain=False)
        return int(getattr(info, "rc", 0) or 0) == 0

    def _flush(self, client):
        """Caller holds self._lock."""
        while self._queue and self.connected:
            topic, payload = self._queue[0]
            if not self._publish_now(client, topic, payload):
                break
            self._queue.popleft()
            self.published += 1

    def publish(self, channel, msg: BridgeMessage) -> bool:
        topic = core.mqtt_topic(self.topic, channel)
        payload = core.encode_mqtt_payload(self.gateway_id, msg)
        with self._lock:
            client = self._client
            if self.connected and client is not None and not self._queue:
                try:
                    if self._publish_now(client, topic, payload):
                        self.published += 1
                        return True
                except Exception:
                    pass
            if len(self._queue) >= self.QUEUE:
                self.dropped += 1
                return False
            self._queue.append((topic, payload))
            if self.connected and client is not None:
                self._flush(client)
            return True

    def status(self):
        with self._lock:
            return {"state": self.state, "connected": self.connected, "error": self.error,
                    "queued": len(self._queue), "dropped": self.dropped, "published": self.published,
                    "ignored": dict(self.ignored), "host": self.host, "port": self.port, "topic": self.topic}


class BridgeService:
    LOG_LINES = 200

    def __init__(self, db, sources, link_factory=MqttBridgeLink, clock=time.monotonic):
        self.db = db
        self.sources = sources
        self.clock = clock
        self._link_factory = link_factory
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._stop = threading.Event()
        self._threads = []
        self.core = None
        self.config = core.normalize_config({})
        self.outboxes = {}
        self.link = None
        self.error = ""
        self.lines = deque(maxlen=self.LOG_LINES)
        self._was_live = {}
        sources.bridge = self

    # --- ciclo de vida ----------------------------------------------------------
    def start(self):
        try:
            self.apply(self.db.bridge_settings())
        except Exception as exc:
            self.error = str(exc)[:200]
            self.db.log("Ponte não iniciada: " + self.error, "error")

    def save(self, changes):
        before = self.sources.bridge_pair()
        cfg = self.db.set_bridge_settings(changes)
        self.apply(cfg)
        self._release_extra_radio(before)
        self.db.log("Ponte " + ("ligada" if cfg["enabled"] else "desligada") + " e configuração salva")
        return cfg

    def _release_extra_radio(self, before):
        """Ao desligar a ponte, volta a valer um rádio conectado por vez."""
        if not before or self.sources.bridge_pair():
            return
        active = self.sources.active_radio()
        for sid in before:
            if sid != active and self.sources._states.get(sid, {}).get("status") == "connected":
                try:
                    self.sources.restart(sid)
                except Exception:
                    pass

    def apply(self, cfg):
        cfg = core.normalize_config(cfg)
        self.stop()
        with self._lock:
            self._stop = threading.Event()
            self.config = cfg
            self.core = BridgeCore(cfg, self.clock)
            self.error = ""
            self.outboxes = {}
            self.link = None
            self._was_live = {}
            if not cfg["enabled"]:
                return
            used = core.route_endpoints(cfg["routes"])
            for endpoint in RADIO_ENDPOINTS:
                if endpoint in used:
                    lim = cfg["limits"][endpoint]
                    self.outboxes[endpoint] = Outbox(lim["max_per_minute"], lim["burst"], lim["queue_size"], self.clock)
            if "mqtt" in used:
                src = self.db.source(cfg["mqtt_source"])
                if not src or src["kind"] != "mqtt":
                    raise ValueError("Perfil MQTT da ponte não encontrado")
                self.link = self._link_factory(src["config"], cfg["mqtt_topic"], cfg["gateway_id"], self._from_mqtt)
        for endpoint in self.outboxes:
            t = threading.Thread(target=self._radio_worker, args=(endpoint, self._stop), daemon=True,
                                 name="bridge-" + endpoint)
            self._threads.append(t)
            t.start()
        if self.link is not None:
            self.link.start()
        self._note("Ponte ligada: " + "; ".join(self._describe_routes()))

    def stop(self):
        with self._lock:
            self._stop.set()
            self._cond.notify_all()
            threads, self._threads = self._threads, []
            link = self.link
        if link is not None:
            link.stop()
        for t in threads:
            if t is not threading.current_thread():
                t.join(timeout=5)

    close = stop

    def _describe_routes(self):
        out = []
        for route in self.config["routes"]:
            if isinstance(route, list):
                out.append(" ⇄ ".join(map(str, route)))
            else:
                src = route["from"] if isinstance(route["from"], list) else [route["from"]]
                dst = route["to"] if isinstance(route["to"], list) else [route["to"]]
                out.append(", ".join(map(str, src)) + " → " + ", ".join(map(str, dst)))
        return out

    # --- conexões ---------------------------------------------------------------
    def _source_of(self, endpoint):
        return self.config.get(endpoint + "_source")

    def _endpoint_of(self, source_id):
        for endpoint in RADIO_ENDPOINTS:
            if self.config.get(endpoint + "_source") == source_id:
                return endpoint
        return None

    def _radio(self, endpoint):
        sid = self._source_of(endpoint)
        if not sid:
            return None
        with self.sources._lock:
            iface = self.sources._interfaces.get(sid)
            live = self.sources._states.get(sid, {}).get("status") == "connected"
        return iface if live and iface is not None else None

    def _available(self, endpoint):
        if endpoint == "mqtt":
            return self.link is not None  # sem broker, guarda até 200 (R11)
        return endpoint in self.outboxes and self._radio(endpoint) is not None

    # --- recepção ------------------------------------------------------------------
    def observe(self, source_id, packet, interface):
        """Chamado pelo SourceManager a cada pacote de rádio (thread do rádio)."""
        bridge_core = self.core
        if bridge_core is None or not bridge_core.enabled:
            return
        endpoint = self._endpoint_of(source_id)
        if endpoint is None:
            return
        own = _own_number(interface)
        if endpoint == "meshtastic":
            if getattr(interface, "is_meshcore", False):
                return
            parsed = core.from_meshtastic(packet, own, getattr(interface, "nodesByNum", None) or {})
        else:
            if not getattr(interface, "is_meshcore", False):
                return
            parsed = core.from_meshcore(packet, own)
        if parsed:
            self._dispatch(endpoint, str(parsed[0]), parsed[1])

    def _from_mqtt(self, channel, msg):
        if self.core is not None and self.core.enabled:
            self._dispatch("mqtt", channel, msg)

    def _dispatch(self, endpoint, channel, msg):
        with self._lock:
            bridge_core = self.core
            if bridge_core is None:
                return
            targets = bridge_core.route(endpoint, channel, msg, self._available)
            if not targets:
                return
            self._note(core.log_line(endpoint, channel, targets, msg))
            for name, ch in targets:
                if name == "mqtt":
                    if self.link.publish(ch, msg):
                        bridge_core.counters["relayed"] += 1
                    else:
                        bridge_core.counters["rate_dropped"] += 1
                        self._note("MQTT: fila de 200 cheia, mensagem descartada", "drop")
                elif not self.outboxes[name].offer((ch, msg)):
                    bridge_core.counters["rate_dropped"] += 1
                    self._note("%s: fila cheia, mensagem descartada" % name, "drop")
            self._cond.notify_all()

    # --- envio por rádio -------------------------------------------------------------
    def _radio_worker(self, endpoint, stop):
        box = self.outboxes[endpoint]
        sid = self._source_of(endpoint)
        while not stop.is_set():
            with self._lock:
                if stop.is_set():
                    break
                iface = self._radio(endpoint)
                live = iface is not None
                if self._was_live.get(endpoint) is not None and self._was_live[endpoint] != live:
                    self._note("%s %s" % (endpoint, "voltou: rotas retomadas" if live else
                                          "fora do ar: rotas pausadas"), "info" if live else "error")
                self._was_live[endpoint] = live
                if not live:
                    self._cond.wait(1.0)  # pausado até o rádio voltar (R11)
                    continue
                item, wait = box.take()
                if item is None:
                    self._cond.wait(min(wait, 1.0) if wait else 1.0)
                    continue
            channel, msg = item
            self._send(endpoint, sid, iface, channel, msg)

    def _send(self, endpoint, sid, iface, channel, msg):
        text = core.format_text(msg, self.config["limits"][endpoint]["max_bytes"])
        try:
            data = iface.sendText(text, destinationId="^all", wantAck=False, channelIndex=int(channel))
        except Exception as exc:
            # R9: registra e segue com a fila, sem nova tentativa na v1.
            with self._lock:
                if self.core is not None:
                    self.core.counters["errors"] += 1
            self._note("%s:%s falha ao transmitir: %s" % (endpoint, channel, (str(exc) or type(exc).__name__)[:120]),
                       "error")
            self.db.log("Ponte: falha ao transmitir em %s (%s)" % (endpoint, type(exc).__name__), "error", sid)
            return False
        packet_id = str(data.get("id") if isinstance(data, dict) else getattr(data, "id", "") or "")
        stamp = now_ms()
        self.db.add_message({"source_id": sid, "packet_key": "bridge:%s:%s:%d:%s" % (sid, packet_id, stamp, uuid.uuid4().hex[:6]),
                             "packet_id": packet_id, "timestamp_ms": stamp, "from_node": _own_number(iface),
                             "to_node": core.BROADCAST, "channel": int(channel), "direction": "tx", "text": text,
                             "state": "bridged"})
        with self.sources._lock:
            state = self.sources._states.get(sid)
            if state is not None:
                state["tx_seq"] = state.get("tx_seq", 0) + 1
                state["last_tx_ms"] = stamp
        with self._lock:
            if self.core is not None:
                self.core.counters["relayed"] += 1
        return True

    # --- estado ------------------------------------------------------------------
    def _note(self, line, kind="relay"):
        self.lines.append({"ts": now_ms(), "kind": kind, "line": line})

    def status(self, log=False):
        with self._lock:
            counters = dict(self.core.counters) if self.core else {}
            queues = {k: len(v) for k, v in self.outboxes.items()}
            running = bool(self.core and self.core.enabled)
        link = self.link.status() if self.link is not None else None
        if link:
            queues["mqtt"] = link["queued"]
        radios = {}
        for endpoint in RADIO_ENDPOINTS:
            sid = self._source_of(endpoint)
            radios[endpoint] = {"source_id": sid, "connected": bool(sid) and self._radio(endpoint) is not None,
                                "used": endpoint in self.outboxes}
        out = {"enabled": self.config["enabled"], "running": running, "error": self.error,
               "gateway_id": self.config["gateway_id"], "counters": counters, "queues": queues,
               "mqtt": link, "radios": radios}
        if log:
            out["log"] = list(self.lines)[-100:][::-1]
            out["suggested_gateway_id"] = suggested_gateway_id()
            out["config"] = self.config
        return out

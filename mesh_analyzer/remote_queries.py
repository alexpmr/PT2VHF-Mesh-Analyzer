"""Bounded, observable Meshtastic node requests. RF receipt is not a response."""
from __future__ import annotations

import threading
import time
import uuid

from .transports import number, port_name

PORTS = {"nodeinfo": 4, "position": 3, "telemetry": 67, "traceroute": 70, "ping": 32, "history": 65}
QUERY_TIMEOUT_SECONDS = 30
SLOW_TIMEOUT_SECONDS = 60  # ping e histórico: o rádio ainda pode estar repetindo o pedido
HISTORY_MINUTES = 24 * 60
MESHCORE_TIMEOUT_SECONDS = 130  # o rádio MeshCore espera a resposta por conta própria; isto é só a garantia
UNKNOWN_SNR = -128  # quem repassou não informou o SNR
UNKNOWN_NODE = 0xFFFFFFFF

RESPONSE_PORTS = {4: "nodeinfo", 3: "position", 67: "telemetry", 70: "traceroute"}


def hop_chain(start, middle, end, raw_snr):
    """Trecho a trecho, de ``start`` a ``end``: cada nó com o SNR (dB) com que ouviu o anterior.

    O protocolo Meshtastic manda o SNR multiplicado por 4.
    """
    nodes = [start, *middle, end]
    complete = len(raw_snr) == len(nodes) - 1
    chain = []
    for index, node in enumerate(nodes):
        raw = raw_snr[index - 1] if complete and index else None
        chain.append({"node": None if node == UNKNOWN_NODE else node,
                      "snr_db": None if raw is None or raw == UNKNOWN_SNR else raw / 4})
    return chain


def meshcore_route(iface, target):
    """Ida e volta até um contato MeshCore, com o que o firmware oferece para o tipo dele."""
    own = iface.localNode.nodeNum
    if int(iface.contact(target).get("type") or 0) in (2, 3):
        # Repetidores e room servers respondem ao trace, com o SNR de cada trecho.
        data = iface.trace(target)
        steps = [{"node": None if not hop.get("hash") else hop.get("node_num"), "hash": hop.get("hash"),
                  "snr_db": hop.get("snr")} for hop in data["path"]]
        if steps and not steps[-1]["hash"]:
            steps[-1].update(node=own)
        turn = len(data["route"]) // 2
        if len(steps) <= turn:
            raise RuntimeError("A resposta da rota veio incompleta")
        steps[turn]["node"] = target
        return [{"node": own, "snr_db": None}, *steps[:turn + 1]], [{"node": target, "snr_db": None}, *steps[turn + 1:]]
    from .meshcore_driver import split_path
    data = iface.path_discovery(target)

    def chain(prefix, start, end):
        if data.get(prefix + "_path") is None:
            return []
        hops = split_path(data[prefix + "_path"], data.get(prefix + "_path_hash_len") or 1)
        return [{"node": start, "snr_db": None}, *({"node": iface.resolve(h), "hash": h, "snr_db": None} for h in hops),
                {"node": end, "snr_db": None}]
    return chain("out", own, target), chain("in", target, own)


class NodeQueries:
    def __init__(self, manager):
        self.manager = manager
        self.lock = threading.RLock()
        self.pending = {}
        self.last_sent = {}
        self.deadlines = {}
        self.started = {}
        self.interfaces = {}

    def capabilities(self, source_id):
        try:
            source_id = int(source_id)
        except (ValueError, TypeError):
            return {"ready": False, "reason": "Selecione um rádio"}
        src = self.manager.db.source(source_id)
        with self.manager._lock:
            iface = self.manager._interfaces.get(source_id)
        if not src or src.get("kind") == "mqtt":
            return {"ready": False, "reason": "MQTT somente recepção"}
        if iface is None:
            return {"ready": False, "reason": "Rádio desconectado"}
        if getattr(iface, "is_meshcore", False):
            return {"ready": True, "supported": ["telemetry", "traceroute", "ping"], "reason": ""}
        if not callable(getattr(iface, "sendData", None)):
            return {"ready": False, "reason": "SDK sem API sendData"}
        return {"ready": True, "supported": ["nodeinfo", "position", "telemetry", "ping", "history"] +
                (["traceroute"] if callable(getattr(iface, "sendTraceRoute", None)) else []),
                "reason": ""}

    def start(self, source_id, target, kind, channel=0):
        source_id = int(source_id)
        target = number(target)
        kind = str(kind).lower().strip()
        if target is None or not 0 < target < 0xffffffff:
            raise ValueError("Destino unicast inválido")
        try:
            channel = int(channel)
        except (ValueError, TypeError):
            raise ValueError("Canal inválido") from None
        if not 0 <= channel <= 7:
            raise ValueError("Canal inválido")
        caps = self.capabilities(source_id)
        if not caps["ready"]:
            raise ValueError(caps["reason"])
        if kind not in caps["supported"]:
            raise ValueError("Consulta não suportada nesta interface: " + kind)
        with self.manager._lock:
            iface = self.manager._interfaces.get(source_id)
            local = getattr(iface, "myInfo", None)
            ifaces = getattr(iface, "nodesByNum", {}) or {}
            own = number(local.get("my_node_num") if isinstance(local, dict)
                         else getattr(local, "my_node_num", None))
            if own == target:
                raise ValueError("Destino é o próprio rádio")
        now = time.monotonic()
        key = (source_id, target, kind)
        with self.lock:
            self._expire()
            for req in self.pending.values():
                if (req["source_id"], req["target"], req["kind"]) == key and req["state"] in ("sending", "awaiting_reply"):
                    raise ValueError("Já existe consulta deste tipo aguardando resposta")
            if now - self.last_sent.get(source_id, 0) < 3:
                raise ValueError("Aguarde 3 segundos entre consultas RF")
            rid = uuid.uuid4().hex
            row = {"request_id": rid, "source_id": source_id, "target": target,
                   "kind": kind, "state": "sending", "created_ms": int(time.time()*1000),
                   "deadline_ms": None, "packet_id": None,
                   "response": None, "error": None}
            self.pending[rid] = row
            self.interfaces[rid] = iface
            self.last_sent[source_id] = now
        if getattr(iface, "is_meshcore", False):
            return self._start_meshcore(rid, iface)
        try:
            dest = "!%08x" % target
            # Use protocol-defined protobuf request payloads. The SDK's
            # sendTraceRoute requires hopLimit and can block for a timeout, so
            # send RouteDiscovery directly through sendData instead.
            from meshtastic.protobuf import portnums_pb2, mesh_pb2, storeforward_pb2, telemetry_pb2
            if kind == "nodeinfo":
                payload = mesh_pb2.User()
            elif kind == "position":
                payload = mesh_pb2.Position()
            elif kind == "telemetry":
                payload = telemetry_pb2.Telemetry()
                payload.device_metrics.CopyFrom(telemetry_pb2.DeviceMetrics())
            elif kind == "traceroute":
                payload = mesh_pb2.RouteDiscovery()
            elif kind == "ping":
                # Quem responde é o firmware do destino, com a confirmação de recebimento.
                payload = b"ping"
            elif kind == "history":
                payload = storeforward_pb2.StoreAndForward()
                payload.rr = storeforward_pb2.StoreAndForward.CLIENT_HISTORY
                payload.history.window = HISTORY_MINUTES
            timeout = SLOW_TIMEOUT_SECONDS if kind in ("ping", "history") else QUERY_TIMEOUT_SECONDS
            began = time.monotonic()
            enum = portnums_pb2.PortNum.Value(port_name(PORTS[kind]))
            outgoing = iface.sendData(
                payload, destinationId=dest, portNum=enum,
                wantAck=kind == "ping", wantResponse=kind != "ping", channelIndex=channel)
            sent_monotonic = time.monotonic()
            sent_ms = int(time.time()*1000)
            packet_id = outgoing.get("id") if isinstance(outgoing, dict) else getattr(outgoing, "id", None)
            # Outbound requests are not delivered back through the RX callback.
            # Record separately with real local/destination IDs, never broadcast.
            local_num = own
            if local_num is None:
                with self.manager._lock:
                    info = getattr(iface, "myInfo", None)
                    local_num = number(info.get("my_node_num") or info.get("myNodeNum")) if isinstance(info, dict) else number(getattr(info, "my_node_num", None))
            if local_num is None:
                local_num = number(getattr(getattr(iface, "localNode", None), "nodeNum", None)
                                   or getattr(iface, "myNodeNum", None))
            if local_num is not None:
                stamp=int(time.time()*1000)
                self.manager.db.upsert_node(local_num,source_id,timestamp_ms=stamp)
            self.manager.db.add_packet({
                "source_id":source_id,
                "packet_id":str(packet_id or rid),
                "source_packet_key":f"tx:{source_id}:{rid}",
                "timestamp_ms":int(time.time()*1000),
                "from_node":local_num,"to_node":target,
                "port":port_name(PORTS[kind]),"channel":channel,
                "direction":"tx","via_mqtt":0,"encrypted":0,
                "text_preview":"Consulta RF solicitada: "+kind
            })
            with self.manager._lock:
                states=getattr(self.manager,"_states",None)
                current=states.get(source_id) if isinstance(states,dict) else None
                if current is not None:
                    current["tx_seq"]=current.get("tx_seq",0)+1
                    current["last_tx_ms"]=int(time.time()*1000)
            with self.lock:
                row["state"] = "awaiting_reply"
                row["packet_id"] = packet_id
                row["deadline_ms"] = sent_ms + timeout*1000
                self.deadlines[rid] = sent_monotonic + timeout
                self.started[rid] = began
            self.manager.db.log("Consulta RF %s enviada ao nó %s (%s)" % (kind, dest, rid[:10]),
                                source_id=source_id)
        except Exception as exc:
            with self.lock:
                row["state"] = "error"
                row["error"] = str(exc)[:160]
            raise ValueError("Falha na transmissão: "+str(exc)[:160]) from exc
        return dict(row)

    def _start_meshcore(self, rid, iface):
        """O driver MeshCore já espera a resposta; a consulta corre à parte para não prender a tela."""
        with self.lock:
            row = self.pending[rid]
            row["state"] = "awaiting_reply"
            row["deadline_ms"] = int(time.time() * 1000) + MESHCORE_TIMEOUT_SECONDS * 1000
            self.deadlines[rid] = time.monotonic() + MESHCORE_TIMEOUT_SECONDS
            self.started[rid] = time.monotonic()
            answer = dict(row)
        with self.manager._lock:
            current = self.manager._states.get(row["source_id"])
            if current is not None:
                current["tx_seq"] = current.get("tx_seq", 0) + 1
                current["last_tx_ms"] = int(time.time() * 1000)

        def work():
            changes = {"state": "replied"}
            try:
                if row["kind"] == "telemetry":
                    changes["response"] = {"lpp": iface.telemetry(row["target"])["lpp"]}
                else:
                    towards, back = meshcore_route(iface, row["target"])
                    changes["route_detail"] = {"towards": towards, "back": back}
            except Exception as exc:
                changes = {"state": "error", "error": str(exc)[:160] or type(exc).__name__}
            with self.lock:
                if row["state"] == "awaiting_reply":
                    row.update(changes, received_ms=int(time.time() * 1000),
                               elapsed_ms=round((time.monotonic() - self.started[rid]) * 1000))
        threading.Thread(target=work, name="meshcore-query", daemon=True).start()
        return answer

    def observe(self, source_id, packet):
        if not isinstance(packet, dict):
            return
        decoded = packet.get("decoded") or {}
        if not isinstance(decoded, dict):
            return
        if self._observe_service(source_id, packet, decoded):
            return
        kind = RESPONSE_PORTS.get(number(decoded.get("portnum")) or
                next((p for p, name in ((4,"NODEINFO_APP"),(3,"POSITION_APP"),(67,"TELEMETRY_APP"),(70,"TRACEROUTE_APP"))
                      if name == str(decoded.get("portnum"))), -1))
        if not kind:
            return
        sender = number(packet.get("from") or packet.get("fromId"))
        if sender is None:
            return
        request_id = number(decoded.get("requestId") or decoded.get("request_id"))
        now = int(time.time()*1000)
        with self.lock:
            self._expire()
            eligible = [r for r in self.pending.values()
                        if r["source_id"] == source_id and r["target"] == sender
                        and r["kind"] == kind and r["state"] == "awaiting_reply"]
            if not eligible:
                return
            # When request_id is echoed, enforce it. Otherwise attribute a single
            # matching reply conservatively and mark it as uncorrelated.
            candidates = [r for r in eligible if request_id and number(r["packet_id"]) == request_id]
            if request_id and not candidates:
                return
            if not candidates:
                # Packets without an echoed request ID may be periodic
                # broadcasts; do not present them as a confirmed reply.
                return
            row = candidates[0]
            row["state"] = "replied"
            row["received_ms"] = now
            row["correlation"] = "request_id" if candidates else "source_sender_port_time"
            row["response"] = {k: str(v)[:300] for k, v in decoded.items() if k != "payload"}
            if kind == "traceroute":
                # Keep the route evidence structured. A reply without route
                # arrays is NOT proof that the destination was heard directly.
                from .topology import decoded_traceroute
                parsed = decoded.get("traceroute") or decoded.get("routeDiscovery") or {}
                if not isinstance(parsed, dict):
                    parsed = {}
                evidence = decoded_traceroute(decoded) or {}
                # The SDK may expose nested dictionaries or only raw Protobuf.
                # RouteDiscovery's two ordered arrays are authoritative.
                parsed = {**parsed, **evidence}
                def ids(field, alternate):
                    raw = parsed.get(field, parsed.get(alternate, decoded.get(field, decoded.get(alternate, []))))
                    if isinstance(raw, (tuple, list)):
                        return [n for item in raw if (n := number(item)) is not None]
                    return []
                def metrics(field, alternate):
                    raw = parsed.get(field, parsed.get(alternate, decoded.get(field, decoded.get(alternate, []))))
                    if not isinstance(raw, (tuple, list)):
                        return []
                    return [float(item) for item in raw if isinstance(item, (int, float)) and not isinstance(item, bool)]
                row["route_detail"] = {
                    "route": ids("route", "routeTowards"),
                    "route_back": ids("routeBack", "route_back"),
                    "snr_towards_raw": metrics("snrTowards", "snr_towards"),
                    "snr_back_raw": metrics("snrBack", "snr_back"),
                    "has_intermediate_hops": bool(ids("route", "routeTowards") or ids("routeBack", "route_back")),
                    **self._chains(row, ids("route", "routeTowards"), metrics("snrTowards", "snr_towards"),
                                   ids("routeBack", "route_back"), metrics("snrBack", "snr_back")),
                    "status": "Rota com saltos informados" if ids("route", "routeTowards") or ids("routeBack", "route_back") else "Nenhum salto intermediário informado",
                }

    def _observe_service(self, source_id, packet, decoded):
        """Ping (a confirmação do destino) e histórico Store & Forward, que não respondem na própria porta."""
        port, sender = decoded.get("portnum"), number(packet.get("from") or packet.get("fromId"))
        if port in ("ROUTING_APP", 5):
            routing = decoded.get("routing")
            request = number(decoded.get("requestId") or decoded.get("request_id"))
            if not isinstance(routing, dict) or not request:
                return False
            reason = routing.get("errorReason", routing.get("error_reason", 0))
            with self.lock:
                self._expire()
                row = next((r for r in self.pending.values() if r["kind"] == "ping" and r["source_id"] == source_id
                            and r["state"] == "awaiting_reply" and number(r["packet_id"]) == request), None)
                if row is None:
                    return False
                if reason in (0, "NONE"):
                    if sender != row["target"]:
                        return True  # um vizinho repetiu; o destino ainda não confirmou
                    self._finish(row, "replied")
                else:
                    self._finish(row, "timeout" if reason in (5, "MAX_RETRANSMIT") else "error",
                                 "O nó não confirmou o recebimento." if reason in (5, "MAX_RETRANSMIT") else
                                 "O pedido foi recusado: " + str(reason))
            return True
        if port in ("STORE_FORWARD_APP", 65):
            from meshtastic.protobuf import storeforward_pb2
            data = storeforward_pb2.StoreAndForward()
            try:
                data.ParseFromString(bytes(decoded.get("payload") or b""))
            except Exception:
                return True
            kinds = storeforward_pb2.StoreAndForward.RequestResponse
            with self.lock:
                self._expire()
                row = next((r for r in self.pending.values() if r["kind"] == "history" and r["source_id"] == source_id
                            and r["target"] == sender and r["state"] == "awaiting_reply"), None)
                if row is not None and data.rr == kinds.ROUTER_HISTORY:
                    row["history_messages"] = int(data.history.history_messages)
                    self._finish(row, "replied")
                elif row is not None and data.rr in (kinds.ROUTER_BUSY, kinds.ROUTER_ERROR):
                    self._finish(row, "error", "O nó está ocupado. Tente daqui a alguns minutos." if data.rr == kinds.ROUTER_BUSY
                                 else "O nó recusou o pedido de mensagens guardadas.")
            return True
        return False

    def _finish(self, row, state, error=None):
        row.update(state=state, error=error, received_ms=int(time.time() * 1000),
                   elapsed_ms=round((time.monotonic() - self.started.get(row["request_id"], time.monotonic())) * 1000))

    def _chains(self, row, route, snr, route_back, snr_back):
        with self.manager._lock:
            iface = self.manager._interfaces.get(row["source_id"])
        own = self.manager._own_number(iface) if hasattr(self.manager, "_own_number") else None
        # Firmware antigo não informa a volta; sem nada dela, a volta é desconhecida, não direta.
        return {"towards": hop_chain(own, route, row["target"], snr),
                "back": hop_chain(row["target"], route_back, own, snr_back) if route_back or snr_back else []}

    def _expire(self):
        """Caller holds lock; deadlines cannot be extended by wall-clock changes."""
        now = time.monotonic()
        for rid, row in self.pending.items():
            if row["state"] != "awaiting_reply":
                continue
            if now >= self.deadlines.get(rid, float("inf")):
                row["state"] = "timeout"
                row["error"] = "Tempo de resposta excedido. Você pode tentar novamente."
            else:
                with self.manager._lock:
                    current = self.manager._interfaces.get(row["source_id"])
                if current is not self.interfaces.get(rid):
                    row["state"] = "disconnected"
                    row["error"] = "Rádio desconectado ou conexão substituída. Você pode tentar novamente."

    def status(self, target=None):
        target = number(target)
        with self.lock:
            self._expire()
            rows = [dict(r) for r in self.pending.values()
                    if target is None or r["target"] == target]
        return sorted(rows, key=lambda r: r["created_ms"], reverse=True)[:100]

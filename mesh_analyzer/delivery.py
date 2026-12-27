"""#238: por onde uma mensagem passou, só com o que o protocolo Meshtastic informa de fato.

Cada pacote traz o último retransmissor (``relayNode``: o último byte do número do nó, que pode
ser ambíguo) e os saltos usados (``hopStart - hopLimit``). O caminho completo só se conhece por
traceroute. Mensagem recebida: vale o próprio pacote. Mensagem enviada: vale o ACK que voltou
(``ROUTING_APP`` com ``requestId`` igual ao ``packet_id``), de preferência o do destinatário.
"""
from __future__ import annotations

import json

ACK_WINDOW_MS = 180_000
BROADCAST = 0xFFFFFFFF


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _raw(packet):
    try:
        raw = json.loads(packet["raw_json"] or "{}")
        return raw if isinstance(raw, dict) else {}
    except (TypeError, ValueError):
        return {}


def _request_id(packet):
    decoded = _raw(packet).get("decoded") or {}
    return _int(decoded.get("requestId", decoded.get("request_id"))) if isinstance(decoded, dict) else None


def resolve_relay(relay, sender, hops, nodes):
    """Resolve o byte ``relayNode`` para um nó conhecido.

    ``relay``: o byte do pacote (None ou 0 = firmware não informou); ``sender``: quem originou;
    ``hops``: saltos usados (None se desconhecido); ``nodes``: dicts com ``node_num`` e ``last_seen_ms``.
    Devolve None quando não há informação, ou
    ``{"node": int|None, "candidates": [int, ...], "ambiguous": bool}``.
    """
    relay = _int(relay)
    if not relay:
        return None
    relay &= 0xFF
    sender = _int(sender)
    # Recebida direto (0 saltos) e o byte é o do remetente: quem transmitiu foi ele mesmo.
    if hops == 0 and sender is not None and sender & 0xFF == relay:
        return {"node": sender, "candidates": [sender], "ambiguous": False}
    matches = sorted((n for n in nodes if (_int(n["node_num"]) or 0) & 0xFF == relay),
                     key=lambda n: -(_int(n["last_seen_ms"]) or 0))
    candidates = [int(n["node_num"]) for n in matches]
    # Com mais de um candidato, o ouvido mais recentemente é só o "provável"; a tela avisa.
    return {"node": candidates[0] if candidates else None, "candidates": candidates,
            "ambiguous": len(candidates) > 1}


def message_delivery(db, message_id):
    rows = db._rows("SELECT * FROM messages WHERE id=?", (int(message_id),))
    if not rows:
        raise LookupError("Mensagem não encontrada")
    m = rows[0]
    if m["direction"] == "rx":
        packets = db._rows("SELECT * FROM packets WHERE source_packet_key=?", (m["packet_key"],))
        basis, target = "rx", m["from_node"]
    else:
        # Uma mensagem reenviada tem um número de pacote por tentativa.
        sends = db._rows("SELECT packet_id,sent_ms FROM message_sends WHERE message_id=?", (m["id"],))
        wanted = {_int(m["packet_id"]), *(_int(s["packet_id"]) for s in sends)} - {None}
        last = max([m["timestamp_ms"], *(s["sent_ms"] for s in sends)])
        packets = [p for p in db._rows(
            "SELECT * FROM packets WHERE source_id=? AND port='ROUTING_APP' AND timestamp_ms BETWEEN ? AND ? "
            "ORDER BY timestamp_ms", (m["source_id"], m["timestamp_ms"] - 5000, last + ACK_WINDOW_MS))
            if _request_id(p) in wanted]
        # O ACK do destinatário vale mais que o ACK implícito do próprio rádio (retransmissão ouvida).
        packets.sort(key=lambda p: p["from_node"] != m["to_node"])
        basis, target = "ack", m["to_node"]
    out = {"success": True, "message_id": m["id"], "direction": m["direction"], "basis": None,
           "hops": None, "hop_start": None, "snr": None, "rssi": None, "via_mqtt": False, "relay": None,
           "traceroute_target": target if target not in (None, 0, BROADCAST) else None}
    if not packets:
        return out
    p = packets[0]
    start, limit = _int(p["hop_start"]), _int(p["hop_limit"])
    hops = start - limit if start is not None and limit is not None and start >= limit else None
    out.update(basis=basis, hops=hops, hop_start=start, snr=p["rx_snr"], rssi=p["rx_rssi"],
               via_mqtt=bool(p["via_mqtt"]), ack_from=p["from_node"] if basis == "ack" else None)
    relay = _int(_raw(p).get("relayNode", _raw(p).get("relay_node")))
    if relay is not None and not p["via_mqtt"]:
        nodes = db._rows("SELECT node_num,long_name,short_name,node_id,last_seen_ms FROM nodes")
        resolved = resolve_relay(relay & 0xFF, p["from_node"], hops, nodes)
        if resolved is not None:
            names = {int(n["node_num"]): n["long_name"] or n["short_name"] or n["node_id"] for n in nodes}
            resolved = dict(resolved, byte=relay & 0xFF,
                            names={str(c): names.get(c, "!%08x" % c) for c in resolved["candidates"]})
        out["relay"] = resolved
    return out

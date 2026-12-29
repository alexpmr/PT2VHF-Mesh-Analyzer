"""#238: por onde uma mensagem passou, só com o que o protocolo Meshtastic informa de fato.

Cada pacote traz o último retransmissor (``relayNode``: o último byte do número do nó, que pode
ser ambíguo) e os saltos usados (``hopStart - hopLimit``). O caminho completo só se conhece por
traceroute. Mensagem recebida: vale o próprio pacote. Mensagem enviada: vale o ACK que voltou
(``ROUTING_APP`` com ``requestId`` igual ao ``packet_id``), de preferência o do destinatário.
"""
from __future__ import annotations

import json

from .database import now_ms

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


TRAIL_AGE_MS = 180000


def add_trails(db, rows, now=None):
    """Por onde cada pacote recente comprovadamente passou, em sequências de nós (None = nó desconhecido), para o mapa.

    Direto: do remetente ao rádio que ouviu. Com saltos: só o último trecho, e só quando um único nó conhecido
    combina com o byte do retransmissor. Resposta de traceroute e inundação MeshCore: todos os saltos que elas contam.
    Pela internet não há trecho nenhum.
    """
    since = (now or now_ms()) - TRAIL_AGE_MS
    recent = [r for r in rows if r["timestamp_ms"] >= since and r["direction"] == "rx" and not r["via_mqtt"]]
    if not recent:
        return
    own = {s["id"]: _int(s["config"].get("node_num")) for s in db.sources(public=False)}
    nodes = db._rows("SELECT node_num,last_seen_ms FROM nodes")
    for r in recent:
        mine, sender = own.get(r["source_id"]), r["from_node"]
        if mine is None or sender == mine:
            continue
        raw = _raw(r)
        hops = r["hop_start"] - r["hop_limit"] if r["hop_start"] is not None and r["hop_limit"] is not None else None
        trails = []
        if isinstance(raw.get("meshcoreHops"), list):
            trails = [[sender, *raw["meshcoreHops"], mine]]
        elif r["port"] == "TRACEROUTE_APP":
            trails = _traceroute_trails(raw, sender, r["to_node"])
        if not trails and hops == 0 and sender is not None:
            trails = [[sender, mine]]
        if not trails:
            found = resolve_relay((_int(raw.get("relayNode", raw.get("relay_node"))) or 0) & 0xFF, sender, hops,
                                  [n for n in nodes if n["node_num"] not in (mine, sender)])
            if found and found["node"] is not None and not found["ambiguous"]:
                trails = [[found["node"], mine]]
        if any(a is not None and b is not None for t in trails for a, b in zip(t, t[1:])):
            r["trails"] = trails


def _traceroute_trails(raw, remote, requester):
    from .topology import decoded_traceroute
    decoded = raw.get("decoded")
    found = decoded_traceroute(decoded) if isinstance(decoded, dict) and (
        decoded.get("requestId") or decoded.get("request_id")) else None
    if not found:
        return []
    known = lambda hops: [n if n not in (None, 0xFFFFFFFF) else None for n in map(_int, hops)]
    out = [[requester, *known(found.get("route") or []), remote]] if found.get("route") else []
    if found.get("route_back"):
        out.append([remote, *known(found["route_back"]), requester])
    return out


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

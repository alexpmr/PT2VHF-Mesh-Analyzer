"""Reações às mensagens, nas duas redes.

Meshtastic: a reação é um TEXT_MESSAGE com ``emoji`` diferente de zero e ``replyId`` igual ao número
do pacote reagido; o texto é o emoji.

MeshCore: não há campo próprio no protocolo. Vale o formato aberto do MeshCore One
(https://github.com/Avi0n/MeshCoreOne/blob/main/docs/Reactions.md), também usado pelo Mesh Analyzer
para Android: uma mensagem comum com o emoji, uma quebra de linha e o código da mensagem reagida. Num
canal o emoji vem depois de ``@[nome do autor]``; num room server, de ``@[início da chave do autor]``.

A reação fica numa tabela própria: não é conversa, não gera alerta nem resposta automática.
"""
from __future__ import annotations

import hashlib
import re

from .database import now_ms

BROADCAST = 0xFFFFFFFF
CROCKFORD = "0123456789abcdefghjkmnpqrstvwxyz"
LOOK_BACK = 1000  # mensagens da conversa procuradas para achar a reagida
KINDS = ("dm", "channel", "room")

_PICTO = ("[\u00a9\u00ae\u203c\u2049\u2122\u2139\u2194-\u21aa\u231a-\u23ff\u24c2\u25aa-\u25fe\u2600-\u27bf"
          "\u2934\u2935\u2b05-\u2b55\u3030\u303d\u3297\u3299\U0001f000-\U0001f1e5\U0001f200-\U0001faff]")
_ONE = _PICTO + "\ufe0f?[\U0001f3fb-\U0001f3ff]?[\U000e0020-\U000e007f]*"
EMOJI_RE = re.compile("(?:[\U0001f1e6-\U0001f1ff]{2}|[0-9#*]\ufe0f?\u20e3|" + _ONE + "(?:\u200d" + _ONE + ")*)")
_HASH = "([0-9a-zA-Z]{8})"
# Room e canal: "@[autor]emoji"; a ordem antiga, "emoji@[autor]", ainda é aceita na leitura.
_NAMED_RE = re.compile(r"@\[(.*)\]([^\]\n]+)\n" + _HASH, re.S)
_NAMED_OLD_RE = re.compile(r"([^@\n]+)@\[(.*)\]\n" + _HASH, re.S)
_PLAIN_RE = re.compile(r"([^\n]+)\n" + _HASH)


def is_emoji(text):
    """Um único emoji, como o que as reações das duas redes carregam."""
    return isinstance(text, str) and EMOJI_RE.fullmatch(text) is not None


def message_hash(text, timestamp=None):
    """Código da mensagem reagida; ``timestamp`` é o horário do remetente (None = post de room server)."""
    body = str(text).encode("utf-8")
    data = b"\x01" + body if timestamp is None else body + (int(timestamp) & 0xFFFFFFFF).to_bytes(4, "little")
    value = int.from_bytes(hashlib.sha256(data).digest()[:5], "big")
    return "".join(CROCKFORD[(value >> shift) & 31] for shift in range(35, -1, -5))


def encode_meshcore(kind, emoji, text, timestamp=None, author=""):
    """Texto a transmitir. ``author``: nome (canal) ou número do nó (room)."""
    code = message_hash(text, None if kind == "room" else timestamp)
    if kind == "dm":
        return "%s\n%s" % (emoji, code)
    who = "%08X" % int(author) if kind == "room" else str(author)
    return "@[%s]%s\n%s" % (who, emoji, code)


def parse_meshcore(text, kind):
    """``{"emoji","hash","author"}`` quando o texto tem a forma de uma reação; senão None."""
    text = str(text or "")
    author = None
    if kind == "dm":
        match = _PLAIN_RE.fullmatch(text)
        if not match:
            return None
        emoji, code = match.groups()
    else:
        match = _NAMED_RE.fullmatch(text)
        if match:
            author, emoji, code = match.groups()
        else:
            match = _NAMED_OLD_RE.fullmatch(text)
            if not match:
                return None
            emoji, author, code = match.groups()
    code = code.lower().replace("o", "0").replace("i", "1").replace("l", "1")
    if not is_emoji(emoji) or any(c not in CROCKFORD for c in code):
        return None
    return {"emoji": emoji, "hash": code, "author": author}


def looks_like_reaction(packet):
    """Reação de qualquer das redes, pela forma do pacote. A ponte não as repassa: o código do
    MeshCore e o ``replyId`` do Meshtastic só fazem sentido na própria rede."""
    decoded = packet.get("decoded") if isinstance(packet, dict) else None
    if not isinstance(decoded, dict) or decoded.get("portnum") not in ("TEXT_MESSAGE_APP", 1):
        return False
    kind = packet.get("meshcore_kind")
    if kind:
        return parse_meshcore(decoded.get("text"), kind) is not None
    return bool(decoded.get("emoji")) and bool(decoded.get("replyId") or decoded.get("reply_id"))


class Reactions:
    def __init__(self, db):
        self.db = db

    def add(self, source_id, message_id, from_node, emoji, direction="rx", timestamp_ms=None):
        """Grava uma reação; False quando a mesma pessoa já tinha reagido com o mesmo emoji."""
        with self.db._lock, self.db._db:
            cursor = self.db._db.execute(
                "INSERT OR IGNORE INTO message_reactions(message_id,source_id,from_node,emoji,direction,timestamp_ms) "
                "VALUES(?,?,?,?,?,?)",
                (int(message_id), int(source_id), int(from_node or 0), emoji, direction, int(timestamp_ms or now_ms())))
            return cursor.rowcount == 1

    def by_packet(self, source_id, packet_id):
        """Mensagem de um número de pacote Meshtastic, recebida ou enviada (em qualquer das tentativas)."""
        rows = self.db._rows(
            "SELECT id FROM messages WHERE source_id=? AND packet_id=? ORDER BY timestamp_ms DESC LIMIT 1",
            (int(source_id), str(packet_id)))
        if not rows:
            rows = self.db._rows("SELECT message_id AS id FROM message_sends WHERE source_id=? AND packet_id=? "
                                 "ORDER BY sent_ms DESC LIMIT 1", (int(source_id), str(packet_id)))
        return rows[0]["id"] if rows else None

    def by_hash(self, source_id, kind, code, peer=None, channel=0):
        """Mensagem MeshCore de uma conversa cujo código é ``code``."""
        if kind == "channel":
            where, args = "(to_node IS NULL OR to_node=4294967295) AND channel=?", [int(channel)]
        else:
            where = ("((direction='rx' AND from_node=? AND to_node IS NOT NULL AND to_node<>4294967295) "
                     "OR (direction='tx' AND to_node=?))")
            args = [peer, peer]
        rows = self.db._rows("SELECT id,text,wire_ts,radio_time_ms FROM messages WHERE source_id=? AND " + where +
                             " ORDER BY timestamp_ms DESC,id DESC LIMIT ?", (int(source_id), *args, LOOK_BACK))
        for row in rows:
            if kind == "room":
                if message_hash(row["text"]) == code:
                    return row["id"]
                continue
            stamp = wire_time(row)
            if stamp and message_hash(row["text"], stamp) == code:
                return row["id"]
        return None

    def ingest(self, source_id, packet, from_node, text, timestamp_ms):
        """True quando o pacote de texto era uma reação a uma mensagem conhecida.

        Sem achar a mensagem, a reação segue como mensagem comum: nada do que chegou se perde.
        """
        decoded = packet.get("decoded") or {}
        kind = packet.get("meshcore_kind")
        if kind:
            parsed = parse_meshcore(text, kind)
            if not parsed:
                return False
            target = self.by_hash(source_id, kind, parsed["hash"], from_node, packet.get("channel") or 0)
            emoji, author = parsed["emoji"], packet.get("meshcore_author") or from_node
        else:
            if not looks_like_reaction(packet):
                return False
            target = self.by_packet(source_id, decoded.get("replyId") or decoded.get("reply_id"))
            emoji, author = text.strip(), from_node
            if not emoji or len(emoji) > 32:
                return False
        if target is None:
            return False
        self.add(source_id, target, author, emoji, "rx", timestamp_ms)
        return True


def wire_time(row):
    """Horário do remetente em segundos, como foi transmitido."""
    if row.get("wire_ts"):
        return int(row["wire_ts"])
    return int(row["radio_time_ms"]) // 1000 if row.get("radio_time_ms") else None


def attach(db, rows):
    """Acrescenta ``reactions`` a cada mensagem: emoji, quem reagiu e se foi este rádio."""
    ids = [int(r["id"]) for r in rows]
    found = {}
    for start in range(0, len(ids), 500):
        part = ids[start:start + 500]
        for r in db._rows("SELECT message_id,emoji,from_node,direction FROM message_reactions WHERE message_id IN ("
                          + ",".join("?" * len(part)) + ") ORDER BY timestamp_ms,id", tuple(part)):
            group = found.setdefault(r["message_id"], {}).setdefault(
                r["emoji"], {"emoji": r["emoji"], "count": 0, "nodes": [], "own": False})
            group["count"] += 1
            group["nodes"].append(r["from_node"])
            group["own"] = group["own"] or r["direction"] == "tx"
    for row in rows:
        row["reactions"] = list(found.get(row["id"], {}).values())
    return rows

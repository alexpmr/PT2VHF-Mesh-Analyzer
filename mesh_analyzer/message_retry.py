"""Guarda e insiste nas mensagens que ainda não saíram ou não chegaram, como o Mesh Analyzer para Android.

A mensagem é gravada antes de ir ao rádio. Sem rádio, ela espera (``waiting_radio``), mesmo com o aplicativo
fechado e aberto de novo, e sai quando o rádio daquela conversa conecta: uma por vez, na ordem em que foi
escrita, nunca por outro rádio.

Sem confirmação do destinatário, a mensagem particular vai de novo em 2 minutos e depois em intervalos cada
vez maiores, ou assim que o nó é ouvido pelo rádio: até 8 envios. Num canal Meshtastic a confirmação é ouvir
alguém repetir; sem isso são até 9 envios, com o mesmo número de pacote, que quem já recebeu ignora. Num canal
MeshCore não há confirmação nenhuma e a mensagem vai uma vez. Nada continua depois de 72 horas de escrita.
Mensagens automáticas e da ponte são enviadas uma vez só.

No MeshCore o reenvio usa o mesmo horário e o número da tentativa, e quem já recebeu não vê de novo.
No Meshtastic cada envio particular é um pacote novo: se só a confirmação se perdeu, a mensagem pode se repetir.
"""
from __future__ import annotations

import logging
import threading

from .database import now_ms
from .meshcore_driver import UnknownContact

LOG = logging.getLogger(__name__)
MINUTE = 60_000
WAITS_MS = tuple(m * MINUTE for m in (2, 5, 15, 45, 120, 240, 480))
CHANNEL_WAITS_MS = tuple(m * MINUTE for m in (2, 5, 15, 30, 60, 60, 90, 90))
MAX_TRIES = len(WAITS_MS) + 1
MAX_CHANNEL_TRIES = len(CHANNEL_WAITS_MS) + 1
KEEP_MS = 72 * 60 * MINUTE
PIECE_GAP_MS = 5000
BUSY_CHANNEL_PERCENT = 25
BUSY_NEWS_MS = 15 * MINUTE
RADIO_REFUSED_MS = MINUTE
BROADCAST = 0xFFFFFFFF
# O rádio avisou que não transmitiu (limite de tempo no ar, sem interface): vale também para canais.
NOT_TRANSMITTED = {"DUTY_CYCLE_LIMIT", 9, "NO_INTERFACE", 4, "RATE_LIMIT_EXCEEDED", 38}
# Repetir não adianta: grande demais, sem canal, pedido inválido ou não autorizado.
HOPELESS = {"TOO_LARGE", 7, "NO_CHANNEL", 6, "BAD_REQUEST", 32, "NOT_AUTHORIZED", 33}


def is_private(row):
    return row["to_node"] not in (None, 0, BROADCAST)


def conversation(row):
    return row["source_id"], row["to_node"] if is_private(row) else None, row["channel"]


def max_tries(private=True):
    return MAX_TRIES if private else MAX_CHANNEL_TRIES


def resend_after(tries, private=True):
    """Quanto esperar depois do envio de número ``tries`` (o primeiro é 1)."""
    waits = WAITS_MS if private else CHANNEL_WAITS_MS
    return waits[min(max(int(tries), 1), len(waits)) - 1]


class MessageRetry:
    def __init__(self, db, sources, interval=10):
        self.db = db
        self.sources = sources
        self.interval = interval
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self._soon = False  # há outra mensagem para sair em seguida
        self._awaited = {}  # (fonte, nó) com mensagem esperando; evita consultar o banco a cada pacote

    def enabled(self):
        return self.db.system_settings()["message_retry"]

    def next_try(self, row, reason=None, now=None):
        """Quando enviar de novo uma mensagem sem confirmação; None = desistir."""
        now = now or now_ms()
        tries = int(row["tries"] or 0)
        private = is_private(row)
        if not tries or tries >= max_tries(private) or reason in HOPELESS or not self.enabled():
            return None
        # wire_ts só existe no MeshCore, onde ninguém confirma mensagem de canal.
        if not private and row["wire_ts"] is not None and reason not in NOT_TRANSMITTED:
            return None
        following = max(now, int(row["tried_ms"] or row["timestamp_ms"]) + resend_after(tries, private))
        return following if following <= int(row["timestamp_ms"]) + KEEP_MS else None

    def heard(self, source_id, node_num):
        """O nó foi ouvido por rádio: o que espera por ele vai agora."""
        if (source_id, node_num) not in self._awaited:
            return
        with self.db._lock, self.db._db:
            self.db._db.execute("""UPDATE messages SET next_try_ms=? WHERE source_id=? AND to_node=? AND direction='tx'
                AND state IN ('queued','mesh_propagated') AND next_try_ms>?""",
                                (now_ms(), source_id, node_num, now_ms()))
        self._wake.set()

    def stop_message(self, message_id):
        """O usuário não quer mais que a mensagem seja reenviada."""
        row = self._waiting(message_id)
        with self.db._lock, self.db._db:
            self.db._db.execute("""UPDATE messages SET tries=0,next_try_ms=NULL,
                state=CASE WHEN state IN ('queued','waiting_radio') THEN 'failed' ELSE state END WHERE id=?""", (row["id"],))
        return {"success": True}

    def send_now(self, message_id):
        row = self._waiting(message_id)
        with self.db._lock, self.db._db:
            self.db._db.execute("UPDATE messages SET next_try_ms=? WHERE id=?", (now_ms(), row["id"]))
        self._wake.set()
        return {"success": True}

    def _waiting(self, message_id):
        rows = self.db._rows("SELECT * FROM messages WHERE id=? AND direction='tx' AND next_try_ms IS NOT NULL",
                             (int(message_id),))
        if not rows:
            raise ValueError("Esta mensagem não está esperando novo envio")
        return rows[0]

    def _give_up(self, now):
        """Fim do prazo, ou opção desligada: para de esperar. O primeiro envio não depende da opção."""
        where, args = " AND (timestamp_ms<? OR state<>'waiting_radio')", (now - KEEP_MS,)
        if self.enabled():
            where = " AND timestamp_ms<?"
        with self.db._lock, self.db._db:
            self.db._db.execute("""UPDATE messages SET next_try_ms=NULL,
                state=CASE WHEN state IN ('queued','waiting_radio') THEN 'failed' ELSE state END
                WHERE direction='tx' AND next_try_ms IS NOT NULL""" + where, args)

    @staticmethod
    def _source_for(row, states):
        """A conexão que leva ao rádio desta conversa, mesmo que ele agora esteja por outro meio (USB, Bluetooth)."""
        ready = {int(sid): s.get("local_node_num") for sid, s in states.items()
                 if s.get("status") == "connected" and s.get("tx_capable")}
        own, source = row["from_node"], row["source_id"]
        if own is None or (source in ready and ready[source] in (None, own)):
            return source if source in ready else None
        return next((sid for sid, num in ready.items() if num == own), None)

    def _busy(self, source_id, own, now):
        rows = self.db._rows("""SELECT channel_util FROM rf_samples WHERE source_id=? AND node_num=? AND timestamp_ms>=?
            AND channel_util IS NOT NULL ORDER BY timestamp_ms DESC LIMIT 1""", (source_id, own, now - BUSY_NEWS_MS))
        return bool(rows) and rows[0]["channel_util"] >= BUSY_CHANNEL_PERCENT

    def tick(self, now=None):
        """Reenvia no máximo uma mensagem por rádio, a mais antiga que já venceu."""
        with self._lock:
            now = now or now_ms()
            self.sources.message_receipts.expire(now)
            self._give_up(now)
            waiting = self.db._rows("""SELECT * FROM messages WHERE direction='tx' AND next_try_ms IS NOT NULL
                AND state IN ('queued','mesh_propagated','waiting_radio') ORDER BY timestamp_ms,id""")
            self._awaited = {(r["source_id"], r["to_node"]): True for r in waiting}
            states = self.sources.snapshot()
            sent, used, held = 0, set(), set()
            self._soon = False
            for row in waiting:
                first = row["state"] == "waiting_radio"
                if first and conversation(row) in held:
                    continue  # na ordem em que foram escritas
                source = self._source_for(row, states)
                if source is None or source in used or row["next_try_ms"] > now:
                    self._soon |= source is not None and row["next_try_ms"] <= now + PIECE_GAP_MS
                    if first:
                        held.add(conversation(row))
                    continue
                used.add(source)
                if not first and self._busy(source, states[str(source)].get("local_node_num"), now):
                    continue
                if source != row["source_id"]:
                    with self.db._lock, self.db._db:
                        self.db._db.execute("UPDATE messages SET source_id=? WHERE id=?", (source, row["id"]))
                    row["source_id"] = source
                sent += self._resend(row, now)
            return sent

    def wake(self):
        """Há mensagem nova para sair, ou um rádio acabou de conectar."""
        self._wake.set()

    def _resend(self, row, now):
        try:
            self.sources.resend(row)
        except UnknownContact as exc:
            with self.db._lock, self.db._db:
                self.db._db.execute("UPDATE messages SET next_try_ms=NULL,state='failed' WHERE id=?", (row["id"],))
            self.db.log(str(exc), "warning", row["source_id"])
            return 0
        except Exception as exc:
            # O rádio recusou ou caiu: não conta como envio.
            with self.db._lock, self.db._db:
                self.db._db.execute("UPDATE messages SET next_try_ms=? WHERE id=? AND next_try_ms IS NOT NULL",
                                    (now + RADIO_REFUSED_MS, row["id"]))
            self.db.log("Envio não saiu, vai de novo: " + type(exc).__name__, "warning", row["source_id"])
            return 0
        return 1

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="message-retry", daemon=True)
            self._thread.start()

    def close(self):
        self._stop.set()
        self._wake.set()

    def _loop(self):
        while True:
            self._wake.wait(PIECE_GAP_MS / 1000 if self._soon else self.interval)
            self._wake.clear()
            if self._stop.is_set():
                return
            try:
                self.tick()
            except Exception:
                LOG.exception("Falha nas novas tentativas de mensagens")

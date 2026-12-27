"""Insiste nas mensagens particulares que não chegaram, como o Mesh Analyzer para Android.

Sem confirmação do destinatário, a mensagem vai de novo em 2 minutos e depois em intervalos cada vez
maiores, ou assim que o nó é ouvido pelo rádio: até 8 envios em 24 horas. Num canal ninguém confirma,
então só volta a ser enviada, por até 2 horas, a mensagem que o próprio rádio disse não ter
transmitido. Mensagens automáticas e da ponte são enviadas uma vez só.

No MeshCore o reenvio usa o mesmo horário e o número da tentativa, e quem já recebeu não vê de novo.
No Meshtastic cada envio é um pacote novo: se só a confirmação se perdeu, a mensagem pode se repetir.
"""
from __future__ import annotations

import logging
import threading

from .database import now_ms

LOG = logging.getLogger(__name__)
MINUTE = 60_000
WAITS_MS = tuple(m * MINUTE for m in (2, 5, 15, 45, 120, 240, 480))
MAX_TRIES = len(WAITS_MS) + 1
KEEP_PRIVATE_MS = 24 * 60 * MINUTE
KEEP_CHANNEL_MS = 2 * 60 * MINUTE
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


def resend_after(tries):
    """Quanto esperar depois do envio de número ``tries`` (o primeiro é 1)."""
    return WAITS_MS[min(max(int(tries), 1), len(WAITS_MS)) - 1]


class MessageRetry:
    def __init__(self, db, sources, interval=10):
        self.db = db
        self.sources = sources
        self.interval = interval
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self._awaited = {}  # (fonte, nó) com mensagem esperando; evita consultar o banco a cada pacote

    def enabled(self):
        return self.db.system_settings()["message_retry"]

    def next_try(self, row, reason=None, now=None):
        """Quando enviar de novo uma mensagem sem confirmação; None = desistir."""
        now = now or now_ms()
        tries = int(row["tries"] or 0)
        if not tries or tries >= MAX_TRIES or reason in HOPELESS or not self.enabled():
            return None
        private = is_private(row)
        if not private and reason not in NOT_TRANSMITTED:
            return None
        following = max(now, int(row["tried_ms"] or row["timestamp_ms"]) + resend_after(tries))
        limit = int(row["timestamp_ms"]) + (KEEP_PRIVATE_MS if private else KEEP_CHANNEL_MS)
        return following if following <= limit else None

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
                state=CASE state WHEN 'queued' THEN 'failed' ELSE state END WHERE id=?""", (row["id"],))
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
        """Fim do prazo, ou opção desligada: para de esperar."""
        where, args = "", ()
        if self.enabled():
            where = (" AND timestamp_ms < ? - CASE WHEN to_node IS NULL OR to_node IN (0,4294967295) THEN ? ELSE ? END")
            args = (now, KEEP_CHANNEL_MS, KEEP_PRIVATE_MS)
        with self.db._lock, self.db._db:
            self.db._db.execute("""UPDATE messages SET next_try_ms=NULL,
                state=CASE state WHEN 'queued' THEN 'failed' ELSE state END
                WHERE direction='tx' AND next_try_ms IS NOT NULL""" + where, args)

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
                AND state IN ('queued','mesh_propagated') ORDER BY timestamp_ms,id""")
            self._awaited = {(r["source_id"], r["to_node"]): True for r in waiting}
            sent, used = 0, set()
            for row in waiting:
                source = row["source_id"]
                if source in used or row["next_try_ms"] > now:
                    continue
                state = self.sources.snapshot().get(str(source), {})
                if state.get("status") != "connected" or not state.get("tx_capable"):
                    continue
                used.add(source)
                if self._busy(source, state.get("local_node_num"), now):
                    continue
                sent += self._resend(row, now)
            return sent

    def _resend(self, row, now):
        try:
            self.sources.resend(row)
        except Exception as exc:
            # O rádio recusou ou caiu: não conta como envio.
            with self.db._lock, self.db._db:
                self.db._db.execute("UPDATE messages SET next_try_ms=? WHERE id=? AND next_try_ms IS NOT NULL",
                                    (now + RADIO_REFUSED_MS, row["id"]))
            self.db.log("Novo envio não saiu: " + type(exc).__name__, "warning", row["source_id"])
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
            self._wake.wait(self.interval)
            self._wake.clear()
            if self._stop.is_set():
                return
            try:
                self.tick()
            except Exception:
                LOG.exception("Falha nas novas tentativas de mensagens")

"""Correlate radio routing ACK/NAK with persisted TX; never infer human reading."""
from .database import now_ms
from .transports import number

ACK_WINDOW_MS=180000


class MessageReceipts:
    def __init__(self, db):
        self.db=db
        self.retry=None  # MessageRetry, quando o serviço de novas tentativas existe

    def _next_try(self, row, reason=None, now=None):
        return self.retry.next_try(row,reason,now) if self.retry is not None else None

    def observe(self, source_id, packet):
        if not isinstance(packet,dict) or packet.get('viaMqtt') or packet.get('via_mqtt'):
            return
        decoded=packet.get('decoded') or {}
        if not isinstance(decoded,dict) or decoded.get('portnum') not in (5,'ROUTING_APP'):
            return
        routing=decoded.get('routing')
        request=number(decoded.get('requestId',decoded.get('request_id')))
        sender=number(packet.get('from',packet.get('fromId')))
        if not isinstance(routing,dict) or not request or not sender:
            return
        reason=routing.get('errorReason',routing.get('error_reason',0))
        with self.db._lock,self.db._db:
            # Cada tentativa tem o seu número de pacote; a confirmação de qualquer uma vale.
            row=self.db._db.execute("""SELECT m.* FROM message_sends s JOIN messages m ON m.id=s.message_id
                WHERE s.source_id=? AND s.packet_id=? AND s.sent_ms>=? AND m.direction='tx'
                ORDER BY s.sent_ms DESC LIMIT 1""",
                (source_id,str(request),now_ms()-ACK_WINDOW_MS)).fetchone()
            if row is None or row['state']=='delivered':return
            own=row['from_node']; target=row['to_node']
            private=target not in (None,0xffffffff)
            if sender!=own and sender!=target and private:
                return
            following=None
            if reason not in (0,'NONE'):
                # Only the local radio or intended recipient can reject TX, and only its last attempt counts.
                if sender!=own and sender!=target:return
                if row['state']!='accepted_by_radio' or row['packet_id']!=str(request):return
                following=self._next_try(row,reason)
                state='queued' if following else 'failed'
            elif private and sender==target:
                state='delivered'
            else:
                # Local implicit ACK signals a rebroadcast, not read/delivery.
                if row['state']!='accepted_by_radio':return
                state='mesh_propagated'
                if private:following=self._next_try(row)
            self.db._db.execute('UPDATE messages SET state=?,next_try_ms=? WHERE id=?',(state,following,row['id']))

    def expire(self, now=None):
        now=now or now_ms()
        with self.db._lock,self.db._db:
            for row in self.db._db.execute("""SELECT * FROM messages WHERE direction='tx'
                AND state='accepted_by_radio' AND COALESCE(tried_ms,timestamp_ms)<?""",(now-ACK_WINDOW_MS,)).fetchall():
                following=self._next_try(row,now=now)
                self.db._db.execute('UPDATE messages SET state=?,next_try_ms=? WHERE id=?',
                    ('queued' if following else 'failed',following,row['id']))

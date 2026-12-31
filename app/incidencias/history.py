"""Seguimiento por día de incidencia. El QR sólo vive en la memoria de la pantalla."""
from dataclasses import asdict
import json
import sqlite3
from contextlib import closing

from app.core.dates import business_now
from app.core.state import StateDB
from .model import RETURNS, Incident, IncidentError


class History(StateDB):
    def __init__(self, path):
        super().__init__(path)
        with self.conn:
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS route_incidents (
                    module TEXT, day TEXT, guide TEXT, data TEXT NOT NULL,
                    delivery TEXT NOT NULL DEFAULT '', attempt TEXT, sent_at TEXT,
                    reference TEXT, message TEXT, updated TEXT NOT NULL,
                    PRIMARY KEY (module,day,guide)
                )""")

            self.conn.execute("""
                CREATE INDEX IF NOT EXISTS route_notice_lookup
                ON route_incidents(module, guide, delivery, day)
            """)

            self.conn.execute("""CREATE TABLE IF NOT EXISTS route_synced (
                module TEXT,day TEXT,guide TEXT,version TEXT, PRIMARY KEY(module,day,guide))""")

    def outgoing(self, module):
        return [dict(r) for r in self.conn.execute("""
            SELECT r.* FROM route_incidents r LEFT JOIN route_synced s USING(module,day,guide)
            WHERE r.module=? AND (s.version IS NULL OR s.version!=r.updated)""", (module,))]

    def receive(self, records):
        # El servidor conserva las confirmaciones y decide qué versión prevalece.
        with self.conn:
            for item in records:
                self.conn.execute("""
                    INSERT INTO route_incidents(module,day,guide,data,delivery,attempt,sent_at,reference,message,updated)
                    VALUES(:module,:day,:guide,:data,:delivery,:attempt,:sent_at,:reference,:message,:updated)
                    ON CONFLICT(module,day,guide) DO UPDATE SET data=excluded.data,delivery=excluded.delivery,
                    attempt=excluded.attempt,sent_at=excluded.sent_at,reference=excluded.reference,
                    message=excluded.message,updated=excluded.updated
                    WHERE route_incidents.delivery!='sent' OR excluded.delivery='sent'
                """, item)
                self.conn.execute("INSERT OR REPLACE INTO route_synced VALUES(?,?,?,?)",
                                  (item["module"], item["day"], item["guide"], item["updated"]))

    def read(self, module, start, end):
        result = []
        for entry in self.conn.execute("""
                SELECT data, delivery, sent_at, (
                    SELECT CASE WHEN MAX(prior.delivery='sent') THEN 'sent'
                                WHEN COUNT(*)>0 THEN 'unconfirmed' END
                    FROM route_incidents AS prior
                    WHERE current.module=? AND prior.module=current.module
                      AND prior.guide=current.guide AND prior.day<current.day
                      AND prior.delivery IN ('sent','sending','unconfirmed')
                ) AS earlier
                FROM route_incidents AS current
                WHERE module=? AND day BETWEEN ? AND ? ORDER BY day DESC,guide DESC
                """, (RETURNS, module, start.isoformat(), end.isoformat())):
            row = Incident(**json.loads(entry["data"]))
            row.delivery = entry["delivery"]
            row.sent_at = entry["sent_at"] or ""
            if row.delivery in ("", "not_sent"):
                row.prior_notice = entry["earlier"] or ""
            result.append(row)
        return result

    def save(self, rows):
        now = business_now().isoformat()
        with self.conn:
            for row in rows:
                data = asdict(row)
                data.pop("delivery")
                data.pop("sent_at")
                data.pop("prior_notice")
                self.conn.execute("""
                    INSERT INTO route_incidents(module,day,guide,data,updated) VALUES (?,?,?,?,?)
                    ON CONFLICT(module,day,guide) DO UPDATE SET data=excluded.data,updated=excluded.updated
                    WHERE route_incidents.delivery NOT IN ('sending','sent','unconfirmed')
                       OR route_incidents.delivery=?""", (*row.key, json.dumps(data, ensure_ascii=False),
                                                         now, row.delivery))

    def reserve(self, rows, attempt, message, at):
        # Se registra antes del despacho. Si la app se cierra, no se reintenta a ciegas.
        with self.conn:
            for row in rows:
                cur = self.conn.execute("""
                    UPDATE route_incidents SET delivery='sending',attempt=?,message=?,updated=?
                    WHERE module=? AND day=? AND guide=? AND delivery IN ('','not_sent')
                    AND NOT EXISTS (
                        SELECT 1 FROM route_incidents AS prior
                        WHERE route_incidents.module=? AND prior.module=route_incidents.module
                          AND prior.guide=route_incidents.guide AND prior.day<>route_incidents.day
                          AND prior.delivery IN ('sent','sending','unconfirmed')
                    )""", (attempt, message, business_now().isoformat(), *row.key, RETURNS))
                if cur.rowcount != 1:
                    raise IncidentError("Hay un envío previo. Actualizá el panel antes de seguir.")
            self.conn.execute("INSERT INTO whatsapp_dispatch_times VALUES(?,?)", (attempt, at))

    def finish(self, attempt, status, reference):
        sent_at = business_now().isoformat(timespec="seconds") if status == "sent" else None
        with self.conn:
            self.conn.execute("UPDATE route_incidents SET delivery=?,sent_at=?,reference=?,updated=? "
                              "WHERE attempt=? AND delivery='sending'", (status, sent_at, reference, business_now().isoformat(), attempt))


def driver_notices(path, guides):
    """Avisos confirmados por guía exacta, sin modificar el historial de la instalación."""
    wanted = sorted({str(g).strip() for g in guides if g and str(g).strip()})
    if not wanted or not path.is_file():
        return []
    ids = json.dumps(wanted)
    records = []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.5)) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "route_incidents" in tables:
            records.extend(conn.execute("""
                SELECT guide, sent_at, 'Devoluciones', json_extract(data,'$.driver'),
                       json_extract(data,'$.phone'), message
                FROM route_incidents WHERE module=? AND delivery='sent'
                  AND guide IN (SELECT value FROM json_each(?))
            """, (RETURNS, ids)))
        if "driver_messages" in tables:
            records.extend(conn.execute("""
                SELECT DISTINCT CAST(g.value AS TEXT), updated_at, 'Mensajes a choferes',
                       driver, phone, body
                FROM driver_messages, json_each(CASE WHEN json_valid(guides) THEN guides ELSE '[]' END) AS g
                WHERE status='sent' AND CAST(g.value AS TEXT) IN (SELECT value FROM json_each(?))
            """, (ids,)))
    return sorted(records, key=lambda record: record[1] or "", reverse=True)

"""Historial de incidencias del equipo. Una transacción por operación, sin esperar a WhatsApp."""
from contextlib import contextmanager
from datetime import date, datetime
import json
import os
import sqlite3

from app.core.dates import business_now, operation_date
from app.core.runtime_paths import user_path
from app.incidencias.model import ADDRESS, RETURNS, ISSUES, Incident, IncidentError


class Conflict(IncidentError):
    pass


def validate(record):
    if set(record) != {"module", "day", "guide", "data", "delivery", "attempt", "sent_at",
                       "reference", "message", "updated"} or any(
            value is not None and not isinstance(value, str) for value in record.values()):
        raise ValueError
    data = json.loads(record["data"])
    if {"prior_notice", "delivery", "sent_at"}.intersection(data):
        raise ValueError
    row = Incident(**data)
    if (row.issue not in ISSUES or row.key != (record["module"], record["day"], record["guide"])
            or not row.guide.isdecimal() or len(row.guide) > 40 or date.fromisoformat(row.day) > operation_date()
            or record["delivery"] not in ("", "sending", "sent", "unconfirmed", "not_sent")
            or any(not isinstance(getattr(row, k), str) for k in
                   ("driver","customer","address","seller","receipt","status","phone","qr","note","identity"))
            or type(row.current) is not int or type(row.verified) is not bool or type(row.present) is not bool):
        raise ValueError
    datetime.fromisoformat(record["updated"])
    if record.get("sent_at"):
        datetime.fromisoformat(record["sent_at"])
    if record["delivery"] and not record.get("attempt"):
        raise ValueError
    return row


class IncidentStore:
    def __init__(self, path=None):
        self.url = "" if path else os.getenv("DATABASE_URL","").strip()
        self.path = path or user_path("runtime/team.sqlite3")

    @contextmanager
    def transaction(self):
        if self.url:
            import psycopg
            conn = psycopg.connect(self.url, connect_timeout=8)
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self.path, timeout=10)
        try:
            def sql(query, args=()):
                return conn.execute(query.replace("?", "%s") if self.url else query, args)
            # Serializa incluso la primera reserva de una guía que todavía no tiene fila.
            sql("SELECT pg_advisory_xact_lock(918376412)" if self.url else "BEGIN IMMEDIATE")
            sql("""CREATE TABLE IF NOT EXISTS sp_route_cases (
                module TEXT NOT NULL, day TEXT NOT NULL, guide TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(module, day, guide))""")
            sql("CREATE INDEX IF NOT EXISTS sp_case_lookup ON sp_route_cases(module,guide)")
            def upsert(rows):
                query = """INSERT INTO sp_route_cases VALUES (?,?,?,?)
                           ON CONFLICT(module,day,guide) DO UPDATE SET payload=excluded.payload"""
                conn.cursor().executemany(query.replace("?", "%s") if self.url else query, rows)
            sql.upsert = upsert
            yield sql
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def notices(self, guides):
        ids = sorted({str(g) for g in guides if g and str(g).isdecimal()})
        if not ids:
            return []
        with self.transaction() as sql:
            rows = sql("SELECT payload FROM sp_route_cases WHERE module=? AND guide IN (" +
                       ",".join("?" for _ in ids) + ") ORDER BY day DESC", [RETURNS, *ids])
            return [dict(guide=r["guide"], sent_at=r["sent_at"], message=r["message"],
                         driver=json.loads(r["data"]).get("driver", ""))
                    for payload, in rows if (r := json.loads(payload))["delivery"] == "sent"]

    def exchange(self, module, start, end, records=(), *, reserve=None, finish=None):
        if module not in (ADDRESS, RETURNS) or not start <= end <= operation_date():
            raise IncidentError("Revisá el período de incidencias.")
        if reserve and finish:
            raise ValueError
        if reserve and (start != operation_date() or start != end):
            raise IncidentError("Solo se puede avisar sobre incidencias de hoy.")
        for record in records:
            validate(record)
            if record["module"] != module:
                raise ValueError
        with self.transaction() as sql:
            params = [module, start.isoformat(), end.isoformat()]
            extra = {item["guide"] for item in records}
            if reserve or finish:
                extra.update((reserve or finish)["guides"])
            # Traer también los avisos de otras fechas para las guías del período.
            query = """SELECT payload FROM sp_route_cases WHERE module=? AND
                       (day BETWEEN ? AND ? OR guide IN
                        (SELECT guide FROM sp_route_cases WHERE module=? AND day BETWEEN ? AND ?)"""
            args = params * 2
            if extra:
                query += " OR guide IN (" + ",".join("?" for _ in extra) + ")"
                args.extend(sorted(extra))
            cases = {}
            for payload, in sql(query + ")", args):
                item = json.loads(payload)
                cases[item["day"], item["guide"]] = item
            dirty = set()
            for record in records:
                key = record["day"], record["guide"]
                old = cases.get(key)
                incoming = dict(record)
                if old:
                    incoming = dict(old)
                    if record["updated"] > old["updated"]:
                        incoming.update(data=record["data"], updated=record["updated"])
                    # Un registro local atrasado nunca reabre una guía avisada.
                    if old["delivery"] != "sent" and (
                            record["delivery"] == "sent" or
                            (record["delivery"] and (not old["delivery"] or
                             (record["attempt"] == old["attempt"] and record["delivery"] != "sending")))):
                        incoming.update(record)
                cases[key] = incoming
                dirty.add(key)

            if reserve or finish:
                action = reserve or finish
                attempt = action["attempt"]
                guides = action["guides"]
                if (not isinstance(attempt, str) or len(attempt)!=32 or not guides or
                        len(set(guides)) != len(guides) or len(guides)>40):
                    raise ValueError
                for guide in guides:
                    key = (start.isoformat(), guide)
                    case = cases.get(key)
                    if case is None:
                        raise Conflict("Actualizá la lista de pedidos antes de enviar.")
                    if reserve:
                        row = validate(case)
                        blocked = any(other["guide"] == guide and (module == RETURNS or other["day"] == key[0])
                                      and other["delivery"] in ("sending","unconfirmed","sent")
                                      for other in cases.values())
                        if blocked or not row.available or row.phone != action["phone"]:
                            raise Conflict("Otra PC ya tomó esta guía o cambió el contacto. Actualizá la lista.")
                        message = action["message"].strip()
                        if not message or len(message)>65000:
                            raise ValueError
                        case.update(delivery="sending", attempt=attempt, message=message, sent_at=None)
                    else:
                        status = action["status"]
                        if status not in ("sent","unconfirmed","not_sent"):
                            raise ValueError
                        if case["attempt"] != attempt or case["delivery"] not in ("sending","unconfirmed",status):
                            raise Conflict("El aviso ya cambió. Actualizá el historial.")
                        case.update(delivery=status, sent_at=business_now().isoformat() if status=="sent" else None)
                    case["updated"] = business_now().isoformat()
                    dirty.add(key)
            if dirty:
                sql.upsert([(module, *key, json.dumps(cases[key], ensure_ascii=False)) for key in dirty])
            return list(cases.values())

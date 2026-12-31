import asyncio
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from app.core.dates import operation_date
from app.delivery.types import Resultado
from app.incidencias import epresis, service
from app.incidencias.history import History, driver_notices
from app.incidencias.model import (ADDRESS, RETURNS, DEFAULTS, ISSUES, Incident, IncidentError,
                                   batches, render, return_rows, return_summary, totals, variables)

TODAY = operation_date()
PHONE = "+5491123456789"


def example(issue=97, guide="7020100", **kwargs):
    kwargs.setdefault("seller", "Tienda de prueba")
    kwargs.setdefault("address", "Calle de prueba 100")
    return Incident(TODAY.isoformat(), guide, issue, driver="Pérez, Luis",
                    phone=PHONE, identity="12345678", verified=True, current=issue, **kwargs)


def details(row):
    return {"id": row.guide, "estado_nombre": ISSUES[row.issue], "comprador_celular": "1123456789",
            "distribuidor": "12345678P - PÉREZ PR PM, LUIS"}


class Simulated:
    def __init__(self):
        self.sent = []

    async def resolver_destino(self, destination):
        assert destination.tipo == "telefono"
        return destination.valor

    async def enviar_texto(self, target, text, *, id_envio, antes_de_enviar):
        antes_de_enviar()
        self.sent.append((target, text))
        return Resultado("sent", id_envio, referencia="fake")


class IncidentTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = History(Path(tmp.name) / "test.db")
        self.addCleanup(self.db.close)
        self.wa = Simulated()

    def test_daily_feed_and_duplicate_guides(self):
        names = ["DIRECCIÓN INCORRECTA", "Domicilio incorrecto", "1° VISITA", "2° VISITA",
                 "3° VISITA", "CANCELADO", "RECHAZADO POR DESTINATARIO", "REPROGRAMACIÓN"]
        rows = [{"retiro_id": i + 100, "estado_nombre": name} for i, name in enumerate(names)]
        data = {"ok": True, "guias": rows + [rows[3]]}
        self.assertEqual([r.issue for r in epresis.parse_incidents(data, TODAY, RETURNS)], [119, 97, 51])
        self.assertEqual([r.issue for r in epresis.parse_incidents(data, TODAY, ADDRESS)], [48, 48])
        with self.assertRaises(IncidentError):
            epresis.parse_incidents({"ok": False}, TODAY, ADDRESS)

    def test_shared_message_and_date(self):
        rows = [example(i, str(i)) for i in (97, 51, 119)]
        for row in rows:
            row.day = "2026-12-31"
        messages = list(batches(RETURNS, rows, DEFAULTS[RETURNS]))
        self.assertEqual(len(messages), 1)
        text = messages[0][1]
        for word in ("01/01", "oficina", "no al jefe de mesa", "Cancelado", "Rechazado", "Segunda visita"):
            self.assertIn(word, text)
        self.assertEqual(len(list(batches(RETURNS, rows, "{estado} {pedidos}"))), 3)
        custom = render("Hola {nombre}, {guia} {estado}", [rows[0]])
        self.assertTrue(custom.startswith("Hola Pérez, Luis, 97 Cancelado"))
        self.assertIn("Tienda de prueba", custom)
        self.assertIn("Calle de prueba 100", custom)
        for bad in ("", "{nombre.xxx}", "{x}", "{guia:>999}", "{"):
            with self.assertRaises(IncidentError):
                variables(RETURNS, bad)

    def test_never_use_driver_or_sender_for_customer(self):
        raw = {"rem_celular": PHONE, "distribuidor_celular": PHONE, "cliente": {"telefono": PHONE}}
        self.assertFalse(epresis.customer_phone(raw))
        self.assertEqual(epresis.customer_phone(dict(raw, comprador_celular="0", comprador_telefono="1123456789")), PHONE)
        self.assertFalse(epresis.customer_phone({"comprador_celular": "1111111111"}))
        self.assertIsNone(epresis.driver_key(example(), {"distribuidor": "99999999 - Pérez, Alberto"}))

    def test_mismatched_guide_and_driver_conflicts(self):
        one, two = example(), example(51, "90")
        two.identity = "87654321"
        self.assertFalse(list(batches(RETURNS, [one, two], "{pedidos}")))
        epresis.update_status(one, dict(details(one), id="incorrecto"))
        self.assertFalse(one.available)
        self.assertFalse(one.verified)

    def test_qr_type_without_service_assumptions(self):
        one, two, three = [example(48, str(i), receipt=str(i)) for i in range(3)]
        for row in (one, two, three):
            row.phone = ""
        async def labels(page, base, orders):
            orders["0"].kind = epresis.night.FLEX
            orders["1"].kind = epresis.night.ECOM
            orders["0"].image = orders["1"].image = b"fixture"
        with patch.object(epresis.night, "labels", labels), patch.object(epresis, "buyer_form_phone", AsyncMock(return_value="")):
            images = asyncio.run(epresis.addresses(SimpleNamespace(context=AsyncMock()),
                                 SimpleNamespace(base="test"), [one, two, three], lambda s: None))
        self.assertEqual(images, {one.key: b"fixture"})
        self.assertIn("ni QR Flex", two.result)
        self.assertIn("sin verificar", three.result)
        self.assertFalse(any(r.available for r in (one, two, three)))

    def send(self, rows, raw, message=None):
        module = rows[0].module
        text = message or DEFAULTS[module]
        self.db.save(rows)
        with patch.object(service, "esperar_turno", AsyncMock()), patch.object(service, "guide_rows", AsyncMock(return_value=raw)):
            return asyncio.run(service.dispatch({}, self.db, self.wa, SimpleNamespace(), module,
                               list(batches(module, rows, text)), text, lambda s: None, lambda: False))

    def test_group_and_recheck_before_dispatch(self):
        rows = [example(i, str(i)) for i in (97, 51, 119)]
        raw = {r.guide: details(r) for r in rows}
        raw["119"].update(codigo_estado="135", estado_nombre="EN PROCESO DE DEVOLUCIÓN")
        self.send(rows, raw)
        self.assertEqual(len(self.wa.sent), 1)
        self.assertEqual(self.wa.sent[0][0], PHONE)
        self.assertNotIn("Segunda visita", self.wa.sent[0][1])
        saved = self.db.read(RETURNS, TODAY, TODAY)
        self.assertEqual(totals(saved)["sent"], 2)
        self.assertEqual(totals(saved)["pending"], 2)
        self.assertEqual(totals(saved)[135], 1)
        self.send(saved, raw)
        self.assertEqual(len(self.wa.sent), 1)
        self.assertFalse(self.db.read(RETURNS, TODAY-timedelta(days=1), TODAY-timedelta(days=1)))

    def test_address_edit_and_automatic_destination(self):
        row = example(48, customer="Laura")
        self.send([row], {row.guide: details(row)}, "Hola {nombre}, guía {guia}")
        self.assertEqual(self.wa.sent, [(PHONE, "Hola Laura, guía 7020100")])
        self.assertEqual(totals(self.db.read(ADDRESS, TODAY, TODAY))["contacts"], 1)
        other = example(48, "100")
        self.send([other], {"100": dict(details(other), comprador_celular="1145678902")})
        self.assertEqual(len(self.wa.sent), 1)

    def test_interrupted_attempt_is_never_retried(self):
        row = example()
        async def fail(target, text, *, antes_de_enviar, **_):
            antes_de_enviar()
            raise RuntimeError
        self.wa.enviar_texto = fail
        with self.assertRaises(IncidentError):
            self.send([row], {row.guide: details(row)})
        saved = self.db.read(RETURNS, TODAY, TODAY)[0]
        self.assertEqual(saved.delivery, "unconfirmed")
        self.assertFalse(saved.available)
        with self.assertRaises(IncidentError):
            self.db.reserve([row], "duplicate", "hola", 1234)

    def test_disappeared_incident_followed_to_return(self):
        row = example()
        self.send([row], {row.guide: details(row)})
        raw = {row.guide: dict(details(row), estado_nombre="DEVUELTO", codigo_estado="136")}
        with patch.object(epresis, "incidents", AsyncMock(return_value=[])), \
             patch.object(epresis, "guide_rows", AsyncMock(return_value=raw)):
            saved, _ = asyncio.run(epresis.refresh(AsyncMock(), self.db, RETURNS, TODAY, TODAY, lambda s: None))
        self.assertEqual(totals(saved)[136], 1)
        self.assertEqual(totals(saved)["sent"], 1)
        self.assertEqual(totals(saved)["pending"], 0)
        self.assertFalse(saved[0].present)

    def test_management_progress_counts_guides_instead_of_messages(self):
        rows = [example(code, str(code)) for code in (97, 51, 119)]
        self.send(rows, {row.guide: details(row) for row in rows})
        self.assertEqual(len(self.wa.sent), 1)
        rows = self.db.read(RETURNS, TODAY, TODAY)
        rows[1].current, rows[2].current = 135, 136
        for guide, delivery in (("120", "unconfirmed"), ("121", "")):
            row = example(97, guide, delivery=delivery)
            row.current = 136
            rows.append(row)
        unverified = example(97, "122", delivery="sent")
        unverified.verified = False
        rows.append(unverified)
        stats = totals(return_rows(rows))
        self.assertEqual([stats[k] for k in ("total", "sent", "pending", "started", "closed",
                                             "unverified", "waiting", "not_managed", 136)],
                         [5, 3, 1, 1, 1, 0, 2, 2, 3])
        report = return_summary(rows, TODAY, TODAY)
        self.assertIn("Cancelados: 3", report)
        self.assertIn("Por devolver: 2 (1 sin iniciar y 1 en proceso)", report)
        self.assertIn("Devueltos de los gestionados: 1", report)
        self.assertIn("Total devueltos en Epresis, con o sin aviso: 3", report)
        self.assertNotIn(PHONE, report)

    def test_return_period_keeps_contact_and_latest_status_once(self):
        yesterday = TODAY - timedelta(days=1)
        sent = example(97, delivery="sent")
        sent.day = yesterday.isoformat()
        later = example(119)
        later.current, later.status = 136, "Devuelto"
        for rows in ([later, sent], [sent, later]):
            row, = return_rows(rows)
            self.assertEqual((row.current, row.delivery, row.issue), (136, "sent", 97))
            self.assertEqual(sent.current, 97)
            report = return_summary(rows, yesterday, TODAY)
            self.assertIn(f"{yesterday:%d/%m/%Y} al {TODAY:%d/%m/%Y}", report)
            self.assertIn("Paquetes con incidencia: 1", report)
            self.assertIn("Devueltos de los gestionados: 1", report)
        self.assertIn("Paquetes con incidencia: 0", return_summary([], TODAY, TODAY))

    def test_return_notice_survives_restart_and_other_day(self):
        first = example()
        self.send([first], {first.guide: details(first)})
        path = self.db.path
        self.db.close()
        self.db = History(path)
        self.addCleanup(self.db.close)
        later = example(119, first.guide)
        day = TODAY + timedelta(days=40)
        later.day = day.isoformat()
        self.db.save([later])
        prior, = self.db.read(RETURNS, day, day)
        self.assertFalse(prior.available)
        self.assertTrue(prior.notified)
        self.assertEqual(totals([prior])["sent"], 1)
        self.assertEqual(totals([prior])["pending"], 1)
        self.assertFalse(list(batches(RETURNS, [prior], "Otra plantilla")))
        with self.assertRaises(IncidentError):
            self.db.reserve([later], "second", "otro", 12345)
        self.assertEqual(totals(self.db.read(RETURNS, TODAY, day))["total"], 1)
        self.assertEqual(driver_notices(path, [first.guide])[0][-1], self.wa.sent[0][1])

    def test_changed_state_leaves_stats_without_losing_original_notice(self):
        row = example()
        self.send([row], {row.guide: details(row)})
        for current in (70, 127, 48, 0, 135, 136, 97, 51, 119):
            saved, = self.db.read(RETURNS, TODAY, TODAY)
            saved.current = current
            self.db.save([saved])
            self.assertEqual(totals([saved])["total"], int(current in (97, 51, 119, 135, 136)))
            self.assertFalse(saved.available)
        self.assertEqual(len(driver_notices(self.db.path, [row.guide])), 1)

    def test_guide_exact_match_and_grouped_details(self):
        rows = [example(97, "133"), example(51, "134", seller="Otro", address="Río 33")]
        self.send(rows, {r.guide: details(r) for r in rows})
        message = self.wa.sent[0][1]
        for r in rows:
            self.assertIn(f"Guía {r.guide} · {ISSUES[r.issue]}\n  Seller: {r.seller}\n  Dirección: {r.address}", message)
        self.assertEqual(driver_notices(self.db.path, ["13"]), [])
        self.assertEqual(len(driver_notices(self.db.path, ["133", "134"])), 2)
        item = dict(id="test", chofer="Luis", telefono=PHONE, guias=["133", "99"], texto="Prioridad")
        self.db.create_driver_message(item, "test", "test")
        self.assertEqual(len(driver_notices(self.db.path, ["133"])), 1)
        self.db.set_driver_message_status("test", "sent")
        self.assertEqual(len(driver_notices(self.db.path, ["133"])), 2)
        self.assertEqual(driver_notices(self.db.path, ["99"])[0][-1], "Prioridad")
        self.assertTrue(example(51, "99").available)

    def test_missing_details_and_fallbacks(self):
        row = example(address="", seller="")
        epresis.update_status(row, dict(details(row), comprador_calle="Prueba", comprador_altura="10",
                                       cliente={"nombre_fantasia":"Tienda"}))
        self.assertEqual((row.seller, row.address), ("Tienda", "Prueba 10"))
        invalid = example(51, "81", seller="")
        chunks = list(batches(RETURNS, [row, invalid], "Hola"))
        self.assertEqual(chunks[0][0], [row])
        self.assertIn("seller", invalid.note)

    def test_history_does_not_send(self):
        with patch.object(service, "operacion") as sender:
            for days, tracking in ((1, False), (0, True)):
                with self.assertRaises(IncidentError):
                    asyncio.run(service.run(RETURNS, TODAY-timedelta(days=days), TODAY,
                                lambda s: None, lambda: False, message="Hola", tracking_only=tracking))
            sender.assert_not_called()

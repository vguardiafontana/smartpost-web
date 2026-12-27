import asyncio
from datetime import date
from unittest.mock import AsyncMock, patch
import unittest

from app.nocturnos import service as n
from app.cambio_estado_v2.service import night_match


class Nocturnos(unittest.TestCase):
    def test_qr_requires_identity(self):
        order = n.Order("123", "456", n.DOOR)
        dense = '{"id":456,"hash_code":"x","sender_id":"1","security_digit":"2"}'
        self.assertEqual(n.classify(5, dense, order), n.FLEX)
        self.assertEqual(n.classify(5, dense.replace("456", "999"), order), n.UNKNOWN)
        self.assertEqual(n.classify(1, "123", order), n.ECOM)
        self.assertEqual(n.classify(1, "999", order), n.UNKNOWN)
        self.assertEqual(n.classify(5, "123", order), n.UNKNOWN)

    def test_proposals_and_manual_exceptions(self):
        day = date(2026, 12, 22)
        rows = [n.Order(str(i), str(i+1), state, kind, day=day) for i,(state,kind) in enumerate([
            (204,n.FLEX), (204,n.ECOM), (70,n.FLEX), (204,n.UNKNOWN)])]
        for row in rows:
            row.propose()
        self.assertEqual([r.target for r in rows], [39,70,None,None])
        rows[0].target, rows[2].target = 117,127
        with patch.object(n, "change_states_v2", new_callable=AsyncMock,return_value=[]) as change, patch.object(n, "load_config",return_value={}):
            for batch in ([],rows,[rows[0],rows[0]]):
                with self.assertRaises(n.NightError):
                    asyncio.run(n.apply_changes(batch))
            change.assert_not_awaited()
            asyncio.run(n.apply_changes(rows[:3]))
            self.assertEqual(change.await_args.args[1], [
                {"state_id":117,"identifiers":["0"]}, {"state_id":70,"identifiers":["1"]},
                {"state_id":127,"identifiers":["2"]}])
            self.assertEqual(change.await_args.kwargs["night_receipts"]["2"],("3","FLEX","RC"))
            rows[0].submitted=True
            with self.assertRaises(n.NightError):
                asyncio.run(n.apply_changes(rows[:1]))

    def test_range(self):
        from app.descarga.epresis_api import EpresisAPI
        api = EpresisAPI(None, {"base_url":"https://example.test","filter_path":"filter"}, "", None)
        row=dict(id=100, remito="R", codigo_estado="RC", servicio_codigo="SM", domicilio="Calle 123",
                 cliente="Tienda de prueba", comprador_apellido_nombre="Persona de prueba",
                 fecha_ingreso_planta="23/12/2026 01:00")
        api._post_pairs=AsyncMock(return_value={"total":1,"rows":[row]})
        results=asyncio.run(n.orders(api,date(2026,12,22),date(2026,12,23),"ecommerce",[204,70]))
        self.assertEqual(results["100"].address, "Calle 123")
        self.assertEqual(results["100"].seller, "Tienda de prueba")
        self.assertEqual(results["100"].customer, "Persona de prueba")
        pairs=api._post_pairs.await_args.args[1]
        self.assertEqual(dict(pairs)["fecha_ingreso_planta"], "22/12/2026 - 23/12/2026")
        self.assertEqual(dict(pairs)["servicio_id"], "8")
        self.assertEqual([v for k,v in pairs if k=="estados_id[]"],["204","70"])

    def test_seller(self):
        self.assertEqual(n.seller_name({"cliente":{"empresa":"Tienda Uno"}}), "Tienda Uno")
        self.assertEqual(n.seller_name({"cliente":{"nombre_fantasia":"Tienda Dos"}}), "Tienda Dos")
        self.assertEqual(n.seller_name({"cliente":"-", "cliente_nombre":"Tienda Tres"}), "Tienda Tres")
        self.assertEqual(n.seller_name({"comprador_apellido_nombre":"Destinatario"}), "")

    def test_stale_orders(self):
        row = dict(id=10, remito="X", codigo_estado="ATD", servicio_codigo="FLEX",
                   fecha_ingreso_planta="22/12/2026 22:00")
        args = ("10", "22/12/2026", {"10":("X","FLEX","ATD")})
        self.assertTrue(night_match(row,*args))
        for k,v in dict(id=11,remito="Z",codigo_estado="POD",servicio_codigo="SM",fecha_ingreso_planta="").items():
            self.assertFalse(night_match({**row,k:v},*args))

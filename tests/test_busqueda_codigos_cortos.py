from datetime import date
import unittest
from unittest.mock import AsyncMock

from app.busqueda_guias.service import extract_identifiers, _recent_agent
from app.cambio_estado.service import extract_identifiers as state_ids
from app.descarga.epresis_api import EpresisAPI


def page(*rows):
    return {"rows": list(rows), "total": len(rows)}


def api_for(*pages):
    api = EpresisAPI(None, {"base_url":"https://example.invalid","filter_path":"/filter"}, "", None)
    api.lookup_day = date(2027,1,3)
    api._post_pairs = AsyncMock(side_effect=pages)
    return api


class SearchCodes(unittest.IsolatedAsyncioTestCase):
    def test_parse(self):
        codes = "2085 2177 2223 1957 1796 1818"
        self.assertEqual(extract_identifiers(codes+" 2085"),codes.split())
        self.assertEqual(extract_identifiers("0031, 4555555\n11/12/2026 2026-12-11 123"),["0031","4555555"])
        self.assertFalse(state_ids(codes))

    async def test_agent_is_first_and_uses_entry_date(self):
        api = api_for(page({"id":42, "guia_agente":"2085", "fecha_hora":"2026-12-27 08:30:00",
                             "fecha_ingreso_planta":None}))
        result = await _recent_agent(api,"2085")
        self.assertEqual(result.detected_type,"Guía Agente")
        payload = dict(api._post_pairs.call_args.args[1])
        self.assertEqual(payload["fecha_remito"],"27/12/2026 - 03/01/2027")
        self.assertEqual(payload["fecha_ingreso_planta"],"")
        self.assertEqual(payload["guia_agente"],"2085")
        api._post_pairs.assert_awaited_once()

    async def test_old_or_partial_agent_uses_latest_exact_remito(self):
        api = api_for(page({"id":1,"guia_agente":"2085","fecha_hora":"2026-12-26"},
                           {"id":2,"guia_agente":"20850","fecha_hora":"2027-01-03"}),
                      page({"id":3,"remito":"2085","fecha_hora":"2025-02-03"},
                           {"id":4,"remito":"2085","fecha_hora":"2026-11-23"}))
        result = await _recent_agent(api,"2085")
        self.assertEqual((result.retiro_id,result.detected_type),(4,"Remito"))
        self.assertTrue(result.message)
        payload = dict(api._post_pairs.call_args.args[1])
        self.assertEqual(payload["rto_cliente"],"2085")
        self.assertFalse(payload["fecha_remito"])

    async def test_long_agent_too_old(self):
        api = api_for(page({"id":1,"guia_agente":"1234567890","fecha_hora":"2026-12-26"}))
        self.assertIsNone((await _recent_agent(api,"1234567890")).retiro_id)

    async def test_same_day_duplicates(self):
        api = api_for(page(),page(*[{"id":i,"remito":"2085","fecha_hora":"2026-12-22"} for i in (1,2)]))
        with self.assertRaisesRegex(ValueError,"misma fecha"):
            await _recent_agent(api,"2085")

    async def test_failed_lookup_does_not_guess(self):
        api = api_for(TimeoutError())
        with self.assertRaisesRegex(ValueError,"verificar"):
            await _recent_agent(api,"2085")

import asyncio
from datetime import date
from io import BytesIO
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from openpyxl import Workbook, load_workbook
from app.nocturnos import export21 as report


def sample():
    book = Workbook()
    sheet = book.active
    sheet.title = "Efectividad por Zona"
    sheet.append(["Zona","Subzona","Total"])
    for zone in ("CABA", "NORTE", "OESTE", "SUR", "Sin zona"):
        sheet.append([zone, "ABC", 15])
    output = BytesIO()
    book.save(output)
    return output.getvalue()


class NightExport(TestCase):
    def test_sheet(self):
        raw = sample()
        sheet = load_workbook(BytesIO(report.format_report(raw))).active
        self.assertEqual(list(sheet.values), list(load_workbook(BytesIO(raw)).active.values))
        self.assertTrue(all(c.fill.fgColor.rgb == "FF00B0F0" for c in sheet[1]))
        self.assertEqual([sheet.cell(i,1).fill.fgColor.rgb for i in range(2,5)],
                         ["FF0070C0","FFFFFF00","FF00B050"])
        self.assertEqual(sheet["A5"].fill.fgColor.theme, 0)
        self.assertAlmostEqual(sheet["A5"].fill.fgColor.tint, -0.35, places=4)
        self.assertIsNone(sheet["A6"].fill.patternType)
        self.assertIsNone(sheet["B2"].fill.patternType)

    def test_only_when_zero(self):
        for first in (1, 0):
            with patch.object(report, "clover", new=AsyncMock(side_effect=[(first, 8), (3, 8)])), \
                 patch.object(report, "download_report", new=AsyncMock(return_value=("2026-12-22",sample()))) as download, \
                 patch.object(report, "user_path") as folder:
                with self.assertRaises(report.NightError):
                    asyncio.run(report.export_report(date.today(),date.today(),"flex",{}))
                self.assertEqual(download.await_count, int(first==0))
                folder.assert_not_called()


    def test_only_flex_and_selected_day(self):
        from types import SimpleNamespace
        url = "https://smartpost.askcloverbi.com/api/diurno/efectividad-por-zona?fechaDesde=2026-12-23&fechaHasta=2026-12-23&tipo="
        for tipo in ("flex", "ecommerce", "flex%2Cecommerce%2Cecommerce2448"):
            response = SimpleNamespace(url=url+tipo)
            self.assertEqual(report._is_flex_response(response, "2026-12-23"), tipo=="flex")
            self.assertFalse(report._is_flex_response(response, "2026-12-22"))

    def test_daytime_check_ignores_other_service(self):
        with patch.object(report,"clover",new=AsyncMock(return_value=(1,3))) as metrics:
            with self.assertRaises(report.NightError):
                asyncio.run(report.export_report(date.today(),date.today(),"ecommerce",{}))
            self.assertEqual(metrics.await_args.args[2],"flex")

    def test_excel_must_match_flex_data_including_real_unassigned_zones(self):
        record = dict(zona_grupo="Sin zona asignada",subzona="Sin zona",en_ruta=1,
                      primera_visita=0,segunda_visita=0,tercera_visita=0,en_la_puerta=0,
                      entregada=15,reprogramacion=0,rechazado=0,zona_peligrosa=0,otro_estado=0,total=16)
        book = Workbook()
        sheet = book.active
        sheet.title = "Efectividad por Zona"
        sheet.append(["Zona","Subzona"])
        sheet.append(list(record.values()))
        output = BytesIO()
        book.save(output)
        report._verify_flex_sheet(output.getvalue(),[record])
        with self.assertRaises(report.NightError):
            report._verify_flex_sheet(output.getvalue(),[dict(record,entregada=14,en_ruta=2)])

    def test_flex_gate_independent_from_visible_counts(self):
        from app.gui.nocturnos_page import panel_counts
        with patch("app.gui.nocturnos_page.night.clover",new=AsyncMock(side_effect=[(0,9),(5,3)])):
            self.assertEqual(asyncio.run(panel_counts(None,None,"ecommerce",session={})),(0,9,5))
        with patch("app.gui.nocturnos_page.night.clover",new=AsyncMock(side_effect=[(5,9),(0,3)])):
            self.assertEqual(asyncio.run(panel_counts(None,None,"ecommerce",session={})),(5,9,0))

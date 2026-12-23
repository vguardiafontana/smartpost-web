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

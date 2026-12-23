import asyncio
from pathlib import Path
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from app.nocturnos import reports


class ManualReports(TestCase):
    def test_manual_modes(self):
        cfg = {"nocturnos": {"grupo_21": "A", "grupo_23": "B"}}
        def clients(start, end, service, *, captures):
            captures.extend([Path("CABA.png"), Path("SUR.png")])
            return Path("tabla.xlsx")

        with patch.object(reports, "export_report", new=AsyncMock(return_value=Path("zonas.xlsx"))), \
             patch.object(reports, "download_clients", new=AsyncMock(side_effect=clients)), \
             patch.object(reports, "render_png", return_value=Path("tabla.png")), \
             patch.object(reports, "send_photo", new=AsyncMock(return_value="Enviado")) as dispatch:
            for hour, service in [(21, "flex"), (23, "flex"), (23, "ecommerce")]:
                dispatch.reset_mock()
                args = (cfg, hour, None, None, service, {})
                asyncio.run(reports.produce(*args, send=False))
                dispatch.assert_not_awaited()
                asyncio.run(reports.produce(*args, send=True))
                dispatch.assert_awaited_once()
                kwargs = dispatch.await_args.kwargs
                self.assertEqual(kwargs["service"], service)
                self.assertEqual(kwargs["captures"], [] if hour == 21 else [Path("CABA.png"), Path("SUR.png")])

    def test_missing_group(self):
        with self.assertRaises(reports.NightError):
            asyncio.run(reports.produce({}, 23, None, None, "flex", {}, send=True))

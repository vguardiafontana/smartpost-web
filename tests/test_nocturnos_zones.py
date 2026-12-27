import asyncio
from datetime import datetime
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch, AsyncMock

from app.nocturnos import reports as r
from app.nocturnos.zones import chunks


class ZoneBatch(TestCase):
    def test_pages(self):
        for count in (0,1,9,10,11,25,38,1000):
            pages = chunks(count)
            self.assertTrue(all(0 < end-start <= 10 for start,end in pages))
            self.assertEqual([i for start,end in pages for i in range(start,end)],list(range(count)))

    def test_messages(self):
        with patch.object(r, "business_now", return_value=datetime(2026,1,3)):
            self.assertEqual(r.caption({},21,"flex"), "Efectividad del día 03/01")
            self.assertEqual(r.caption({},23,"flex"), "% final")
            self.assertEqual(r.caption({},23,"ecommerce"), "Same Day")
            cfg={"nocturnos":{"mensaje_sameday":"SD {fecha}","mensaje_21":""}}
            self.assertEqual(r.caption(cfg,23,"ecommerce"), "SD 03/01")
            self.assertEqual(r.caption(cfg,21,"flex"), "")

    def test_order_and_group(self):
        cfg={"nocturnos":{"grupo_21":"A","grupo_23":"B"},"whatsapp":{}}
        folder=Path("2026-12-22/ejemplo")
        cases = [(service, pages, caption) for service, caption in (("flex", "% final"), ("ecommerce", "Same Day"))
                 for pages in (0, 1, 5)]
        for service,pages,caption in cases:
            paths=[folder/f"{i}.png" for i in range(pages+1)]
            with patch.object(r,"operacion") as op, patch.object(r,"StateDB"), patch.object(r,"resolve_path"), \
                 patch.object(r,"enviar_documento",new=AsyncMock(return_value={"status":"sent"})) as dispatch:
                op.return_value=AsyncMock()
                asyncio.run(r.send_photo(cfg,23,paths[0],service=service,captures=paths[1:]))
                args=[call.args for call in dispatch.await_args_list]
                self.assertEqual([a[1] for a in args],paths)
                expected = [caption] + (["En ruta"] + [""] * (pages - 1) if pages else [])
                self.assertEqual([a[-1] for a in args], expected)
                self.assertEqual({a[3] for a in args},{"B"})
                dispatch.return_value={"status":"unconfirmed"}
                dispatch.reset_mock()
                asyncio.run(r.send_photo(cfg,23,paths[0],service=service,captures=paths[1:]))
                self.assertEqual(dispatch.await_count,1)

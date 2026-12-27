import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from openpyxl import Workbook
from PIL import Image

from app.nocturnos import reports as r


class NightPhotos(TestCase):
    def test_grid_and_png(self):
        book = Workbook()
        ws = book.active
        ws.append(["Cliente","REPROGRAMACIÓN","EN RUTA PARA SU ENTREGA"])
        ws.append(["Prueba",1,2])
        ws.append(["TOTAL",1,2])
        r.style_grid(ws,total=True)
        self.assertTrue(all(c.fill.fgColor.rgb==r.SKY for row in (ws[1],ws[3]) for c in row))
        self.assertTrue(all(c.border.bottom.style=="thin" for row in ws for c in row))
        self.assertEqual(r.wrap(r.font(700),"REPROGRAMACIÓN",200),["REPROGRAMACIÓN"])
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"ejemplo.xlsx"
            book.save(path)
            with Image.open(r.render_png(path)) as png:
                self.assertEqual(png.getpixel((5,5)),(0,176,240))
                self.assertEqual(png.getpixel((5,png.height-6)),(0,176,240))

    def test_groups_and_no_send_when_blank(self):
        cfg={"nocturnos":{"grupo_21":"Prueba A","grupo_23":"Prueba B"},"whatsapp":{}}
        with patch.object(r,"operacion") as op, patch.object(r,"StateDB"), patch.object(r,"resolve_path"), \
             patch.object(r,"enviar_documento",new=AsyncMock(return_value={"status":"sent"})) as dispatch:
            op.return_value=AsyncMock()
            path=Path("2026-12-22/tanda/reporte.png")
            asyncio.run(r.send_photo({},21,path))
            op.assert_not_called()
            for hour,group in [(21,"Prueba A"),(23,"Prueba B")]:
                asyncio.run(r.send_photo(cfg,hour,path))
                self.assertEqual(dispatch.await_args.args[3],group)
                self.assertEqual(op.call_args.kwargs["motor"],"baileys")

    def test_23_does_not_require_zero(self):
        with patch.object(r,"download_clients",new=AsyncMock(return_value=Path("foto.xlsx"))), \
             patch.object(r,"render_png",return_value=Path("foto.png")), patch.object(r,"export_report") as daytime:
            asyncio.run(r.produce({},23,None,None,"flex",{}))
            daytime.assert_not_called()

    def test_clients_range_filename_is_not_the_filter(self):
        data = {"columnas": [{"estado_id":39,"estado_nombre":"ENTREGADA"},
                             {"estado_id":70,"estado_nombre":"EN RUTA PARA SU ENTREGA"}],
                "filas": [{"cliente_nombre":"Uno","estados":{"39":3,"70":1},"total":4},
                          {"cliente_nombre":"Dos","estados":{"39":4},"total":4}]}
        book = Workbook()
        sheet = book.active
        sheet.title = "Estados por Cliente"
        sheet.append(["% Efectividad", "Brecha 97%", "Cliente", "ENTREGADA", "EN RUTA PARA SU ENTREGA", "Total"])
        sheet.append([None, None, "Dos", 4, 0, 4])
        sheet.append([None, None, "Uno", 3, 1, 4])
        sheet.append([None, None, "TOTAL", 7, 1, 8])
        for service in ("flex","ecommerce"):
            name = f"estados_cliente_{service}_2026-12-24_2100.xlsx"
            self.assertIs(r._verify_clients(book, data, service, name), sheet)
        with self.assertRaises(r.NightError):
            r._verify_clients(book, data, "flex", name)
        for cell, wrong in [("C2","Otro"),("D4",8),("E1","ARRIBADO")]:
            original = sheet[cell].value
            sheet[cell].value = wrong
            with self.assertRaises(r.NightError):
                r._verify_clients(book, data, "ecommerce", name)
            sheet[cell].value = original
        # Los mismos clientes y totales no alcanzan si cambiaron los estados.
        sheet["C2"], sheet["C3"] = "Uno", "Dos"
        with self.assertRaises(r.NightError):
            r._verify_clients(book, data, "ecommerce", name)

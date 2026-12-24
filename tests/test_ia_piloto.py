import asyncio
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch, AsyncMock

from app.ia import actions, planner, cloud


class IA(unittest.TestCase):
    def test_states(self):
        for text in ("Pasá a primera visita los pedidos en ruta de La Plata",
                     "Cambiá los pedidos en ruta de La Plata a primera visita"):
            o = planner.interpret(text)
            self.assertEqual((o["action"],o["source"],o["target"],o["city"]),("estado",70,127,"La Plata"))
        self.assertFalse(planner.interpret("No cambies los pedidos a entregado")["action"])
        self.assertFalse(planner.interpret("Cambiá los que están en ruta de La Plata")["target"])

    def test_areas(self):
        o = planner.interpret("Creame etiquetas de zona sur")
        self.assertEqual(o["action"],"etiquetas")
        self.assertTrue(actions.matches({"zona_destino":"SUR S3"},o))
        self.assertFalse(actions.matches({"zona_destino":"NORTE","domicilio":"Sur"},o))

    def test_fallback(self):
        with patch.object(cloud,"configured",return_value=True), patch.object(cloud,"chat",
             side_effect=[cloud.Unavailable(),cloud.Unavailable(),'{"accion":"buscar","ids":["543210"]}']) as fn:
            o = planner.interpret("Guía 123456",True)
            self.assertEqual(fn.call_count,3)
            self.assertEqual(o["ids"],["123456"])
            self.assertNotIn("123456",fn.call_args.args[0])

    def test_google_opt_in(self):
        with patch.object(cloud,"configured",return_value=True),patch.object(cloud,"chat",side_effect=cloud.Unavailable()),patch.object(cloud,"post") as api:
            self.assertRaises(ValueError,cloud.command,"hola")
            api.assert_not_called()
            api.return_value={"candidates":[{"content":{"parts":[{"text":"ok"}]}}]}
            self.assertEqual(cloud.command("hola",True)[0],"ok")

    def test_memory(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(planner,"memory_file",return_value=Path(tmp)/"m.json"):
            o = planner.interpret("Guía 123456")
            o.update(action="buscar")
            planner.remember("Guía 123456",o)
            self.assertEqual(planner.interpret("Guía 654321")["ids"],["654321"])
            self.assertEqual(planner.interpret("Guía 654321")["action"],"buscar")

    def test_report(self):
        o = planner.interpret("Haceme el reporte de las 21")
        o.update(day=actions.operation_date(),send=False)
        with patch.object(actions,"load_config",return_value={}),patch.object(actions,"clover",new_callable=AsyncMock) as count,patch.object(actions,"produce",new_callable=AsyncMock) as export:
            count.return_value=(1,0)
            self.assertRaises(ValueError,asyncio.run,actions.preview(o))
            count.return_value=(0,5)
            p = asyncio.run(actions.preview(o))
            export.assert_not_called()
            export.return_value=(Path("test.png"),"OK")
            asyncio.run(actions.execute(p,[0]))
            self.assertFalse(export.call_args.kwargs["send"])
            self.assertRaises(ValueError,asyncio.run,actions.execute(p,[0]))
            export.assert_awaited_once()

    def test_selected_only(self):
        o=planner.interpret("Pasá a primera visita los pedidos en ruta de La Plata")
        o["day"]=actions.operation_date()
        rows={g:dict(id=g,remito="R",servicio_codigo="FLEX",codigo_estado="RC",
                    fecha_ingreso_planta=o["day"].strftime("%d/%m/%Y")) for g in ["123456","654321"]}
        with patch.object(actions,"load_config",return_value={}),patch.object(actions,"shipments",return_value=(rows,{})),patch.object(actions,"change_states_v2",return_value=[]) as change:
            p=asyncio.run(actions.preview(o))
            change.assert_not_called()
            asyncio.run(actions.execute(p,[1]))
            self.assertEqual(change.call_args.args[1],[{"state_id":127,"identifiers":["654321"]}])

    def test_driver(self):
        o=planner.interpret("Mandale un mensaje al chofer de 123456")
        o.update(body="Pedido de prueba",day=actions.operation_date())
        rows={"123456":dict(guia="123456",distribuidor_nombre="Chofer Ejemplo",distribuidor_id="22",distribuidor_telefono="1111111111",chofer_verificado=True)}
        with patch.object(actions,"load_config",return_value={}),patch.object(actions,"shipments",return_value=({},rows)),patch.object(actions,"send_batch") as send,patch("app.mensajes_choferes.service.normalize_phone",return_value="prueba"):
            p=asyncio.run(actions.preview(o))
            self.assertEqual(p.items[0][1]["texto"],o["body"])
            send.assert_not_called()

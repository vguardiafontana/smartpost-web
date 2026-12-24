import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from app.ia import assistant as a


class AsistenteTest(unittest.TestCase):
    def setUp(self):
        for mock in (patch.object(a, "load_config", return_value={}),
                     patch.object(a.planner, "memories", return_value={})):
            mock.start()
            self.addCleanup(mock.stop)

    def test_denuncia_con_mensajes(self):
        plan = asyncio.run(a.prepare("Prepará la denuncia de las guías 1234567 1234568 y los mensajes para sellers"))
        self.assertEqual(plan.options["action"], "denuncia")
        self.assertEqual(plan.options["ids"], ["1234567", "1234568"])
        self.assertIn("No se presenta", a.summary(plan))
        self.assertFalse(plan.options["open_site"])
        self.assertTrue(plan.options["messages"])
        self.assertFalse(plan.used)
        a.claim(plan)
        with self.assertRaises(ValueError):
            a.claim(plan)

    def test_respaldo_si_cae_el_modelo(self):
        with patch.object(a.planner, "command", side_effect=TimeoutError):
            o = a.options("Haceme la denuncia de la guía 1234567 y abrí el sitio", True, True)
            self.assertEqual(o["action"], "denuncia")
            self.assertTrue(o["open_site"])

    def test_dictado(self):
        for text, action in [
            ("Quiero saber qué visitas no tienen foto", "fotos"),
            ("Abrí las denuncias descargadas", "descargas"),
            ("Abrí la página de denuncias", "sitio"),
            ("Desarchivá todos los chats", "unarchive"),
            ("Cuántos pedidos hay en la puerta", "conteo"),
            ("Buscá al distribuidor Juan Pérez", "distribuidor"),
            ("Exportá el Excel de Same Day en ruta", "ruta_sd"),
        ]:
            with self.subTest(text=text):
                self.assertEqual(a.options(text, False, False)["action"], action)

    def test_reporte_no_envia_por_defecto(self):
        for text, send in [("Haceme el reporte de las 23", False),
                           ("Generá reportes y visitas sin enviar", False),
                           ("Mandá el reporte de las 21", True)]:
            self.assertEqual(a.options(text, False, False)["send"], send)

    def test_no_mezcla_numeros(self):
        o = a.options("Mandale al chofer del pedido 1234567 diciendo llamá al 11112222",False,False)
        self.assertEqual(o["ids"], ["1234567"])
        self.assertEqual(o["body"], "llamá al 11112222")
        self.assertEqual(a.options("Haceme dos etiquetas del pedido 1234567",False,False)["qty"], 2)

    def test_sin_datos_o_negado(self):
        for text in ("Prepará una denuncia", "No cambies el pedido 1234567 a entregado",
                     "No mandes el reporte de las 21"):
            with self.assertRaises(ValueError):
                a.options(text, False, False)

    def test_buscar_solo_despues_de_confirmar(self):
        result = a.actions.Preview({}, {}, [("2085 · Ejemplo", None)])
        with patch.object(a.actions, "preview", new=AsyncMock(return_value=result)) as search:
            plan = asyncio.run(a.prepare("Buscá la guía 2085"))
            search.assert_not_awaited()
            self.assertIn("Ejemplo", asyncio.run(a.execute(plan))[0])
            with self.assertRaises(ValueError):
                asyncio.run(a.execute(plan))
            search.assert_awaited_once()

    def test_foto_solo_despues_de_confirmar(self):
        with patch.object(a, "read_photo", return_value="Ejemplo") as read, patch.object(a.cloud, "photo") as cloud:
            plan = asyncio.run(a.prepare("Transcribí la foto", photo="ejemplo.png"))
            read.assert_not_called()
            self.assertEqual(asyncio.run(a.execute(plan))[0], "Ejemplo")
            cloud.assert_not_called()

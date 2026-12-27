import asyncio
import unittest
from unittest.mock import AsyncMock, patch
from app.ia import actions, assistant, conversation, insights, planner


class Consultas(unittest.TestCase):
    def setUp(self):
        for mock in (patch.object(assistant, "load_config", return_value={}),
                     patch.object(actions, "load_config", return_value={}),
                     patch.object(planner, "memories", return_value={})):
            mock.start()
            self.addCleanup(mock.stop)
        self.rows = {str(n): dict(id=n, cliente="Tienda "+str(n%2), remito="R"+str(n),
            codigo_estado="RC", servicio_codigo="FLEX", zona_destino="SUR" if n<4 else "NORTE",
            domicilio="Calle privada", comprador_localidad="La Plata") for n in range(1,6)}

    def test_consultar_no_es_exportar(self):
        for text in ("Dame los pedidos en ruta", "Pasame los pedidos en ruta",
                     "Quiero ver los pedidos de Same Day en ruta", "Listame lo que está en reparto",
                     "Mostrame los pedidos en ruta sin generar reportes", "Los pedidos en ruta"):
            with self.subTest(text=text), patch.object(planner, "suggest", return_value=({"accion":"ruta_sd"},"modelo")):
                for online in (True, False):
                    o=assistant.options(text,online,False)
                    self.assertEqual((o["action"],o["source"],o["target"]),("buscar",70,None))
                    self.assertFalse(o["send"])
                    if "Same Day" in text:
                        self.assertEqual(o["service"],"SM")
                        self.assertFalse(o["seller"])

    def test_accion_explicita(self):
        for text,expected in [("Pasá la guía 1234567 a en ruta","estado"),
                              ("Exportá el Excel de Same Day en ruta","ruta_sd"),
                              ("Haceme el reporte de las 23","23"),
                              ("Mandá un mensaje al chofer de la guía 1234567 con prioridad","mensaje")]:
            self.assertEqual(assistant.options(text,False,False)["action"],expected)

    def test_lectura_y_preguntas(self):
        with patch.object(actions,"shipments",new=AsyncMock(return_value=(self.rows,{}))) as fetch, \
                patch.object(actions,"produce") as export, patch.object(actions,"change_states_v2") as change:
            plan=asyncio.run(conversation.respond("Pasame los pedidos en ruta"))
            self.assertIn("Solo lectura",assistant.summary(plan))
            fetch.assert_not_awaited()
            text,_=asyncio.run(assistant.execute(plan))
            self.assertIn("5 pedidos",text)
            def ask(prompt,snap):
                return asyncio.run(conversation.respond(prompt,snapshot=snap))
            counts=ask("De esos, ¿cuántos hay por seller?",plan.snapshot)
            self.assertIn("Tienda 1 · 3 (60.0%)",counts.text)
            filtered=ask("Solo los de zona sur",counts.selection)
            only=ask("Dame solo los números de guía",filtered.selection)
            self.assertEqual(only.text,"1\n2\n3")
            plan.snapshot.created-=901
            self.assertIn("15 minutos",ask("De esos, cuántos hay por seller",plan.snapshot).text)
            fetch.assert_awaited_once()
            change.assert_not_called()
            export.assert_not_called()

    def test_analisis_no_envia_filas(self):
        opts=assistant.options("Analizá los pedidos en ruta por zona",False,False)
        snap=insights.snapshot(self.rows,{},opts)
        with patch.object(conversation.cloud,"command",return_value=("Priorizar ZONA_1","modelo")) as command:
            text=insights.analyze(snap,opts,"¿Qué recomendas?",True,False)
            self.assertIn("Priorizar SUR",text)
            prompt=command.call_args.args[0]
            for forbidden in ("Tienda 1","Calle privada","La Plata","R5"):
                self.assertNotIn(forbidden,prompt)

    def test_varios_estados(self):
        opts=assistant.options("Quiero ver los pedidos en ruta y en la puerta por servicio",False,False)
        self.assertEqual(opts["sources"],(70,204))
        self.assertEqual(opts["groups"],("servicio",))
        for state in ("RC","ATD","POD"):
            self.assertEqual(actions.matches({"codigo_estado":state},opts),state!="POD")

    def test_modelo_interpreta_sin_copiar_filtros_ajenos(self):
        with patch.object(planner,"suggest",return_value=(
                {"accion":"buscar","origen":"ruta","agrupar":"seller,desconocido","vista":"ranking",
                 "localidad":"Ciudad inventada","seller":"Inventado"},"modelo")):
            o=assistant.options("¿Qué comercio concentra la mayor parte de los envíos en tránsito?",True,False)
            self.assertEqual((o["source"],o["groups"],o["view"]),(70,("seller",),"ranking"))
            self.assertFalse(o["seller"] or o["city"])

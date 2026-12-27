import asyncio
from datetime import date
import json
from unittest import TestCase
from unittest.mock import patch

from app.ia import assistant, cloud, conversation, insights, planner
from app.gui.ia_transcript import formatted


class Presentacion(TestCase):
    def setUp(self):
        self.rows = {
            "0066100":dict(cliente="Sol",comprador_apellido_nombre="Inés",remito="A01",
                           domicilio="Calle 8",comprador_localidad="Berisso",zona_destino="SUR S2"),
            "0066200":dict(cliente="Alba",comprador_apellido_nombre="Ana",remito="A02",
                           domicilio="Calle 9",comprador_localidad="La Plata",zona_destino="SUR S3")}
        for row in self.rows.values():
            row.update(codigo_estado="RC",servicio_codigo="FLEX")
        self.snap=insights.snapshot(self.rows,{},dict(day=date(2026,12,23),ids=[]))

    def test_listado_y_repreguntas_sin_consumo(self):
        with patch.object(cloud,"post",side_effect=AssertionError) as post, \
                patch.object(planner,"command",side_effect=AssertionError) as ai, \
                patch.object(assistant.actions,"shipments",return_value=(self.rows,{})) as shipments:
            plan=asyncio.run(conversation.respond("Decime los pedidos en ruta que haya ahora en flex",True,True))
            shipments.assert_not_awaited()
            text,_=asyncio.run(assistant.execute(plan))
            self.assertIn("Encontré 2 pedidos FLEX en ruta", text)
            self.assertEqual(text.count("FLEX"),1)
            self.assertIn("Guía\tSeller\tDestinatario\tDirección\tLocalidad", text)
            self.assertNotIn(" · A01",text)
            snap=plan.snapshot
            def ask(prompt):
                nonlocal snap
                reply=asyncio.run(conversation.respond(prompt,True,True,snapshot=snap))
                snap=reply.selection
                return reply.text
            text=ask("Pasámelos en una tabla con número, seller, dirección y cliente")
            self.assertIn("Guía\tSeller\tDirección\tDestinatario",text)
            text=ask("Ordenalos por seller")
            self.assertIn("Guía\tSeller\tDirección\tDestinatario",text)
            self.assertLess(text.index("Alba"),text.index("Sol"))
            self.assertEqual(ask("Dame solo los números que empiezan por 0066"),"0066200\n0066100")
            self.assertEqual(ask("Y el remito del primero"),"A02")
            shipments.assert_awaited_once()
            post.assert_not_called()
            ai.assert_not_called()

    def test_detalle_y_celdas_faltantes(self):
        self.snap.rows[0]["direccion"]=""
        text=insights.render(self.snap,dict(fields=("guia","direccion","seller")))
        self.assertIn("0066100\t—\tSol",text)
        self.assertIn("0066200\tCalle 9\tAlba",text)
        detail=asyncio.run(conversation.respond("Dame el detalle de cada uno",snapshot=self.snap))
        self.assertIn("Remito  ·  A01",detail.text)
        self.assertIn("Destinatario  ·  Inés",detail.text)

    def test_seguridad_formato(self):
        output=formatted("Guía\tSeller\n0066100\t<img src='x'>\n\n**Resumen**")
        self.assertIn("<table",output)
        self.assertNotIn("<img",output)
        self.assertIn("&lt;img",output)
        self.assertIn("<b>Resumen</b>",output)

    def test_esquema_y_esfuerzo(self):
        resp={"choices":[{"message":{"content":'{"accion":"buscar"}'},"finish_reason":"stop"}]}
        with patch.object(cloud,"post",return_value=resp) as post, patch.object(cloud,"configured",return_value=True):
            planner.suggest("Buscá el pedido 12341234 y mostrame el seller",False,True)
            sent=json.loads(post.call_args.args[1])
            self.assertTrue(sent["response_format"]["json_schema"]["strict"])
            self.assertEqual(sent["reasoning_effort"],"medium")
            self.assertNotIn("12341234",str(sent))
            self.assertLessEqual(sent["max_completion_tokens"],1536)

    def test_contexto_acotado(self):
        history=tuple((str(n)+"a"*700,str(n)+"b"*2000) for n in range(10))
        with patch.object(cloud,"command",return_value=("OK","simulado")) as api:
            conversation.chat("Compará estas opciones",history,True,False)
            self.assertLess(len(api.call_args.args[0]),5000)
            self.assertEqual(api.call_args.kwargs["effort"],"high")

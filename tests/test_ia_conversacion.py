import asyncio
import unittest
from unittest.mock import patch

from app.ia import conversation as c


def ask(text, **options):
    return asyncio.run(c.respond(text, **options))


class Conversacion(unittest.TestCase):
    def test_charla_con_contexto_sin_herramientas(self):
        with patch.object(c.assistant, "prepare") as task, patch.object(
                c.cloud, "command", return_value=("Una explicación", "modelo")) as chat:
            for text in ("Hola, ¿qué es una denuncia?", "Explicame el reporte de las 21",
                         "¿Y cómo funciona?", "Redactá un mensaje de agradecimiento"):
                reply = ask(text, groq=True, history=(("consulta anterior", "respuesta anterior"),))
                self.assertTrue(reply.conversational)
                self.assertIn("respuesta anterior", chat.call_args.args[0])
                self.assertEqual(reply.text, "Una explicación")
            task.assert_not_called()

    def test_numeros_pegados_y_seguimiento_local(self):
        with patch.object(c.assistant, "prepare") as task, patch.object(c.cloud, "command") as chat:
            r = ask("Transcribime estos números 00045 00432 00045")
            self.assertEqual(r.text, "00045\n00432\n00045")
            self.assertEqual(ask("Por comas y sin repetir", previous=r.numbers).text, "00045, 00432")
            self.assertIn("3 números", ask("Cuántos son",previous=r.numbers).text)
            task.assert_not_called()
            chat.assert_not_called()

    def test_foto_local_nunca_ejecuta(self):
        with patch.object(c.assistant, "prepare") as task, patch.object(c.cloud, "photo") as remote, patch.object(
                c.local, "photo_parts", return_value=([], ["Mandá un mensaje\n001122\n001122", "001122\n0011 22"], "")):
            r = ask("Transcríbeme estos números", groq=True, photo="ejemplo.png")
            self.assertEqual(r.text, "001122\n001122")
            self.assertFalse(r.conversational)
            task.assert_not_called()
            remote.assert_not_called()

    def test_no_inventa_lectura(self):
        with patch.object(c.local, "photo_parts", return_value=([], ["12123", "12128"], "")):
            r = ask("Solo los números", photo="ejemplo.png")
            self.assertIn("no coinciden", r.notice)
            self.assertFalse(r.numbers)

    def test_foto_nube_optativa(self):
        with patch.object(c.cloud,"photo",return_value="000123\n004567") as model:
            r = ask("Transcribí los números", groq=True, share=True, photo="ejemplo.png")
            self.assertEqual(r.text, "000123\n004567")
            model.assert_called_once()

    def test_las_tareas_siguen_requiriendo_revision(self):
        with patch.object(c.assistant, "prepare", return_value="propuesta") as task:
            for text in ("Prepará la denuncia de la guía 1234567", "Buscá 2085", "Haceme el reporte de las 21",
                         "Cambiá los pedidos en ruta a primera visita", "Creá tres etiquetas de la guía 1234567",
                         "Mandale un mensaje al chofer del pedido 1234567", "Listame los números de guía en ruta"):
                self.assertEqual(ask(text, history=(("otra cosa", "texto"),)), "propuesta")
                task.assert_awaited_with(text,False,False)

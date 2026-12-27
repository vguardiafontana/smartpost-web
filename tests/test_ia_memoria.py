import asyncio
import unittest
from datetime import date
from unittest.mock import patch

from app.ia import conversation as c, insights


class Memoria(unittest.TestCase):
    def setUp(self):
        self.guides = ["6611111","6622222","6633333","7744444"]
        self.rows = {g: dict(remito="66000"+str(i), distribuidor="Chofer "+str(i),
                             domicilio="Ejemplo 66789", codigo_estado="RC",
                             zona_destino="NORTE N1" if i==1 else "SUR S2")
                     for i,g in enumerate(self.guides,1)}
        self.snap = insights.snapshot(self.rows, {}, dict(day=date.today(), ids=[]))

    def ask(self, text, **kw):
        kw.setdefault("snapshot",self.snap)
        return asyncio.run(c.respond(text,**kw))

    def test_dictado_numeros_no_mezcla_otros_campos(self):
        text = "No, no, dame solo los números. Los números que empiezan por 66."
        with patch.object(c.assistant, "prepare") as external, patch.object(c.cloud, "command") as chat:
            answer = self.ask(text,groq=True)
            self.assertEqual(answer.text,"\n".join(self.guides[:3]))
            self.assertEqual(self.ask("Los que empiezan con 6622").text,"6622222")
            self.assertEqual(self.ask("Los que terminan en 11").text,"6611111")
            self.assertEqual(self.ask("Solo los remitos que empiezan por 66").text,"660001\n660002\n660003\n660004")
            self.assertIn("No encontré", self.ask("Solo los que empiezan por 55").text)
            external.assert_not_called()
            chat.assert_not_called()

    def test_preguntas_sucesivas_y_lista_original(self):
        filtered=self.ask("Y los de zona sur")
        self.assertIn("6622222",filtered.text)
        self.assertNotIn("6611111",filtered.text)
        opts=dict(snapshot=filtered.selection, selections=(self.snap,filtered.selection))
        self.assertEqual(self.ask("¿Quién es el chofer del primero?", **opts).text,"Chofer 2")
        self.assertEqual(self.ask("Solo los números que empiezan con 66",**opts).text,"6622222\n6633333")
        self.assertEqual(self.ask("Dame solo las guías de la lista original",**opts).text,"\n".join(self.guides))
        self.assertIn("6611111",self.ask("De la primera lista solo los números",**opts).text)
        self.assertEqual(self.ask("Separalos por comas",**opts).text,", ".join(self.guides[1:]))

    def test_memoria_historica_no_reconsulta(self):
        self.snap.created-=1000
        a=self.ask("Solo los números que empiecen por 66")
        self.assertIn("15 minutos",a.notice)
        self.assertEqual(a.text,"\n".join(self.guides[:3]))
        with patch.object(c.assistant,"prepare",return_value="propuesta") as prepare:
            self.assertEqual(self.ask("Buscá los pedidos en ruta de hoy"),"propuesta")
            self.assertEqual(self.ask("Pasá la guía 6611111 a primera visita"),"propuesta")
            self.assertEqual(prepare.await_count,2)

    def test_conversacion_y_foto(self):
        turns=(("La primera pregunta",c.Answer("Hola",True)),
               ("Transcribí la foto  ·  Foto",c.Answer("001 002 123", numbers=("001","002","123"))),
               ("Otra pregunta",c.Answer("Otra respuesta",True)))
        self.assertEqual(self.ask("¿Qué te pregunté antes?",turns=turns).text,"Otra pregunta")
        self.assertEqual(self.ask("Los números de la foto que empiezan por 00",turns=turns).text,"001\n002")
        with patch.object(c.cloud,"command", return_value=("Hola","modelo")) as chat:
            self.ask("Hola",groq=True,turns=turns)
            prompt=chat.call_args.args[0]
            self.assertNotIn("6611111",prompt)
            self.assertNotIn("Ejemplo 66789",prompt)

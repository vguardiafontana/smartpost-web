import asyncio
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock,patch
from types import SimpleNamespace

from app.ia import actions,planner,sellers,zones


class Sellers(unittest.TestCase):
    def test_search_text(self):
        for t in ["Buscame los pedidos del seller Envío Pack que figuren arribados",
                  "Buscame los arribados de Envio Pack","Buscame los pedidos de Envío Pack arribados"]:
            o=planner.interpret(t)
            self.assertEqual((o["seller"],o["action"],o["source"]),("ENVIO PACK","buscar",134))
        self.assertFalse(planner.interpret("Avisale al chofer que el cliente no recibió el pedido 123456")["seller"])

    def test_matches(self):
        o=planner.interpret("Buscame los pedidos del seller Envío Pack que figuren arribados")
        o["seller_id"]="191"
        self.assertTrue(actions.matches(dict(cliente_id=191,codigo_estado="ARRIBADO"),o))
        self.assertFalse(actions.matches(dict(cliente_id=89,codigo_estado="ARRIBADO"),o))
        self.assertFalse(actions.matches(dict(cliente_id=191,codigo_estado="RC"),o))

    def test_alias_and_approx(self):
        clients={"5":"FARMALAND SRL","7":"PINTURERIAS S.A."}
        cfg={"sellers":[{"seller":"Pinturerías del centro","cliente_id":7,"aliases":["PINTU"]}]}
        self.assertEqual(sellers.rank("Pintu",clients,cfg),("7",[]))
        self.assertEqual(sellers.rank("Farma landd",clients,cfg),(None,["5"]))
        self.assertEqual(sellers.rank("ZZZZZZZZ",clients,cfg),(None,[]))
        self.assertEqual(sellers.rank("Pintu",{"5":"Pintu SRL","7":"Pintu SA"},{}),(None,["5","7"]))

    def test_zone(self):
        o=planner.interpret("Pedido 123456, mandá un WhatsApp a la zona diciendo que se entregue con prioridad")
        self.assertEqual(o["action"],"zona")
        self.assertIn("prioridad",o["body"])
        self.assertEqual(o["ids"],["123456"])
        self.assertEqual(planner.interpret("Mandale un mensaje a la zona del pedido 123456 diciendo llamar al cliente al 1122334455")["ids"],["123456"])
        self.assertEqual(planner.interpret("Mandá un mensaje al chofer de zona sur del pedido 123456")["action"],"mensaje")

    def test_delivery(self):
        binding={"titulo":"Operaciones","cuenta":"test","jid":"a@g.us"}
        cfg={"whatsapp":{"baileys_groups":{"ia:zona:SUR":binding}}}
        p=actions.Preview(cfg,{"action":"zona","body":"Prioridad","day":actions.operation_date()})
        zones.add_messages(p,{"111111":{"zona_destino":"SUR S3"},"222222":{"zona_destino":"NORTE N1"},
                            "333333":{},"444444":{"zona":"SUR S2"}})
        self.assertEqual(len(p.items),1)
        self.assertEqual(len(p.warnings),2)
        self.assertNotIn("222222",p.items[0][0])
        self.assertIn("444444",p.items[0][0])
        wa=AsyncMock()
        wa.resolver_destino.return_value=SimpleNamespace(cuenta="test",tipo="grupo")
        wa.enviar_texto.return_value=SimpleNamespace(estado="sent")
        @asynccontextmanager
        async def op(*args,**kwargs):
            yield wa
        with patch.object(zones,"operacion",op),patch.object(zones,"load_config",return_value=cfg),patch.object(zones,"StateDB"),patch.object(zones,"resolve_path"),patch.object(zones,"esperar_turno"):
            asyncio.run(actions.execute(p,[0]))
            wa.enviar_texto.assert_awaited_once()
            self.assertEqual(wa.resolver_destino.call_args.args[0].rol,"ia:zona:SUR")
            self.assertRaises(ValueError,asyncio.run,actions.execute(p,[0]))

    def test_change_blocked(self):
        p=actions.Preview({},{"action":"zona","day":actions.operation_date()})
        p.items=[("demo",("SUR","texto"))]
        with patch.object(zones,"load_config",return_value={}),patch.object(zones,"operacion") as op:
            self.assertRaises(ValueError,asyncio.run,actions.execute(p,[0]))
            op.assert_not_called()

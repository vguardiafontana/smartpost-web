import asyncio
import logging
import pytest
from datetime import datetime
from unittest.mock import AsyncMock

from app.core.models import RunContext
from app.core.state import StateDB
from app.delivery import documents
from app.delivery.gateway import operacion
from app.delivery.report_delivery import send_reports
from app.delivery.types import DestinoResuelto, Resultado
from app.denuncias.whatsapp import send_denuncia_pdf


def test_report_retries_connection_failure_before_dispatch(tmp_path, monkeypatch):
    from app.delivery import report_delivery
    from app.delivery.baileys_engine import WhatsAppError
    monkeypatch.setenv('SMARTPOST_DATA_DIR', str(tmp_path))
    monkeypatch.setattr(documents, 'esperar_turno', AsyncMock())
    monkeypatch.setattr(report_delivery.asyncio, 'sleep', AsyncMock())
    class Flaky:
        name = 'baileys'
        calls = 0
        async def resolver_destino(self, destination):
            self.calls += 1
            if self.calls == 1:
                raise WhatsAppError('RECONNECTING', retryable=True)
            return DestinoResuelto('grupo', '1@g.us', destination.valor, 'cuenta', self.name)
        async def enviar_archivo(self, destination, path, *, nombre, mime, texto, id_envio, antes_de_enviar):
            antes_de_enviar()
            return Resultado('sent', id_envio)
    engine = Flaky()
    monkeypatch.setattr(report_delivery, 'operacion', lambda cfg, **kwargs: operacion(cfg, engine=engine, **kwargs))
    cfg = {'paths': {'logs': str(tmp_path)}, 'whatsapp': {'engine': 'baileys'},
           'sellers': [{'seller': 'Seller', 'whatsapp_group': 'Grupo'}]}
    report = tmp_path / 'reporte.xlsx'; report.write_bytes(b'reporte')
    run = RunContext('prueba', datetime(2026, 1, 1), tmp_path)
    state = StateDB(tmp_path / 'estado.sqlite')
    try:
        result = asyncio.run(send_reports(cfg, {'Seller': report}, state, run, logging.getLogger(__name__)))
        assert result[0]['status'] == 'sent'
        assert result[0]['retried'] is True
        assert engine.calls == 2
    finally:
        state.close()


def test_baileys_reconnects_saved_session_without_relinking(monkeypatch):
    from app.delivery.baileys_engine import BaileysEngine
    from app.delivery.types import EstadoSesion
    engine = BaileysEngine({})
    engine.estado = AsyncMock(side_effect=[
        EstadoSesion('baileys', 'bloqueado', codigo='RECONNECT_FAILED'),
        EstadoSesion('baileys', 'vinculado', cuenta='cuenta'),
    ])
    engine._call = AsyncMock()
    session = asyncio.run(engine._ready())
    assert session.estado == 'vinculado'
    engine._call.assert_awaited_once_with('session.reconnect')


def test_closed_bridge_retries_read_only_request(monkeypatch):
    from app.delivery import baileys_engine as module
    from app.delivery.baileys_process import BridgeError
    from types import SimpleNamespace
    engine = module.BaileysEngine({})
    broken = SimpleNamespace(call=AsyncMock(side_effect=BridgeError('BRIDGE_CLOSED', 'unknown')))
    recovered = SimpleNamespace(call=AsyncMock(return_value={'estado': 'vinculado'}))
    engine._client = AsyncMock(side_effect=[broken, recovered])
    closed = []
    monkeypatch.setattr(module, 'cerrar_puente', lambda expected=None: closed.append(expected is broken))
    assert asyncio.run(engine._call('session.status')) == {'estado': 'vinculado'}
    assert closed == [True]


def test_closed_bridge_never_retries_send(monkeypatch):
    from app.delivery import baileys_engine as module
    from app.delivery.baileys_process import BridgeError
    from types import SimpleNamespace
    engine = module.BaileysEngine({})
    broken = SimpleNamespace(call=AsyncMock(side_effect=BridgeError('BRIDGE_CLOSED', 'unknown')))
    engine._client = AsyncMock(return_value=broken)
    result = asyncio.run(engine._send('file.send', {}, 'id'))
    assert result.estado == 'unconfirmed'
    assert broken.call.await_count == 1


@pytest.mark.parametrize('interrupted', ['not_sent', 'unconfirmed'])
def test_report_retries_only_when_dispatch_was_ruled_out(tmp_path, monkeypatch, interrupted):
    from app.delivery import report_delivery
    from app.delivery.baileys_engine import BaileysEngine
    from app.delivery.baileys_process import BridgeError
    from types import SimpleNamespace

    monkeypatch.setenv('SMARTPOST_DATA_DIR', str(tmp_path))
    monkeypatch.setattr(documents, 'esperar_turno', AsyncMock())
    monkeypatch.setattr(report_delivery.asyncio, 'sleep', AsyncMock())
    cfg = {'paths': {'logs': str(tmp_path)}, 'whatsapp': {'engine': 'baileys'},
           'sellers': [{'seller': 'Seller', 'whatsapp_group': 'Grupo'}]}
    engine = BaileysEngine(cfg)
    engine.resolver_destino = AsyncMock(return_value=DestinoResuelto('grupo', '1@g.us', 'Grupo', 'cuenta', 'baileys'))
    client = SimpleNamespace(call=AsyncMock(return_value={'estado': 'sent'}))
    engine._client = AsyncMock(side_effect=[
        BridgeError('BRIDGE_CLOSED') if interrupted == 'not_sent' else
        SimpleNamespace(call=AsyncMock(side_effect=BridgeError('BRIDGE_TIMEOUT', 'unknown'))),
        client,
    ])
    monkeypatch.setattr(report_delivery, 'operacion', lambda cfg, **kwargs: operacion(cfg, engine=engine, **kwargs))
    report = tmp_path / 'reporte.xlsx'
    report.write_bytes(b'reporte')
    run = RunContext('test', datetime(2026, 1, 1), tmp_path)
    state = StateDB(tmp_path / 'estado.sqlite')
    try:
        rows = asyncio.run(send_reports(cfg, {'Seller': report}, state, run, logging.getLogger(__name__)))
        assert rows[0]['status'] == ('sent' if interrupted == 'not_sent' else 'unconfirmed')
        assert client.call.await_count == (1 if interrupted == 'not_sent' else 0)
    finally:
        state.close()


def test_text_retries_only_when_bridge_confirms_not_dispatched():
    from app.delivery.baileys_engine import BaileysEngine
    from app.delivery.types import DestinoResuelto, Resultado
    engine = BaileysEngine({})
    destination = DestinoResuelto('telefono', 'old', '+5491123456789', 'cuenta', 'baileys')
    replacement = DestinoResuelto('telefono', 'new', '+5491123456789', 'cuenta', 'baileys')
    engine._send = AsyncMock(side_effect=[Resultado('not_sent', 'id', codigo='DESTINATION_EXPIRED', reintentable=True), Resultado('sent', 'id')])
    engine.resolver_destino = AsyncMock(return_value=replacement)
    marked = []
    result = asyncio.run(engine.enviar_texto(destination, 'prueba', id_envio='id', antes_de_enviar=lambda: marked.append(True)))
    assert result.estado == 'sent' and engine._send.await_count == 2 and marked == [True]
    assert engine._send.await_args.args[1]['id_opaco'] == 'new'
    engine._send = AsyncMock(return_value=Resultado('unconfirmed', 'id'))
    engine.resolver_destino.reset_mock()
    result = asyncio.run(engine.enviar_texto(destination, 'prueba', id_envio='id', antes_de_enviar=lambda: None))
    assert result.estado == 'unconfirmed' and engine._send.await_count == 1
    engine.resolver_destino.assert_not_awaited()


def test_blocked_engine_is_recovered_without_relinking(monkeypatch):
    from app.delivery import baileys_engine as module
    from app.delivery.types import EstadoSesion
    engine = module.BaileysEngine({})
    engine.estado = AsyncMock(side_effect=[EstadoSesion('baileys', 'bloqueado', codigo='ENGINE_ERROR'),
                                           EstadoSesion('baileys', 'vinculado', cuenta='cuenta')])
    closed = []
    monkeypatch.setattr(module, 'cerrar_puente', lambda: closed.append(True))
    assert asyncio.run(engine._ready()).estado == 'vinculado'
    assert closed == [True]


@pytest.mark.parametrize('pilot', ['0', '1'])
def test_report_and_denuncia_preserve_group_order_caption_and_bytes(tmp_path, monkeypatch, pilot):
    from app.delivery import report_delivery
    from app.denuncias import whatsapp as denuncia

    monkeypatch.setenv("SMARTPOST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SMARTPOST_WA_PILOT", pilot)
    config = {
        "paths": {"logs": str(tmp_path / "logs")},
        "whatsapp": {"engine": "baileys", "performance": {"final_visitas_close_delay_ms": 0}},
        "visitas": {"whatsapp_group": "Visitas"},
        "sellers": [{"seller": "Seller", "whatsapp_group": "Seller reportes"}],
        "denuncias": {"whatsapp_group": "Denuncias general",
                      "seller_groups": [{"seller": "Seller", "whatsapp_group": "Seller denuncias"}]},
    }

    class Spy:
        name = "baileys"
        calls = []

        async def resolver_destino(self, destination):
            return DestinoResuelto("grupo", destination.rol + "@g.us", destination.valor, "cuenta", self.name)

        async def enviar_archivo(self, destination, path, *, nombre, mime, texto, id_envio, antes_de_enviar):
            antes_de_enviar()
            self.calls.append((destination.etiqueta, nombre, texto, path.read_bytes()))
            return Resultado("sent", id_envio)

    spy = Spy()
    monkeypatch.setattr(report_delivery, "operacion", lambda cfg, **kwargs: operacion(cfg, engine=spy, **kwargs))
    monkeypatch.setattr(denuncia, "operacion", lambda cfg, **kwargs: operacion(cfg, engine=spy, **kwargs))
    monkeypatch.setattr(documents, "esperar_turno", AsyncMock())
    report, visits, sameday, pdf = [tmp_path / name for name in
                                   ("seller.xlsx", "visitas.xlsx", "sameday.xlsx", "denuncia.pdf")]
    for path in (report, visits, sameday, pdf):
        path.write_bytes(path.name.encode())
    run = RunContext("test", datetime(2026, 11, 29), tmp_path)
    state = StateDB(tmp_path / "state.sqlite3")
    logger = logging.getLogger(__name__)
    try:
        result = asyncio.run(send_reports(config, {"Seller": report}, state, run, logger, visits, sameday))
        assert [row["seller"] for row in result] == ["Seller", "SAMEDAY EN RUTA", "VISITAS"]
        asyncio.run(send_denuncia_pdf(pdf, {"Seller": ["123"]}, config, state, run, logger))
    finally:
        state.close()
    assert [(call[0], call[1]) for call in spy.calls] == [
        ("Seller reportes", "seller.xlsx"), ("Visitas", "visitas.xlsx"), ("Visitas", "sameday.xlsx"),
        ("Denuncias general", "denuncia.pdf"), ("Seller denuncias", "denuncia.pdf"),
    ]
    assert [call[2] for call in spy.calls[1:4]] == ["", "", ""]
    assert "123" in spy.calls[-1][2]
    assert [call[-1] for call in spy.calls] == [call[1].encode() for call in spy.calls]


def test_pilot_dry_run_report_and_denuncia_never_send(tmp_path, monkeypatch):
    from app.delivery import report_delivery
    from app.denuncias import whatsapp as denuncia
    monkeypatch.setenv('SMARTPOST_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('SMARTPOST_WA_PILOT', '1')
    class NoSend:
        name = 'baileys'
        async def enviar_archivo(self, *args, **kwargs):
            pytest.fail('El modo de prueba no debe enviar archivos')
        async def resolver_destino(self, *args, **kwargs):
            pytest.fail('El modo de prueba no debe consultar destinos')
    engine = NoSend()
    monkeypatch.setattr(report_delivery, 'operacion', lambda cfg, **kwargs: operacion(cfg, engine=engine, **kwargs))
    monkeypatch.setattr(denuncia, 'operacion', lambda cfg, **kwargs: operacion(cfg, engine=engine, **kwargs))
    cfg = {'paths': {'logs': str(tmp_path)}, 'whatsapp': {'engine': 'baileys'},
           'sellers': [{'seller': 'Seller', 'whatsapp_group': 'Grupo'}],
           'denuncias': {'whatsapp_group': 'General'}}
    report = tmp_path / 'reporte.xlsx'; report.write_bytes(b'reporte de prueba')
    pdf = tmp_path / 'denuncia.pdf'; pdf.write_bytes(b'pdf de prueba')
    run = RunContext('prueba', datetime(2026, 1, 1), tmp_path, dry_run=True)
    state = StateDB(tmp_path / 'estado.sqlite')
    try:
        reports = asyncio.run(send_reports(cfg, {'Seller': report}, state, run, logging.getLogger(__name__)))
        complaints = asyncio.run(send_denuncia_pdf(pdf, {}, cfg, state, run, logging.getLogger(__name__)))
        assert reports[0]['status'] == 'preview_only'
        assert complaints[0]['status'] == 'preview_only'
    finally:
        state.close()

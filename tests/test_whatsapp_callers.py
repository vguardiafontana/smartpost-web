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

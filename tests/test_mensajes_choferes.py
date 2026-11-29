from datetime import datetime
import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest

from app.core.state import StateDB
from app.mensajes_choferes.service import DEFAULT_TEMPLATES, normalize_phone, prepare, render, send_batch


def row(guide='12345', phone='011 15 2345 6789', driver='12'):
    return {'entrada': guide, 'guia': guide, 'distribuidor_id': driver,
            'distribuidor_nombre': 'Chofer de ejemplo', 'distribuidor_telefono': phone,
            'telefono_fuente': 'ficha', 'chofer_verificado': True,
            'cliente': 'Cliente', 'domicilio': 'Calle 123', 'telefono': 'DATOS DEL COMPRADOR'}


def test_argentine_phone_and_grouping_do_not_use_buyer_number():
    assert normalize_phone('011 15 2345 6789') == '+5491123456789'
    with pytest.raises(ValueError): normalize_phone('123')
    drafts, problems = prepare([row(), row('67890')], DEFAULT_TEMPLATES[0])
    assert not problems and len(drafts) == 1
    assert drafts[0]['telefono'] == '+5491123456789'
    assert drafts[0]['guias'] == ['12345', '67890']
    assert '12345' in drafts[0]['texto'] and '67890' in drafts[0]['texto']
    assert 'DATOS DEL COMPRADOR' not in drafts[0]['texto']


def test_missing_identity_and_unsafe_variables_are_rejected():
    entry = row(); entry['chofer_verificado'] = False
    drafts, errors = prepare([entry], DEFAULT_TEMPLATES[0])
    assert drafts == [] and errors
    bad = dict(DEFAULT_TEMPLATES[0], individual='{guia.__class__}')
    with pytest.raises(ValueError): render(bad, [row()])


def test_simulated_batch_journals_and_stops_after_uncertain_result(tmp_path, monkeypatch):
    import app.delivery.gateway as gateway
    import app.delivery.whatsapp as whatsapp
    @asynccontextmanager
    async def fake_session(cfg, visible=True):
        yield SimpleNamespace(pages=[object()])
    monkeypatch.setattr(gateway, 'profile_session', fake_session)
    async def fake_send(page, phone, body, on_sending):
        on_sending()
        return {'status': 'unconfirmed', 'reason': 'Revisá el chat'}
    monkeypatch.setattr(gateway, 'enviar_texto', fake_send)
    monkeypatch.setattr(whatsapp, 'wait_until_logged_in', AsyncMock())
    drafts, _ = prepare([row(), row('88888', '011 15 3456 7890', '99')], DEFAULT_TEMPLATES[0])
    state = StateDB(tmp_path / 'state.sqlite')
    asyncio.run(send_batch({}, drafts, '+5491199999999', state))
    found = {r['id']: r['status'] for r in state.driver_history()}
    assert found[drafts[0]['id']] == 'unconfirmed'
    assert found[drafts[1]['id']] == 'pending'
    state.close()


def test_template_persistence_preserves_deleted_defaults():
    from app.mensajes_choferes.service import initial_templates
    assert len(initial_templates({})) == 2
    assert initial_templates({'mensajes_choferes': {'plantillas': []}}) == []


_qt_app = None


def test_user_verified_correction_and_preview(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    from app.gui.mensajes_choferes_page import DriverMessagesPage
    import app.gui.mensajes_choferes_page as module
    global _qt_app
    _qt_app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(module, 'load_config', lambda: {})
    page = DriverMessagesPage()
    entry = row(); entry['chofer_verificado'] = False
    page.search_done(True, [entry], '')
    assert page.orders.item(0, 5).checkState() == Qt.CheckState.Unchecked
    page.orders.item(0, 5).setCheckState(Qt.CheckState.Checked)
    page.generate()
    assert len(page.drafts) == 1
    page.preview.setPlainText('Mensaje revisado')
    assert page.drafts[0]['texto'] == 'Mensaje revisado'
    page.close()

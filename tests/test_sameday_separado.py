from copy import deepcopy

from app.reportes.filter_reports import report_run_config


def test_separa_sameday_sin_cambiar_la_configuracion_guardada():
    cfg = {'sellers': [{'seller': 'Seller', 'whatsapp_group': 'Grupo'}],
           'visitas': {'whatsapp_group': 'Grupo visitas'},
           'reportes_por_filtro': {'visitas': True, 'sameday': True,
                                    'custom': [{'name': 'Otro', 'enabled': True}]}}
    original = deepcopy(cfg)
    normal = report_run_config(cfg)
    solo_sameday = report_run_config(cfg, sameday_only=True)
    assert normal['sellers'] == cfg['sellers']
    assert normal['reportes_por_filtro'] == {'visitas': True, 'sameday': False, 'custom': [{'name': 'Otro', 'enabled': True}]}
    assert solo_sameday['sellers'] == []
    assert solo_sameday['reportes_por_filtro'] == {'visitas': False, 'sameday': True, 'custom': []}
    assert solo_sameday['visitas']['whatsapp_group'] == 'Grupo visitas'
    assert solo_sameday['_sameday_only'] is True
    assert cfg == original


def test_lote_sameday_no_descarga_sellers_ni_visitas(tmp_path, monkeypatch):
    import logging
    from datetime import datetime
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock
    from app.core.models import RunContext
    from app.pipeline import orchestrator

    cfg = report_run_config({'sellers': [{'seller': 'Seller'}],
        'visitas': {'enabled': True, 'whatsapp_group': 'Grupo visitas'},
        'app': {'archive_raw': False}, 'reportes': {'create_zip': False}}, True)
    run = RunContext('test', datetime(2026, 1, 1), tmp_path / 'work', dry_run=True)
    route = AsyncMock(return_value=SimpleNamespace(status='no_data', error=''))
    sellers = AsyncMock()
    send = AsyncMock(return_value=[])
    monkeypatch.setattr(orchestrator, 'download_all', sellers)
    monkeypatch.setattr(orchestrator, 'download_visits', route)
    monkeypatch.setattr(orchestrator, 'send_reports', send)
    monkeypatch.setattr(orchestrator, '_write_run_summary', lambda *_: None)
    monkeypatch.setattr(orchestrator, '_cleanup_old_archives', lambda *_: None)
    assert orchestrator.run_pipeline(cfg, run, MagicMock(), logging.getLogger(__name__)) == 0
    sellers.assert_not_awaited()
    assert route.await_count == 1 and route.await_args.kwargs['en_ruta_sameday'] is True
    assert send.await_args.kwargs['report_map'] == {}
    assert send.await_args.kwargs['visits_path'] is None

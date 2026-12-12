import logging
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import yaml

from app.core.config import _deep_merge
from app.core.models import RunContext
from app.pipeline import orchestrator
from app.reportes.desktop_sellers import apply_desktop_sellers


def test_pipeline_pasa_configuracion_y_archivos_en_su_orden(tmp_path, monkeypatch):
    cfg = {'sellers': [{'seller': 'Seller', 'whatsapp_group': 'Grupo'}],
           'visitas': {'enabled': False}, 'app': {'archive_raw': False}, 'reportes': {'create_zip': False}}
    raw = tmp_path / 'crudo.csv'; raw.write_text('prueba')
    report = tmp_path / 'reporte.xlsx'; report.write_bytes(b'prueba')
    run = RunContext('test', datetime(2026, 1, 1), tmp_path / 'trabajo', dry_run=True)
    monkeypatch.setattr(orchestrator, 'download_all', AsyncMock(return_value={
        'Seller': SimpleNamespace(status='downloaded', local_file=str(raw), error='')}))
    monkeypatch.setattr(orchestrator, 'process_batch', lambda *_: {'reports': {'Seller': str(report)}})
    send = AsyncMock(return_value=[{'seller': 'Seller', 'status': 'preview_only'}])
    monkeypatch.setattr(orchestrator, 'send_reports', send)
    monkeypatch.setattr(orchestrator, '_write_run_summary', lambda *_: None)
    monkeypatch.setattr(orchestrator, '_cleanup_old_archives', lambda *_: None)
    assert orchestrator.run_pipeline(cfg, run, MagicMock(), logging.getLogger(__name__)) == 0
    assert send.await_args.kwargs['cfg'] is cfg
    assert send.await_args.kwargs['report_map'] == {'Seller': Path(report)}


def test_configuracion_predeterminada_y_preferencias_existentes():
    cfg = yaml.safe_load(Path('config.default.yaml').read_text(encoding='utf-8'))
    rows = apply_desktop_sellers(cfg)['sellers']
    groups = {s['seller']: s['whatsapp_group'] for s in rows}
    assert groups == {
        'ENVIO PACK': 'ENVIO PACK// SMARTPOST', 'ZETABURGOS': 'Tienda objetos// Smart post',
        'GIANGIU': 'Full// flex  // Smart <> GIANGIU', 'ENOTEK': 'Casos / enotek - smartpost',
        'JAGUAR': 'Jaguar / Smart', 'FARMALAND': 'SmartPost // Farmaland',
        'ONECLICK': 'ONECLICK >< SMARTPOST', 'G-COMMERCE': 'Gcommerce // Smart Post',
        'PINTURERIAS MM / TIMARO': 'Pintureria MM/ SmartPost', 'TECNONUBEL': 'Tecnonubel/ SmartPost',
        'CLASS': 'Class / SmartPost', 'PINTURERIAS SAN ANTONIO': 'SmartPost // Pintureria San Antoni',
        'PINTURERIA MILCOLORES': 'Mil colores // SmartPost', 'APOLLO': 'Rainbow / APOLLO SRL / SMART POST',
        'MEGATEN': 'Megaten >< SmartPost',
        'FARMANOI': 'Farmanoi><SmartPost',
    }
    old = {'sellers': [{'seller': 'PERSONALIZADO', 'whatsapp_group': 'Mi grupo'}],
           'desktop_report_seller_overrides': []}
    merged = _deep_merge(cfg, old)
    assert apply_desktop_sellers(merged)['sellers'] == old['sellers']

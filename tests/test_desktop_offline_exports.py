import csv
import logging
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

from openpyxl import load_workbook, Workbook

from app.core.models import RunContext
from app.core.output_folders import new_export_batch, report_batch_dir
from app.procesamiento.processor import process_batch
from app.procesamiento.rules import EXPECTED_HEADERS
from app.procesamiento.io_sources import read_spreadsheet_portable
from app.visitas.excel import convert_visits_csv_to_xlsx


def test_offline_reports_keep_each_batch_and_cached_results(tmp_path, monkeypatch):
    import socket
    def no_network(*args, **kwargs):
        raise AssertionError('La conversión no debe usar internet')
    monkeypatch.setattr(socket, 'create_connection', no_network)
    monkeypatch.setattr(socket.socket, 'connect', no_network)
    root = Path(__file__).resolve().parents[1]
    cfg = {'paths': {'reports': str(tmp_path / 'reports'), 'prompt': str(root / 'assets/REGLAS_REPORTES.md'),
                     'template': str(root / 'assets/TEMPLATE_REPORTE.xlsx')},
           'sellers': [{'seller': 'ZETABURGOS', 'expected_empresa': 'ZETABURGOS SRL'}],
           'reportes': {'cache_enabled': False}}
    row = {'Nro Guia': '12345', 'Cliente': 'ZETABURGOS SRL', 'Estado': 'RC - EN RUTA PARA SU ENTREGA',
           'Remito': '001234', 'Servicio': 'FLEX', 'Destinatario': 'Prueba'}
    source = tmp_path / 'raw.csv'
    with source.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, EXPECTED_HEADERS, delimiter=';')
        writer.writeheader(); writer.writerow(row)
    for index in range(2):
        run = RunContext(f'run{index}', datetime(2026, 12, 15), tmp_path / f'work{index}', dry_run=index == 1)
        result = process_batch(cfg, run, MagicMock(), [source], {'ZETABURGOS'}, logging.getLogger('test'))
        assert not result['blocked'], result['blocked']
        report = Path(result['reports']['ZETABURGOS'])
        assert report.parent == report_batch_dir(cfg, run)
        wb = load_workbook(report, data_only=True)
        assert wb['REPORTE']['G2'].value == '001234'
        assert wb['REPORTE']['F2'].value == 'VISITA COORDINADA CON EL CLIENTE'
        wb.close()
        visits = convert_visits_csv_to_xlsx(cfg, run, source, logging.getLogger('test'))
        assert Path(visits['path']).parent == report.parent
    assert len(list((tmp_path / 'reports' / '15-12-2026').iterdir())) == 2


def test_xlsx_reader_preserves_padded_remito(tmp_path):
    file = tmp_path / 'input.xlsx'
    wb = Workbook(); ws = wb.active
    ws.append(EXPECTED_HEADERS)
    ws.append([123 if h == 'Remito' else 'X' for h in EXPECTED_HEADERS])
    ws.cell(2, EXPECTED_HEADERS.index('Remito') + 1).number_format = '000000'
    wb.save(file)
    headers, rows = read_spreadsheet_portable(file)
    assert rows[0][headers.index('Remito')] == '000123'


def test_four_label_batches_same_date(tmp_path, monkeypatch):
    import app.core.output_folders as mod
    monkeypatch.setattr(mod, 'business_now', lambda: datetime(2026, 12, 15, 23, 0))
    batches = [new_export_batch(tmp_path, 'Etiquetas') for _ in range(4)]
    assert len(set(batches)) == 4
    assert all(p.parent == tmp_path / '15-12-2026' and p.is_dir() for p in batches)


def test_denuncias_history_keeps_old_and_dated_pdfs(tmp_path):
    from app.denuncias.history import downloaded_reports
    old = tmp_path / 'anterior.pdf'; old.write_bytes(b'%PDF-')
    new = new_export_batch(tmp_path, 'Denuncia') / 'nueva.pdf'
    new.write_bytes(b'%PDF-')
    assert {Path(x['pdf']) for x in downloaded_reports(tmp_path)} == {old, new}

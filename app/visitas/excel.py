"""Motor de VISITAS de escritorio, sin Microsoft Excel."""
from pathlib import Path

from app.core.output_folders import report_batch_dir
from app.visitas.portable_excel import convert_visits_csv_to_xlsx_portable


def convert_visits_csv_to_xlsx(cfg, run, csv_path: Path, logger, sameday_only=False, service_filter=''):
    return convert_visits_csv_to_xlsx_portable(
        cfg, run, csv_path, logger, sameday_only=sameday_only,
        service_filter=service_filter, output_dir=report_batch_dir(cfg, run))

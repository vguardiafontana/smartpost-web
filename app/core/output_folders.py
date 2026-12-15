"""Carpetas de exportación por fecha operativa y ejecución."""
from pathlib import Path
from uuid import uuid4

from app.core.dates import business_now
from app.core.config import resolve_path


def report_batch_dir(cfg, run) -> Path:
    # Las pruebas quedan junto a los reportes reales, distinguidas por nombre.
    kind = 'Prueba' if run.dry_run else ('SAMEDAY' if cfg.get('_sameday_only') else 'Reportes')
    return resolve_path(cfg, 'reports') / run.date_ddmmyyyy / f'{kind}_{run.run_id}'


def new_export_batch(root: Path, kind: str) -> Path:
    now = business_now()
    folder = Path(root) / now.strftime('%d-%m-%Y') / f'{kind}_{now:%H-%M-%S}_{uuid4().hex[:8]}'
    folder.mkdir(parents=True, exist_ok=False)
    return folder

"""Creación de etiquetas en segundo plano con resultados parciales persistentes."""
import asyncio
import json
import logging
import os
import threading
import time
import uuid
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlsplit

from app.core.config import load_config, resolve_path
from app.etiquetas.preparacion import altura_valida, cantidad_etiquetas
from app.etiquetas.service import ErrorEtiqueta, crear_etiquetas, url_etiquetas
from app.web.report_jobs import _FileReportStore, _PostgresReportStore


class LabelSearchJobs:
    """Ejecuta consultas de solo lectura sin mantener abierta la solicitud web."""

    def __init__(self, runner):
        self.runner = runner
        self.jobs = {}
        self.lock = threading.Lock()

    def create(self, request_id, identifiers):
        job_id = request_id.hex
        with self.lock:
            cutoff = time.monotonic() - 900
            self.jobs = {key: job for key, job in self.jobs.items()
                         if job['status'] == 'running' or job['updated'] >= cutoff}
            job = self.jobs.get(job_id)
            if job is not None:
                if job['identifiers'] != identifiers:
                    raise ValueError('Esa búsqueda ya corresponde a otros pedidos.')
                return self._public(job)
            for active in self.jobs.values():
                if active['status'] == 'running':
                    if active['identifiers'] == identifiers:
                        return self._public(active)
                    raise ValueError('Ya hay otra búsqueda de etiquetas en curso. Esperá a que termine.')
            while len(self.jobs) >= 8:
                self.jobs.pop(next(iter(self.jobs)))
            job = dict(id=job_id, status='running', identifiers=list(identifiers), updated=time.monotonic(),
                       message='Buscando pedidos en Epresis. Si hay otra operación en curso, la consulta espera su turno.')
            self.jobs[job_id] = job
            threading.Thread(target=self._run, args=(job_id, list(identifiers)), daemon=True).start()
            return self._public(job)

    def get(self, job_id):
        with self.lock:
            job = self.jobs.get(job_id)
            return self._public(job) if job is not None else None

    @staticmethod
    def _public(job):
        return {key: value for key, value in job.items() if key not in {'identifiers', 'updated'}}

    def _run(self, job_id, identifiers):
        try:
            result = dict(status='completed', rows=self.runner(identifiers))
        except Exception:
            logging.getLogger(__name__).exception('Falló búsqueda de etiquetas %s', job_id)
            result = dict(status='failed',
                          message=f'No pude completar la consulta en Epresis. Código de búsqueda {job_id[:8]}.')
        with self.lock:
            self.jobs[job_id].update(result, updated=time.monotonic())


class _PostgresLabelStore(_PostgresReportStore):
    def _init(self):
        super()._init()
        with self._connect() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS smartpost_label_jobs (id TEXT PRIMARY KEY, payload JSONB NOT NULL)')
            conn.commit()

    def get(self, job_id):
        with self._connect() as conn:
            row = conn.execute('SELECT payload FROM smartpost_label_jobs WHERE id=%s', (job_id,)).fetchone()
        return dict(row[0]) if row and isinstance(row[0], dict) else json.loads(row[0]) if row else None

    def save(self, job):
        with self._connect() as conn:
            conn.execute('INSERT INTO smartpost_label_jobs(id,payload) VALUES(%s,%s::jsonb) ON CONFLICT(id) DO UPDATE SET payload=EXCLUDED.payload',
                         (job['id'], json.dumps(job, ensure_ascii=False)))
            conn.commit()

    def active(self):
        with self._connect() as conn:
            rows = conn.execute("SELECT payload FROM smartpost_label_jobs WHERE payload->>'status' IN ('queued','running')").fetchall()
        return [dict(row[0]) if isinstance(row[0], dict) else json.loads(row[0]) for row in rows]


class LabelJobs:
    def __init__(self, operation_lock, runner=None, store=None):
        self.operation_lock = operation_lock
        self.lock = threading.RLock()
        self.runner = runner or self._create
        database = (os.environ.get('DATABASE_URL') or '').strip()
        self.store = store or (_PostgresLabelStore(database) if database else
                               _FileReportStore(resolve_path(load_config(), 'logs') / 'web_label_jobs'))
        for job in self.store.active():
            job.update(status='interrupted', message='El servidor se reinició. Revisá en Epresis antes de volver a crear las guías pendientes.')
            self.store.save(job)

    def _create(self, job, progress, created, result):
        cfg = load_config()
        folder = resolve_path(cfg, 'work') / ('etiquetas-web-' + job['id'])
        folder.mkdir(parents=True, exist_ok=True)
        pedidos = [
            {**pedido, 'cantidad': cantidad_etiquetas(pedido.get('cantidad')),
             'altura': altura_valida(pedido.get('altura')) or '0'}
            for pedido in job['pedidos']
        ]
        return asyncio.run(crear_etiquetas(cfg, pedidos, folder, progress, on_created=created, on_result=result,
                                          reutilizar=True))

    def _save(self, job):
        self.store.save(job)

    def create(self, request_id, pedidos):
        job_id = uuid.UUID(str(request_id)).hex
        with self.lock:
            existing = self.store.get(job_id)
            if existing:
                if existing['pedidos'] != pedidos:
                    raise ValueError('Esta solicitud ya corresponde a otros pedidos.')
                return self.public(existing)
            job = {'id': job_id, 'status': 'queued', 'pedidos': deepcopy(pedidos), 'results': [],
                   'message': 'Esperando turno para crear las etiquetas…', 'error': ''}
            self._save(job)
            threading.Thread(target=self._run, args=(job_id,), daemon=True).start()
            return self.public(job)

    @staticmethod
    def public(job):
        if not job:
            return None
        return {key: deepcopy(value) for key, value in job.items() if key != 'pedidos'}

    def get(self, job_id):
        with self.lock:
            return self.public(self.store.get(job_id))

    def download(self, job_id, artifact_id):
        with self.lock:
            job = self.store.get(job_id)
            item = next((item for item in (job or {}).get('results', []) if item.get('artifact_id') == artifact_id), None)
            if not item:
                return None, None
            return f'etiqueta_{int(item["guia"])}.png', self.store.get_artifact(job_id, artifact_id)

    def _run(self, job_id):
        def update(**values):
            with self.lock:
                job = self.store.get(job_id)
                job.update(values)
                self._save(job)

        def record(item):
            with self.lock:
                job = self.store.get(job_id)
                rows = job['results']
                row = next((row for row in rows if row['guia'] == item['guia']), None)
                if row is None:
                    row = {'guia': item['guia'], 'remito': item['remito'], 'url': item['url']}
                    rows.append(row)
                if item.get('existente'):
                    row['existente'] = True
                if item.get('png'):
                    artifact_id = uuid.uuid4().hex
                    try:
                        data = Path(item['png']).read_bytes()
                        self.store.put_artifact(job_id, {'id': artifact_id, 'filename': 'etiqueta_' + item['guia'] + '.png',
                                                         'content_type': 'image/png'}, data)
                    except Exception:
                        logging.getLogger(__name__).exception('No pude almacenar el PNG de la guía %s', item['guia'])
                        row['png_error'] = 'No pude guardar el PNG. Abrí la etiqueta en Epresis desde el enlace.'
                    else:
                        row['artifact_id'] = artifact_id
                        row.pop('png_error', None)
                if item.get('png_error'):
                    row['png_error'] = item['png_error']
                origin = urlsplit(item['url'])
                job['url_todas'] = url_etiquetas(f'{origin.scheme}://{origin.netloc}', [entry['guia'] for entry in rows])
                self._save(job)

        try:
            with self.operation_lock:
                update(status='running', message='Creando etiquetas…')
                with self.lock:
                    job = self.store.get(job_id)
                self.runner(job, lambda message: update(message=message), record, record)
                with self.lock:
                    job = self.store.get(job_id)
                    job.update(status='completed', message='Etiquetas listas.')
                    self._save(job)
        except ErrorEtiqueta as exc:
            update(status='failed', message='No se pudo completar el lote.', error=str(exc)[:600])
        except Exception as exc:
            update(status='failed', message='La creación se interrumpió. Revisá las guías creadas antes de reintentar.', error=str(exc)[:600])

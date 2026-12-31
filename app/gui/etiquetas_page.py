"""Preparación y creación de etiquetas para guías existentes."""
from __future__ import annotations

import asyncio
import json
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, QThread, Signal, Slot, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QTextEdit, QPushButton,
                               QTableWidgetItem, QHeaderView, QMessageBox)

from app.gui.copyable import CopyableTableWidget
from app.cambio_estado.service import extract_identifiers
from app.core.config import load_config
from app.core.runtime_paths import data_root
from app.core.output_folders import new_export_batch
from app.etiquetas.preparacion import altura_valida, cantidad_etiquetas, direccion_etiqueta
from app.gui.workers import BusquedaGuiasWorker
from app.gui.splitters import panel_splitter


class CrearWorker(QObject):
    progress = Signal(str)
    finished = Signal(bool, object, str)

    def __init__(self, pedidos, carpeta):
        super().__init__()
        self.pedidos, self.carpeta = pedidos, carpeta

    @Slot()
    def run(self):
        created = {}

        def record(item):
            created[item['remito']] = item
            # Guardar también los enlaces cuando Epresis creó la guía pero el PNG falla.
            target = Path(self.carpeta) / 'etiquetas.json'
            temporary = target.with_suffix('.tmp')
            temporary.write_text(json.dumps(list(created.values()), ensure_ascii=False, indent=2), encoding='utf-8')
            temporary.replace(target)

        try:
            from app.etiquetas.service import crear_etiquetas
            result = asyncio.run(crear_etiquetas(load_config(), self.pedidos, self.carpeta, self.progress.emit,
                                                 on_created=record, on_result=record, reutilizar=True))
            self.finished.emit(True, result, '')
        except Exception as exc:
            self.finished.emit(False, list(created.values()), str(exc) or 'No pude crear las etiquetas.')


class EtiquetasPage(QWidget):
    back_requested = Signal()
    COLUMNS = [('entrada', 'Pedido'), ('remito', 'Remito original'), ('cliente', 'Cliente'),
               ('cantidad', 'Cantidad'), ('destinatario', 'Destinatario'), ('calle', 'Calle'),
               ('altura', 'Altura'), ('piso', 'Piso'), ('dpto', 'Depto.'),
               ('localidad', 'Localidad'), ('provincia', 'Provincia'), ('codigo_postal', 'CP'),
               ('telefono', 'Teléfono'), ('email', 'Email')]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.thread = self.worker = None
        self.rows = []
        self.carpeta = data_root() / 'output' / 'etiquetas'
        layout = QVBoxLayout(self)
        title = QHBoxLayout()
        back = QPushButton('← Inicio'); back.clicked.connect(self.back_requested.emit)
        title.addWidget(back); title.addWidget(QLabel('Creación de etiquetas')); title.addStretch()
        layout.addLayout(title)
        hint = QLabel('Ingresá guías, remitos o guías agente. Buscá los pedidos y elegí cuántas etiquetas necesitás para cada uno.')
        hint.setWordWrap(True); layout.addWidget(hint)
        panels = panel_splitter(); layout.addWidget(panels, 1)
        search_panel = QWidget(); search_layout = QVBoxLayout(search_panel)
        search_layout.setContentsMargins(0, 0, 0, 0)
        self.input = QTextEdit(); self.input.setPlaceholderText('Pegá uno o varios números de pedido')
        search_layout.addWidget(self.input)
        actions = QHBoxLayout()
        self.search = QPushButton('Buscar pedidos'); self.search.clicked.connect(self.buscar); actions.addWidget(self.search)
        self.open_folder = QPushButton('Abrir carpeta de etiquetas'); self.open_folder.clicked.connect(self.abrir_carpeta); actions.addWidget(self.open_folder)
        actions.addStretch(); search_layout.addLayout(actions); panels.addWidget(search_panel)
        self.table = CopyableTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels([label for _, label in self.COLUMNS])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.setHorizontalScrollMode(CopyableTableWidget.ScrollMode.ScrollPerPixel)
        panels.addWidget(self.table); panels.setSizes([150, 450])
        self.status = QLabel('Buscá un pedido para comenzar.'); self.status.setWordWrap(True); layout.addWidget(self.status)
        self.links = QLabel()
        self.links.setWordWrap(True)
        self.links.setOpenExternalLinks(True)
        layout.addWidget(self.links)
        self.create = QPushButton('Crear etiquetas PNG'); self.create.setProperty('primary', True)
        self.create.setEnabled(False); self.create.clicked.connect(self.crear); layout.addWidget(self.create)

    def _start(self, worker, finish):
        self.thread = QThread(self); self.worker = worker; worker.moveToThread(self.thread)
        self.thread.started.connect(worker.run); worker.finished.connect(finish); worker.finished.connect(self.thread.quit)
        self.thread.finished.connect(worker.deleteLater); self.thread.finished.connect(self.thread.deleteLater)
        self.thread.finished.connect(self._clear); self.thread.start()
        self.search.setEnabled(False); self.create.setEnabled(False)

    def _clear(self):
        self.thread = self.worker = None
        self.search.setEnabled(True); self.create.setEnabled(bool(self.rows))

    def buscar(self):
        if self.thread:
            return
        identifiers = extract_identifiers(self.input.toPlainText())
        if not identifiers:
            QMessageBox.warning(self, 'Faltan pedidos', 'Ingresá al menos una guía, remito o guía agente.')
            return
        self.rows = []; self.table.setRowCount(0)
        self.status.setText('Buscando pedidos en Epresis…')
        self.links.clear()
        self._start(BusquedaGuiasWorker(identifiers, for_labels=True), self.buscado)

    def buscado(self, ok, rows, error):
        if not ok:
            self.status.setText('No pude buscar los pedidos. Revisá la conexión de Epresis.')
            return
        problems = []
        self.rows = []
        for source in rows or []:
            if source.get('error'):
                problems.append(f"{source.get('entrada', 'Pedido')}: {source['error']}")
                continue
            row = dict(source); row['cantidad'] = 1
            row['calle'], row['altura'] = direccion_etiqueta(row.get('calle'), row.get('altura'), row.get('domicilio'))
            self.rows.append(row)
        self.table.setRowCount(len(self.rows))
        for index, row in enumerate(self.rows):
            for col, (key, _) in enumerate(self.COLUMNS):
                self.table.setItem(index, col, QTableWidgetItem(str(row.get(key) or '')))
        self.table.resizeColumnsToContents()
        text = f'{len(self.rows)} pedido(s) encontrados. Revisá los datos y la cantidad.'
        self.status.setText(text + ('\n' + '\n'.join(problems) if problems else ''))

    def crear(self):
        if self.thread:
            return
        pedidos = []
        for index, original in enumerate(self.rows):
            item = dict(original)
            for col, (key, _) in enumerate(self.COLUMNS):
                item[key] = self.table.item(index, col).text().strip()
            if item['cliente'] != str(original.get('cliente') or ''):
                item['cliente_id'] = ''
            try:
                item['cantidad'] = cantidad_etiquetas(item['cantidad'])
                if item['cantidad'] < 1 or item['cantidad'] > 100:
                    raise ValueError()
            except ValueError:
                QMessageBox.warning(self, 'Cantidad inválida', 'Ingresá entre 1 y 100 etiquetas por pedido.')
                return
            if item['altura'] and not altura_valida(item['altura']):
                QMessageBox.warning(self, 'Altura inválida', f'Revisá la altura en la fila {index + 1}.')
                return
            fields = (('remito', 'remito original'), ('cliente', 'cliente'), ('calle', 'calle'),
                      ('destinatario', 'destinatario'), ('provincia', 'provincia'),
                      ('localidad', 'localidad'), ('codigo_postal', 'código postal'))
            missing = [label for key, label in fields if not item.get(key)]
            if missing:
                QMessageBox.warning(self, 'Faltan datos', f"Completá {', '.join(missing)} en la fila {index + 1}.")
                return
            pedidos.append(item)
        if not pedidos:
            return
        self.links.clear()
        self.status.setText('Preparando etiquetas…')
        try:
            folder = new_export_batch(self.carpeta, 'Etiquetas')
        except OSError as exc:
            QMessageBox.warning(self, 'Carpeta de etiquetas', f'No pude crear la carpeta: {exc}')
            return
        worker = CrearWorker(pedidos, folder)
        worker.progress.connect(self.status.setText)
        self._start(worker, self.creado)

    def creado(self, ok, result, error):
        missing = [item for item in result if not item.get('png')]
        links = []
        if len(result) > 1:
            from app.etiquetas.service import url_etiquetas
            origin = urlsplit(result[0]['url'])
            combined = url_etiquetas(f'{origin.scheme}://{origin.netloc}', [item['guia'] for item in result])
            links.append(f'<a href="{escape(combined)}">Abrir todas en Epresis</a>')
        for item in result:
            suffix = ' · ya existía' if item.get('existente') else ''
            links.append(f'<a href="{escape(item["url"])}">{escape(item["remito"])}</a>{suffix}')
        self.links.setText(' &nbsp; '.join(links))
        if ok:
            existing = sum(bool(item.get('existente')) for item in result)
            self.status.setText(f'{len(result) - existing} etiqueta(s) nueva(s), {existing} existente(s), {len(missing)} sin PNG.')
            if missing:
                QMessageBox.warning(self, 'Etiquetas sin PNG', 'Podés abrir las etiquetas desde el módulo.\n\n' +
                                    '\n'.join(f"{item['remito']}: {item.get('png_error', 'No pude guardar la imagen.')}"
                                              for item in missing))
        else:
            details = error
            if result:
                details += '\n\nGuías ya creadas (no vuelvas a crearlas):\n' + '\n'.join(item['url'] for item in result)
            self.status.setText(details)
            QMessageBox.warning(self, 'No se completó la creación', details)

    def abrir_carpeta(self):
        Path(self.carpeta).mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.carpeta)))

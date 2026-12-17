"""Preparación y revisión de mensajes para choferes."""
from __future__ import annotations

import asyncio
import logging
import threading
import traceback
from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QTextEdit, QLineEdit, QComboBox, QListWidget, QMessageBox, QInputDialog, QToolButton, QMenu, QTableWidgetItem, QHeaderView, QAbstractItemView)
from PySide6.QtCore import Qt
from app.cambio_estado.service import extract_identifiers
from app.core.config import load_config, resolve_path
from app.core.state import StateDB
from app.gui.workers import BusquedaGuiasWorker
from app.gui.busqueda_guias_page import BusquedaGuiasPage, CopyableTableWidget
from app.gui.message_templates_dialog import MessageTemplatesDialog
from app.gui.splitters import panel_splitter
from app.mensajes_choferes.service import ensure_visit_template, initial_templates, prepare, send_batch


class SendWorker(QObject):
    progress = Signal(int, object)
    finished = Signal(bool, str)
    def __init__(self, drafts, account, parent=None):
        super().__init__(parent); self.drafts = drafts; self.account = account
    @Slot()
    def run(self):
        state = None
        try:
            cfg = load_config(); state = StateDB(resolve_path(cfg, 'state_db'))
            asyncio.run(send_batch(cfg, self.drafts, self.account, state, self.progress.emit))
            self.finished.emit(True, '')
        except Exception as exc:
            logging.exception('Error al enviar mensajes a choferes')
            self.finished.emit(False, str(exc) or 'No se pudo completar el envío.')
        finally:
            if state: state.close()


class DriverMessagesPage(QWidget):
    back_requested = Signal()
    def __init__(self, parent=None):
        super().__init__(parent)
        self.thread = None; self.worker = None; self.rows = []; self.drafts = []; self.current = -1
        self._message_edits = {}
        layout = QVBoxLayout(self)
        top = QHBoxLayout(); back = QPushButton('← Inicio'); back.clicked.connect(self.back_requested.emit); top.addWidget(back)
        top.addWidget(QLabel('Mensajes a choferes')); top.addStretch(); layout.addLayout(top)
        self.input = QLineEdit()
        self.input.setPlaceholderText('Ingresá uno o varios números de guía o pedido')
        layout.addWidget(self.input)
        self.search = QPushButton('Buscar pedido')
        self.search.setProperty('primary', True)
        self.search.clicked.connect(self.search_orders)
        layout.addWidget(self.search)

        layout.addWidget(QLabel('Tipo de mensaje'))
        template_row = QHBoxLayout()
        self.templates = QComboBox()
        self.templates.currentIndexChanged.connect(self.template_changed)
        template_row.addWidget(self.templates, 1)
        self.manage_button = QPushButton('Crear o editar mensajes')
        self.manage_button.clicked.connect(self.manage_templates)
        template_row.addWidget(self.manage_button)
        layout.addLayout(template_row)

        self.status = QLabel('Ingresá un pedido para comenzar.')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        panels = panel_splitter(); layout.addWidget(panels, 1)
        orders_panel = QWidget(); orders_layout = QVBoxLayout(orders_panel)
        orders_layout.setContentsMargins(0, 0, 0, 0)
        orders_layout.addWidget(QLabel('Datos del pedido'))
        self.columns = [('entrada', 'Pedido', 120), ('distribuidor_id', 'ID chofer', 110)] + [
            column for column in BusquedaGuiasPage.COLUMNS if column[0] != '__action__'
        ]
        self.orders = CopyableTableWidget(0, len(self.columns))
        self.orders.setHorizontalHeaderLabels([label for _, label, _ in self.columns])
        self.orders.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.orders.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.orders.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.orders.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.orders.verticalHeader().setVisible(False)
        self.orders.setMinimumHeight(100)
        for index, (_, _, width) in enumerate(self.columns):
            self.orders.setColumnWidth(index, width)
        orders_layout.addWidget(self.orders, 1)
        phone_row = QHBoxLayout()
        phone_row.addWidget(QLabel('WhatsApp del chofer:'))
        self.phone_choice = QComboBox()
        self.phone_choice.currentIndexChanged.connect(self.phone_choice_changed)
        phone_row.addWidget(self.phone_choice, 1)
        self.driver_phone = QLineEdit()
        self.driver_phone.setPlaceholderText('Ingresá o corregí el número del chofer')
        self.driver_phone.setEnabled(False)
        self.driver_phone.textEdited.connect(self.phone_changed)
        phone_row.addWidget(self.driver_phone, 1)
        orders_layout.addLayout(phone_row)
        self.orders.itemSelectionChanged.connect(self.order_selected)
        self.list = QListWidget()
        self.list.setMaximumHeight(105)
        self.list.currentRowChanged.connect(self.select_draft)
        self.list.hide()
        orders_layout.addWidget(self.list)
        panels.addWidget(orders_panel)
        preview_panel = QWidget(); preview_layout = QVBoxLayout(preview_panel)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_layout.addWidget(QLabel('Revisá o editá el mensaje'))
        self.preview = QTextEdit()
        self.preview.setPlaceholderText('El mensaje aparecerá después de buscar el pedido.')
        self.preview.textChanged.connect(self.save_preview)
        preview_layout.addWidget(self.preview, 1)
        panels.addWidget(preview_panel); panels.setSizes([260, 220])
        self.send = QPushButton('Enviar mensaje')
        self.send.setProperty('primary', True)
        self.send.setEnabled(False)
        self.send.clicked.connect(self.confirm_send)
        layout.addWidget(self.send)
        self.reload_templates()

    def reload_templates(self):
        cfg = load_config()
        ensure_visit_template(cfg)
        self.template_data = initial_templates(cfg); self.templates.clear()
        self.templates.addItems([item['nombre'] for item in self.template_data])

    def manage_templates(self):
        MessageTemplatesDialog(load_config(), self).exec(); self.reload_templates()

    def search_orders(self):
        ids = extract_identifiers(self.input.text())
        if not ids: QMessageBox.warning(self, 'Sin pedidos', 'Pegá al menos un número.'); return
        if self.thread: return
        self.current = -1; self.drafts = []; self.list.clear(); self.preview.clear()
        self._message_edits = {}
        self.orders.setRowCount(0)
        self.driver_phone.clear()
        self.driver_phone.setEnabled(False)
        self.search.setEnabled(False); self.status.setText('Buscando pedidos…')
        self.thread = QThread(self); self.worker = BusquedaGuiasWorker(ids); self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run); self.worker.finished.connect(self.search_done); self.worker.finished.connect(self.thread.quit)
        self.thread.finished.connect(self.worker.deleteLater); self.thread.finished.connect(self.thread.deleteLater); self.thread.finished.connect(self.clear_thread); self.thread.start()

    def clear_thread(self):
        self.thread = None; self.worker = None; self.search.setEnabled(True); self.update_send_button()
        self.order_selected()

    def search_done(self, ok, rows, detail):
        if not ok: self.status.setText('No se pudo realizar la búsqueda.'); QMessageBox.warning(self, 'Error', detail); return
        self.rows = list(rows)
        self.orders.setRowCount(len(self.rows))
        for row_index, row in enumerate(self.rows):
            for column_index, (key, _, _) in enumerate(self.columns):
                value = row.get(key, '')
                if key == 'guia' and row.get('error'):
                    value = row['error']
                self.orders.setItem(row_index, column_index, QTableWidgetItem(str(value or '')))
        if self.rows:
            self.orders.selectRow(0)
            self.order_selected()
        if not self.rows:
            self.status.setText('No encontré pedidos. Revisá los números y volvé a buscar.')
            self.send.setEnabled(False)
            return
        self.generate()

    def order_selected(self):
        index = self.orders.currentRow()
        valid = 0 <= index < len(self.rows) and not self.rows[index].get('error')
        self.phone_choice.blockSignals(True)
        self.phone_choice.clear()
        row = self.rows[index] if valid else {}
        options = row.get('distribuidor_telefonos') or []
        if len(options) > 1:
            self.phone_choice.addItem('Elegí Teléfono o Celular', None)
        for option in options:
            self.phone_choice.addItem(f"{option['origen']}: {option['numero']}", option)
        if not options:
            self.phone_choice.addItem(row.get('telefono_fuente') or 'Ingresá un número', None)
        current = str(row.get('distribuidor_telefono') or '')
        selected = next((i for i in range(self.phone_choice.count())
                         if (self.phone_choice.itemData(i) or {}).get('numero') == current), -1)
        if selected >= 0:
            self.phone_choice.setCurrentIndex(selected)
        elif len(options) > 1:
            self.phone_choice.setCurrentIndex(0)
        self.phone_choice.setEnabled(valid and not self.thread and bool(options))
        self.phone_choice.blockSignals(False)
        self.driver_phone.setEnabled(valid and not self.thread)
        self.driver_phone.blockSignals(True)
        self.driver_phone.setText(str(self.rows[index].get('distribuidor_telefono') or '') if valid else '')
        self.driver_phone.blockSignals(False)

    def phone_choice_changed(self, _index):
        option = self.phone_choice.currentData()
        if option:
            self.driver_phone.setText(option['numero'])
            self.phone_changed(option['numero'], option['origen'])
        elif self.phone_choice.count() > 1:
            self.driver_phone.clear()
            self.phone_changed('', 'Elegí Teléfono o Celular')

    def phone_changed(self, value, origin='Ingresado manualmente'):
        index = self.orders.currentRow()
        if not (0 <= index < len(self.rows)):
            return
        row = self.rows[index]
        # The guide's distributor reference/DNI identifies the driver; the
        # manually entered number is never taken from the recipient field.
        identity = str(row.get('distribuidor_id') or '').strip()
        guide_dni = str(row.get('guia_distribuidor_dni') or '').strip()
        if not identity and guide_dni:
            identity = 'dni:' + guide_dni
            row['distribuidor_id'] = identity
        if identity:
            row['chofer_verificado'] = True
            if row.get('guia_distribuidor_nombre'):
                row['distribuidor_nombre'] = row['guia_distribuidor_nombre']
            if guide_dni:
                row['distribuidor_dni'] = guide_dni
        row['distribuidor_telefono'] = value.strip()
        row['telefono_fuente'] = origin
        if origin == 'Ingresado manualmente':
            self.phone_choice.blockSignals(True)
            idx = self.phone_choice.findText('Ingresado manualmente')
            if idx < 0:
                self.phone_choice.addItem('Ingresado manualmente', None)
                idx = self.phone_choice.count() - 1
            self.phone_choice.setCurrentIndex(idx)
            self.phone_choice.blockSignals(False)
        for column_index, (key, _, _) in enumerate(self.columns):
            if key in {'distribuidor_id', 'distribuidor_nombre', 'distribuidor_dni', 'distribuidor_telefono'}:
                self.orders.item(index, column_index).setText(str(row.get(key) or ''))
        self.generate()
        for draft in self.drafts:
            saved = self._message_edits.get(tuple(draft['guias']))
            if saved is not None:
                draft['texto'] = saved
        if 0 <= self.current < len(self.drafts):
            self.select_draft(self.current)

    def template_changed(self, _index):
        if self.rows and not self.thread:
            self._message_edits = {}
            self.generate()

    def generate(self):
        if not self.rows or self.templates.currentIndex() < 0:
            self.send.setEnabled(False)
            return
        template = self.template_data[self.templates.currentIndex()]
        self.current = -1
        self.drafts, problems = prepare(self.rows, template)
        self.list.clear()
        self.preview.clear()
        for item in self.drafts:
            self.list.addItem(f"{item['chofer']} · {item['telefono']} · {len(item['guias'])} pedido(s)")
        self.list.setVisible(len(self.drafts) > 1)
        if self.drafts:
            self.list.setCurrentRow(0)
            first = self.drafts[0]
            missing_dni = any(not str(row.get('distribuidor_dni') or '').strip() for row in self.rows if not row.get('error'))
            note = ' · No se encontró el DNI de algún chofer' if missing_dni else ''
            self.status.setText(f"Chofer: {first['chofer']} · WhatsApp: {first['telefono']}{note}")
        if problems:
            extra = '\n'.join(f'{entry}: {message}' for entry, message in problems)
            self.status.setText((self.status.text() + '\n' if self.drafts else '') + extra)
        self.update_send_button()

    def select_draft(self, index):
        self.current = index
        if 0 <= index < len(self.drafts):
            item = self.drafts[index]
            missing_dni = any(not str(row.get('distribuidor_dni') or '').strip() for row in item['filas'])
            note = ' · DNI del chofer no encontrado' if missing_dni else ''
            self.status.setText(f"Chofer: {item['chofer']} · WhatsApp: {item['telefono']}{note}")
        self.preview.blockSignals(True)
        self.preview.setPlainText(self.drafts[index]['texto'] if 0 <= index < len(self.drafts) else '')
        self.preview.blockSignals(False)

    def save_preview(self):
        if 0 <= self.current < len(self.drafts):
            draft = self.drafts[self.current]
            draft['texto'] = self.preview.toPlainText()
            self._message_edits[tuple(draft['guias'])] = draft['texto']
        self.update_send_button()

    def update_send_button(self):
        ready = bool(self.drafts) and not self.thread
        if ready:
            from app.mensajes_choferes.service import normalize_phone
            try:
                ready = all(normalize_phone(item['telefono']) and item['texto'].strip() for item in self.drafts)
            except ValueError:
                ready = False
        self.send.setEnabled(bool(ready))

    def confirm_send(self):
        if self.thread or not (0 <= self.current < len(self.drafts)):
            return
        item = self.drafts[self.current]
        text = item['texto'].strip()
        if not text:
            QMessageBox.warning(self, 'Mensaje vacío', 'Completá el mensaje antes de abrir WhatsApp.')
            return
        self._send_results = []
        self.driver_phone.setEnabled(False)
        self.phone_choice.setEnabled(False)
        self.search.setEnabled(False)
        self.send.setEnabled(False)
        self.templates.setEnabled(False)
        import uuid
        self.worker = SendWorker([dict(draft, id=uuid.uuid4().hex) for draft in self.drafts], 'WhatsApp vinculado', parent=self)
        self.worker.progress.connect(self.send_progress)
        self.worker.finished.connect(self.send_done)
        self.thread = threading.Thread(target=self.worker.run, name='smartpost-mensajes', daemon=True)
        self.thread.start()

    def send_progress(self, index, result):
        labels = {'sent': 'Enviado', 'not_sent': 'No enviado',
                  'unconfirmed': 'Sin confirmar', 'pending': 'Pendiente'}
        item = self.drafts[index] if index < len(self.drafts) else {}
        status = labels.get(result['status'], result['status'])
        reason = result.get('reason', '')
        self.status.setText(f"{item.get('chofer', '')}: {status}" + (f". {reason}" if reason else ''))
        if result['status'] != 'pending':
            self._send_results.append((item.get('chofer', ''), status, reason))

    def send_done(self, ok, detail):
        self.thread = None
        self.search.setEnabled(True)
        self.templates.setEnabled(True)
        self.order_selected()
        if not ok:
            self.status.setText('No se pudo completar el envío. Revisá el mensaje antes de reintentar.')
            QMessageBox.warning(self, 'Envío interrumpido', detail)
        elif self._send_results:
            self.status.setText('\n'.join(f"{name}: {status}" + (f". {reason}" if reason else '')
                                           for name, status, reason in self._send_results))
        else:
            self.status.setText('No se enviaron mensajes. Revisá la sesión de WhatsApp.')
        if ok and self._send_results and all(status == 'Enviado' for _, status, _ in self._send_results):
            self.drafts = []
            self.current = -1
            self.preview.clear()
        elif ok and self._send_results:
            sent_count = sum(1 for _, status, _ in self._send_results if status == 'Enviado')
            if sent_count:
                self.drafts = self.drafts[sent_count:]
                self.list.clear()
                for item in self.drafts:
                    self.list.addItem(f"{item['chofer']} · {item['telefono']} · {len(item['guias'])} pedido(s)")
                if self.drafts:
                    self.list.setCurrentRow(0)
        self.update_send_button()

    def review_uncertain(self):
        if self.thread:
            QMessageBox.information(self, 'Operación en curso', 'Esperá a que termine el lote.'); return
        state = StateDB(resolve_path(load_config(), 'state_db'))
        try:
            state.recover_driver_messages()
            rows = [r for r in state.driver_history() if r['status'] == 'unconfirmed']
            if not rows:
                QMessageBox.information(self, 'Sin pendientes', 'No hay envíos sin confirmar.'); return
            options = [f"{r['created_at']} · {r['driver']} · {r['phone']} · {r['id'][:8]}" for r in rows]
            selected, ok = QInputDialog.getItem(self, 'Revisar envío', 'Elegí el envío después de revisar el chat:', options, 0, False)
            if not ok: return
            item = rows[options.index(selected)]
            choice, ok = QInputDialog.getItem(self, 'Resultado de la revisión',
                'Después de revisar el chat, indicá qué sucedió:', ['Todavía no sé', 'El mensaje fue enviado', 'El mensaje no fue enviado'], 0, False)
            if not ok or choice == 'Todavía no sé': return
            status = 'sent' if choice == 'El mensaje fue enviado' else 'not_sent'
            state.set_driver_message_status(item['id'], status, 'Resultado indicado manualmente después de revisar el chat.')
        finally:
            state.close()

    def history(self):
        if self.thread:
            QMessageBox.information(self, 'Operación en curso', 'Esperá a que termine el lote para ver el historial.'); return
        state = StateDB(resolve_path(load_config(), 'state_db'))
        try:
            state.recover_driver_messages()
            rows = state.driver_history()
            text = '\n\n'.join(f"{r['created_at']} · {r['driver']} · {r['phone']} · { {'sent':'Enviado', 'not_sent':'No enviado', 'unconfirmed':'Sin confirmar', 'pending':'Pendiente'}.get(r['status'], r['status']) }\n{r['body']}\n{r['detail']}" for r in rows)
        finally: state.close()
        box = QMessageBox(self); box.setWindowTitle('Historial de mensajes'); box.setText('Historial de envíos'); box.setDetailedText(text or 'Todavía no hay mensajes.'); box.exec()

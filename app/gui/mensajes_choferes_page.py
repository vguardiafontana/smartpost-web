"""Preparación y revisión de mensajes para choferes."""
from __future__ import annotations

import asyncio
import logging
import traceback
from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QTextEdit, QLineEdit, QComboBox, QListWidget, QMessageBox, QTableWidget, QTableWidgetItem, QHeaderView, QInputDialog)
from PySide6.QtCore import Qt
from app.cambio_estado.service import extract_identifiers
from app.core.config import load_config, resolve_path
from app.core.state import StateDB
from app.gui.workers import BusquedaGuiasWorker
from app.gui.message_templates_dialog import MessageTemplatesDialog
from app.mensajes_choferes.service import initial_templates, prepare, render, send_batch


class SendWorker(QObject):
    progress = Signal(int, object)
    finished = Signal(bool, str)
    def __init__(self, drafts, account):
        super().__init__(); self.drafts = drafts; self.account = account
    @Slot()
    def run(self):
        state = None
        try:
            cfg = load_config(); state = StateDB(resolve_path(cfg, 'state_db'))
            asyncio.run(send_batch(cfg, self.drafts, self.account, state, self.progress.emit))
            self.finished.emit(True, '')
        except Exception:
            self.finished.emit(False, traceback.format_exc())
        finally:
            if state: state.close()


class DriverMessagesPage(QWidget):
    back_requested = Signal()
    def __init__(self, parent=None):
        super().__init__(parent)
        self.thread = None; self.worker = None; self.rows = []; self.drafts = []; self.current = -1
        layout = QVBoxLayout(self)
        top = QHBoxLayout(); back = QPushButton('← Inicio'); back.clicked.connect(self.back_requested.emit); top.addWidget(back)
        top.addWidget(QLabel('Mensajes a choferes')); top.addStretch(); layout.addLayout(top)
        self.input = QTextEdit(); self.input.setPlaceholderText('Pegá guías, remitos o guías agente'); self.input.setMaximumHeight(90); layout.addWidget(self.input)
        self.search = QPushButton('Buscar pedidos'); self.search.clicked.connect(self.search_orders); layout.addWidget(self.search)
        template_row = QHBoxLayout(); self.templates = QComboBox(); template_row.addWidget(self.templates)
        manage = QPushButton('Administrar plantillas'); manage.clicked.connect(self.manage_templates); template_row.addWidget(manage)
        generate = QPushButton('Preparar mensajes'); generate.clicked.connect(self.generate); template_row.addWidget(generate); layout.addLayout(template_row)
        self.status = QLabel('Buscá pedidos para comenzar.'); self.status.setWordWrap(True); layout.addWidget(self.status)
        self.orders = QTableWidget(0, 6)
        self.orders.setHorizontalHeaderLabels(['Pedido', 'ID chofer', 'Chofer', 'Teléfono', 'Fuente / error', 'Verificado'])
        self.orders.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.orders.setMaximumHeight(180); layout.addWidget(self.orders)
        self.list = QListWidget(); self.list.currentRowChanged.connect(self.select_draft); layout.addWidget(self.list)
        self.preview = QTextEdit(); self.preview.setPlaceholderText('Revisá y editá el mensaje'); layout.addWidget(self.preview)
        self.preview.textChanged.connect(self.save_preview)
        self.account = QLineEdit(); self.account.setPlaceholderText('Tu número de WhatsApp vinculado, por ejemplo +54911…'); layout.addWidget(self.account)
        actions = QHBoxLayout()
        split = QPushButton('Separar pedidos'); split.clicked.connect(self.split); actions.addWidget(split)
        remove = QPushButton('Excluir mensaje'); remove.clicked.connect(self.remove); actions.addWidget(remove)
        history = QPushButton('Ver historial'); history.clicked.connect(self.history); actions.addWidget(history)
        review = QPushButton('Revisar envío sin confirmar'); review.clicked.connect(self.review_uncertain); actions.addWidget(review)
        self.send = QPushButton('Confirmar y enviar'); self.send.setProperty('primary', True); self.send.clicked.connect(self.confirm_send); actions.addWidget(self.send)
        layout.addLayout(actions); self.reload_templates()

    def reload_templates(self):
        self.template_data = initial_templates(load_config()); self.templates.clear()
        self.templates.addItems([item['nombre'] for item in self.template_data])

    def manage_templates(self):
        MessageTemplatesDialog(load_config(), self).exec(); self.reload_templates()

    def search_orders(self):
        ids = extract_identifiers(self.input.toPlainText())
        if not ids: QMessageBox.warning(self, 'Sin pedidos', 'Pegá al menos un número.'); return
        if self.thread: return
        self.current = -1; self.drafts = []; self.list.clear(); self.preview.clear()
        self.search.setEnabled(False); self.status.setText('Buscando pedidos…')
        self.thread = QThread(self); self.worker = BusquedaGuiasWorker(ids); self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run); self.worker.finished.connect(self.search_done); self.worker.finished.connect(self.thread.quit)
        self.thread.finished.connect(self.worker.deleteLater); self.thread.finished.connect(self.thread.deleteLater); self.thread.finished.connect(self.clear_thread); self.thread.start()

    def clear_thread(self):
        self.thread = None; self.worker = None; self.search.setEnabled(True); self.send.setEnabled(True)

    def search_done(self, ok, rows, detail):
        if not ok: self.status.setText('No se pudo realizar la búsqueda.'); QMessageBox.warning(self, 'Error', detail); return
        self.rows = list(rows); self.orders.setRowCount(len(self.rows))
        for index, row in enumerate(self.rows):
            entries = [row.get('entrada', ''), row.get('distribuidor_id', ''), row.get('distribuidor_nombre', ''),
                       row.get('distribuidor_telefono', ''), row.get('error') or row.get('telefono_fuente', '')]
            for column, value in enumerate(entries):
                item = QTableWidgetItem(str(value)); self.orders.setItem(index, column, item)
                if column in (0, 4): item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            verified = QTableWidgetItem(); verified.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            verified.setCheckState(Qt.CheckState.Checked if row.get('chofer_verificado') else Qt.CheckState.Unchecked)
            self.orders.setItem(index, 5, verified)
        self.status.setText(f'Se consultaron {len(self.rows)} pedidos. Revisá el chofer y marcá Verificado cuando corresponda.')

    def generate(self):
        if not self.rows or self.templates.currentIndex() < 0: QMessageBox.warning(self, 'Faltan datos', 'Buscá pedidos y elegí una plantilla.'); return
        for index, row in enumerate(self.rows):
            for column, key in ((1, 'distribuidor_id'), (2, 'distribuidor_nombre'), (3, 'distribuidor_telefono')):
                row[key] = self.orders.item(index, column).text().strip()
            row['chofer_verificado'] = self.orders.item(index, 5).checkState() == Qt.CheckState.Checked
        template = self.template_data[self.templates.currentIndex()]
        if template.get('id') == 'entregado':
            mismatched = [str(row.get('entrada', '')) for row in self.rows
                          if not row.get('error') and 'ENTREG' not in str(row.get('estado', '')).upper()]
            if mismatched and QMessageBox.question(
                self, 'Estado para revisar',
                'Estos pedidos no figuran como entregados: ' + ', '.join(mismatched) + '. ¿Querés continuar?'
            ) != QMessageBox.StandardButton.Yes:
                return
        self.current = -1; self.drafts, problems = prepare(self.rows, template)
        self.list.clear(); self.preview.clear()
        for item in self.drafts: self.list.addItem(f"{item['chofer']} · {item['telefono']} · {len(item['guias'])} pedido(s) · {item['fuente']}")
        self.status.setText(f"{len(self.drafts)} mensajes preparados. " + '\n'.join(f'{entry}: {message}' for entry, message in problems))
        if self.drafts: self.list.setCurrentRow(0)

    def select_draft(self, index):
        self.current = index
        self.preview.blockSignals(True)
        self.preview.setPlainText(self.drafts[index]['texto'] if 0 <= index < len(self.drafts) else '')
        self.preview.blockSignals(False)

    def save_preview(self):
        if 0 <= self.current < len(self.drafts): self.drafts[self.current]['texto'] = self.preview.toPlainText()

    def remove(self):
        index = self.list.currentRow()
        if index < 0: return
        self.current = -1; self.drafts.pop(index); self.list.takeItem(index); self.select_draft(self.list.currentRow())

    def split(self):
        index = self.list.currentRow()
        if index < 0 or len(self.drafts[index]['filas']) < 2: return
        import uuid
        item = self.drafts.pop(index)
        template = self.template_data[self.templates.currentIndex()]
        for row in reversed(item['filas']):
            draft = dict(item, id=uuid.uuid4().hex, filas=[row], guias=[row['guia']], texto=render(template, [row]))
            self.drafts.insert(index, draft)
        self.current = -1; self.list.clear()
        for draft in self.drafts:
            self.list.addItem(f"{draft['chofer']} · {draft['telefono']} · {len(draft['guias'])} pedido(s) · {draft['fuente']}")
        self.list.setCurrentRow(index)

    def confirm_send(self):
        from app.mensajes_choferes.service import normalize_phone
        if self.thread or not self.drafts: return
        if any(not item['texto'].strip() for item in self.drafts): QMessageBox.warning(self, 'Mensaje vacío', 'Completá todos los mensajes.'); return
        try: account = normalize_phone(self.account.text())
        except ValueError as exc: QMessageBox.warning(self, 'Tu número', str(exc)); return
        summary = '\n'.join(f"{item['chofer']} · {item['telefono']} · {len(item['guias'])} pedido(s)" for item in self.drafts)
        if QMessageBox.question(self, 'Confirmar envío', f'Número de tu cuenta informado: {account}\nVerificá que coincida con la cuenta vinculada.\n\n{summary}\n\n¿Confirmás el envío de {len(self.drafts)} mensajes?') != QMessageBox.StandardButton.Yes: return
        self.search.setEnabled(False); self.send.setEnabled(False)
        self.thread = QThread(self); self.worker = SendWorker([dict(item) for item in self.drafts], account); self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run); self.worker.progress.connect(self.send_progress); self.worker.finished.connect(self.send_done); self.worker.finished.connect(self.thread.quit)
        self.thread.finished.connect(self.worker.deleteLater); self.thread.finished.connect(self.thread.deleteLater); self.thread.finished.connect(self.clear_thread); self.thread.start()

    def send_progress(self, index, result):
        if index < self.list.count(): self.list.item(index).setText(self.list.item(index).text() + ' · ' + {'sent':'Enviado', 'not_sent':'No enviado', 'unconfirmed':'Sin confirmar', 'pending':'Pendiente'}.get(result['status'], result['status']))

    def send_done(self, ok, detail):
        self.drafts = []; self.current = -1; self.preview.clear()
        self.status.setText('Lote terminado. Consultá el historial para revisar cada resultado.' if ok else 'Lote interrumpido. Consultá el historial antes de volver a enviar.')
        if not ok: QMessageBox.warning(self, 'Envío interrumpido', detail)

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

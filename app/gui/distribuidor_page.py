"""Buscar un distribuidor y enviarle un mensaje escrito por el usuario."""
import asyncio
import threading
import uuid

from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTextEdit
from app.gui.copyable import CopyableResultCombo
from app.core.config import load_config
from app.gui.mensajes_choferes_page import SendWorker
from app.mensajes_choferes.distribuidores import buscar_distribuidores
from app.mensajes_choferes.service import normalize_phone


class SearchWorker(QObject):
    finished = Signal(object, str)

    def __init__(self, query, parent=None):
        super().__init__(parent)
        self.query = query

    @Slot()
    def run(self):
        try:
            self.finished.emit(asyncio.run(buscar_distribuidores(load_config(), self.query)), '')
        except RuntimeError as exc:
            self.finished.emit([], str(exc))
        except Exception:
            import logging
            logging.exception('Error al buscar distribuidores')
            self.finished.emit([], 'No pude buscar distribuidores. Revisá la conexión y la sesión de Epresis.')


class DistribuidorPage(QWidget):
    back_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.thread = None
        self.worker = None
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        back = QPushButton('← Inicio'); back.clicked.connect(self.back_requested.emit)
        top.addWidget(back); top.addWidget(QLabel('Distribuidor')); top.addStretch(); layout.addLayout(top)
        layout.addWidget(QLabel('Buscá por apellido o DNI'))
        self.query = QLineEdit(); self.query.setPlaceholderText('Nombre, apellido o DNI')
        self.query.returnPressed.connect(self.search); layout.addWidget(self.query)
        self.search_button = QPushButton('Buscar distribuidor'); self.search_button.setProperty('primary', True)
        self.search_button.clicked.connect(self.search); layout.addWidget(self.search_button)
        layout.addWidget(QLabel('Distribuidor encontrado'))
        self.results = CopyableResultCombo(); self.results.currentIndexChanged.connect(self.selected); layout.addWidget(self.results)
        layout.addWidget(QLabel('Origen del número'))
        self.phone_choice = CopyableResultCombo(); self.phone_choice.currentIndexChanged.connect(self.phone_choice_changed)
        layout.addWidget(self.phone_choice)
        layout.addWidget(QLabel('Teléfono del distribuidor'))
        self.phone = QLineEdit(); self.phone.setPlaceholderText('Ingresá o corregí el número')
        self.phone.textChanged.connect(self.update_button); self.phone.textEdited.connect(self.phone_edited); layout.addWidget(self.phone)
        layout.addWidget(QLabel('Mensaje'))
        self.message = QTextEdit(); self.message.setPlaceholderText('Escribí el mensaje que querés enviar')
        self.message.textChanged.connect(self.update_button); layout.addWidget(self.message, 1)
        self.status = QLabel('Buscá un distribuidor para comenzar.'); self.status.setWordWrap(True); layout.addWidget(self.status)
        self.send = QPushButton('Enviar mensaje'); self.send.setProperty('primary', True)
        self.send.clicked.connect(self.send_message); layout.addWidget(self.send)
        self.update_button()

    def update_button(self, *_):
        valid = False
        try:
            valid = bool(self.results.currentData() and normalize_phone(self.phone.text()) and self.message.toPlainText().strip())
        except ValueError:
            pass
        self.send.setEnabled(valid and self.thread is None)

    def search(self):
        if self.thread or not self.query.text().strip():
            return
        self.results.clear(); self.phone.clear(); self.search_button.setEnabled(False)
        self.status.setText('Buscando distribuidor…')
        self.worker = SearchWorker(self.query.text(), self)
        self.worker.finished.connect(self.search_done)
        self.thread = threading.Thread(target=self.worker.run, daemon=True)
        self.thread.start(); self.update_button()

    def search_done(self, rows, error):
        self.thread = None; self.search_button.setEnabled(True)
        self.results.clear()
        if len(rows) > 1:
            self.results.addItem('Elegí un distribuidor', None)
        for row in rows:
            self.results.addItem(f"{row['name']} · DNI {row['dni'] or 'no disponible'}", row)
        self.status.setText(error or ('Elegí un distribuidor y revisá el número.' if rows else 'No encontré distribuidores con esa búsqueda.'))
        self.update_button()

    def selected(self, *_):
        row = self.results.currentData()
        options = (row or {}).get('phone_options') or []
        if row and not options and row.get('phone'):
            options = [{'numero': row['phone'], 'origen': 'Número · Epresis'}]
        self.phone_choice.blockSignals(True)
        self.phone_choice.clear()
        if len(options) > 1:
            self.phone_choice.addItem('Elegí Teléfono o Celular', None)
        for option in options:
            self.phone_choice.addItem(f"{option['origen']}: {option['numero']}", option)
        if not options:
            self.phone_choice.addItem('Ingresá un número', None)
        selected = (row or {}).get('phone') or (options[0]['numero'] if len(options) == 1 else '')
        for index in range(self.phone_choice.count()):
            if (self.phone_choice.itemData(index) or {}).get('numero') == selected:
                self.phone_choice.setCurrentIndex(index)
                break
        self.phone_choice.blockSignals(False)
        self.phone_choice.setEnabled(bool(row and options))
        self.phone.setText(selected)
        self.update_button()

    def phone_choice_changed(self, _index):
        option = self.phone_choice.currentData()
        self.phone.setText(option['numero'] if option else '')
        self.update_button()

    def phone_edited(self, _value):
        self.phone_choice.blockSignals(True)
        idx = self.phone_choice.findText('Ingresado manualmente')
        if idx < 0:
            self.phone_choice.addItem('Ingresado manualmente', None)
            idx = self.phone_choice.count() - 1
        self.phone_choice.setCurrentIndex(idx)
        self.phone_choice.blockSignals(False)

    def send_message(self):
        if not self.send.isEnabled():
            return
        row = self.results.currentData()
        draft = {'id': uuid.uuid4().hex, 'chofer': row['name'], 'telefono': normalize_phone(self.phone.text()),
                 'guias': [], 'texto': self.message.toPlainText().strip(), 'filas': []}
        self.last_result = {}
        self.worker = SendWorker([draft], 'WhatsApp vinculado', parent=self)
        self.worker.progress.connect(self.progress)
        self.worker.finished.connect(self.finished)
        self.search_button.setEnabled(False); self.query.setEnabled(False); self.results.setEnabled(False)
        self.phone.setEnabled(False); self.phone_choice.setEnabled(False); self.message.setEnabled(False)
        self.status.setText('Enviando mensaje…')
        self.thread = threading.Thread(target=self.worker.run, daemon=True)
        self.thread.start(); self.update_button()

    def progress(self, _index, result):
        self.last_result = result
        if result['status'] == 'pending':
            self.status.setText(result.get('reason') or 'Enviando mensaje…')

    def finished(self, ok, error):
        self.thread = None
        for widget in (self.search_button, self.query, self.results, self.phone, self.message):
            widget.setEnabled(True)
        self.phone_choice.setEnabled(self.phone_choice.count() > 0)
        result = getattr(self, 'last_result', {})
        status = result.get('status')
        if not ok:
            self.status.setText(error or 'No pude enviar el mensaje.')
        elif status == 'sent':
            self.status.setText('Mensaje enviado.'); self.message.clear()
        elif status == 'unconfirmed':
            self.status.setText('No pude confirmar el envío. Revisá el chat antes de volver a enviar.')
        else:
            self.status.setText(result.get('reason') or 'No pude enviar el mensaje. Revisá la conexión de WhatsApp.')
        self.update_button()

"""Vinculación y operaciones breves de WhatsApp en un diálogo de Qt."""
import asyncio
from threading import Event

from PySide6.QtCore import QObject, QThread, Signal, Slot, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout


class OperationWorker(QObject):
    qr = Signal(bytes)
    status = Signal(str)
    completed = Signal(object, str)

    def __init__(self, task, cancel):
        super().__init__()
        self.task = task
        self.cancel = cancel

    @Slot()
    def run(self):
        try:
            result = asyncio.run(self.task(self))
            self.completed.emit(result, "")
        except Exception as exc:
            self.completed.emit(None, str(exc))


class WhatsAppOperationDialog(QDialog):
    def __init__(self, task, title, message, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.cancel = Event()
        self.result_value = None
        self.error = ""
        self.thread = QThread(self)
        self.worker = OperationWorker(task, self.cancel)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.qr.connect(self._qr)
        self.worker.status.connect(self._status)
        self.worker.completed.connect(self._done)
        self.worker.completed.connect(self.thread.quit)
        self.thread.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self._close_finished)
        layout = QVBoxLayout(self)
        instructions = QLabel(message)
        instructions.setWordWrap(True)
        layout.addWidget(instructions)
        self.image = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.image)
        self.progress = QLabel("Conectando…")
        layout.addWidget(self.progress)
        self.cancel_button = QPushButton("Cancelar")
        self.cancel_button.clicked.connect(self.reject)
        layout.addWidget(self.cancel_button)

    def run(self):
        self.thread.start()
        self.exec()
        return self.result_value, self.error

    @Slot(bytes)
    def _qr(self, data):
        if self.cancel.is_set():
            return
        picture = QPixmap()
        if picture.loadFromData(data, "PNG"):
            self.image.setPixmap(picture)

    @Slot(str)
    def _status(self, status):
        labels = {"esperando_qr": "Escaneá el código QR.", "conectando": "Conectando…",
                  "reconectando": "Recuperando la conexión…", "vinculado": "Vinculado"}
        self.progress.setText(labels.get(status, status))
        if status != "esperando_qr":
            self.image.clear()

    @Slot(object, str)
    def _done(self, result, error):
        self.image.clear()
        self.result_value = result
        self.error = error

    @Slot()
    def _close_finished(self):
        self.done(QDialog.DialogCode.Rejected if self.cancel.is_set() else QDialog.DialogCode.Accepted)

    def reject(self):
        if self.thread.isRunning():
            self.cancel.set()
            self.cancel_button.setEnabled(False)
            self.image.clear()
            self.progress.setText("Esperando que termine la operación…")
            return
        super().reject()

    def closeEvent(self, event):
        if self.thread.isRunning():
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)


def vincular_baileys(cfg, parent):
    from app.delivery.gateway import operacion

    async def task(worker):
        async with operacion(cfg, motor="baileys") as wa:
            return await wa.vincular(on_qr=worker.qr.emit, on_estado=worker.status.emit,
                                     cancel=worker.cancel)

    dialog = WhatsAppOperationDialog(
        task, "Vincular WhatsApp",
        "En tu teléfono abrí WhatsApp → Dispositivos vinculados → Vincular un dispositivo. Escaneá este código.",
        parent,
    )
    return dialog.run()

"""Avisos anteriores de los pedidos visibles en el módulo."""
from datetime import datetime

from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QLabel, QPlainTextEdit, QPushButton, QTableWidgetItem, QVBoxLayout,
)

from app.core.config import load_config, resolve_path
from app.gui.copyable import CopyableTableWidget
from app.incidencias.history import driver_notices


class DriverNotices(QPushButton):
    def __init__(self):
        super().__init__()
        self.records = []
        self.hide()
        self.setStyleSheet("QPushButton {color:#ffdc91; border-color:#856733; padding:5px 12px}")
        self.clicked.connect(self.show_details)

    def refresh(self, guides):
        self.records = []
        self.hide()
        if not guides:
            return
        try:
            path = resolve_path(load_config(), "state_db")
            self.records = driver_notices(path, guides)
        except Exception:
            self.setText("No pude verificar avisos previos. Volvé a consultar.")
            self.setEnabled(False)
            self.show()
            return
        if self.records:
            count = len({r[0] for r in self.records})
            self.setEnabled(True)
            self.setText(("1 guía ya avisada" if count == 1 else f"{count} guías ya avisadas") + " · Ver mensajes")
            self.show()

    def show_details(self):
        records = self.records
        dialog = QDialog(self)
        dialog.setWindowTitle("Avisos anteriores a choferes")
        dialog.resize(830, 490)
        layout = QVBoxLayout(dialog)
        hint = QLabel("Elegí una guía para leer el mensaje original. Los avisos de devolución no se repiten.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        table = CopyableTableWidget(len(records), 5)
        table.setHorizontalHeaderLabels(["Guía", "Enviado", "Módulo", "Chofer", "Teléfono"])
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(44)
        for col, width in enumerate((98, 150, 165, 225, 150)):
            table.setColumnWidth(col, width)
        for i, (guide, stamp, source, name, phone, _) in enumerate(records):
            try:
                stamp = datetime.fromisoformat(stamp or "").strftime("%d/%m/%Y %H:%M")
            except ValueError:
                pass
            for col, value in enumerate((guide, stamp, source, name, phone)):
                cell = QTableWidgetItem(value or "—")
                cell.setToolTip(value or "")
                table.setItem(i, col, cell)
        layout.addWidget(table, 1)
        body = QPlainTextEdit()
        body.setReadOnly(True)
        layout.addWidget(body, 1)
        table.currentCellChanged.connect(
            lambda row, *_: body.setPlainText(records[row][-1] or "Sin texto guardado") if row >= 0 else None)
        table.setCurrentCell(0, 0)
        close = QPushButton("Cerrar")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.exec()
        dialog.deleteLater()

from __future__ import annotations

import os
import subprocess
import html
import asyncio
import queue
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal, QThread, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTextEdit,
    QMessageBox, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView
)

from app.busqueda_guias.service import extract_identifiers
from app.gui.error_dialog import ErrorDialog
from app.gui.splitters import panel_splitter
from app.gui.workers import BusquedaGuiasWorker
from app.mensajes_choferes.service import normalize_phone


class ChatWindowSignals(QObject):
    error = Signal(str)
    closed = Signal()


class ChatWindow:
    """Mantiene el perfil abierto y acepta otros chats hasta cerrar la ventana."""

    def __init__(self):
        self.signals = ChatWindowSignals()
        self.pending = queue.Queue()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def open(self, phone):
        self.pending.put(phone)
        if not self.thread.is_alive() and self.thread.ident is None:
            self.thread.start()

    def _run(self):
        try:
            asyncio.run(self._browse())
        except Exception as exc:
            self.signals.error.emit(str(exc) or 'No se pudo abrir WhatsApp Web.')
        finally:
            self.signals.closed.emit()

    async def _browse(self):
        from app.core.config import load_config
        from app.delivery.gateway import abrir_sesion_chat_legacy

        await abrir_sesion_chat_legacy(load_config(), self.pending)



class CopyableTableWidget(QTableWidget):
    """Tabla de sólo lectura que permite copiar una o varias celdas con Ctrl+C."""

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.Copy):
            indexes = sorted(self.selectedIndexes(), key=lambda i: (i.row(), i.column()))
            if not indexes:
                return
            rows = {}
            for index in indexes:
                rows.setdefault(index.row(), {})[index.column()] = index.data() or ""
            lines = []
            for row_idx in sorted(rows):
                cols = rows[row_idx]
                start = min(cols)
                end = max(cols)
                lines.append("\t".join(str(cols.get(c, "")) for c in range(start, end + 1)))
            QGuiApplication.clipboard().setText("\n".join(lines))
            return
        super().keyPressEvent(event)


class BusquedaGuiasPage(QWidget):
    back_requested = Signal()

    COLUMNS = [
        ("guia", "Nro Guía", 90),
        ("guia_agente", "Guía Agente", 155),
        ("remito", "Remito", 120),
        ("cliente", "Cliente", 190),
        ("servicio", "Servicio", 95),
        ("destinatario", "Destinatario", 190),
        ("domicilio", "Domicilio", 245),
        ("localidad", "Localidad", 135),
        ("provincia", "Provincia", 130),
        ("codigo_postal", "Código postal", 95),
        ("telefono", "Teléfono", 125),
        ("foto", "Foto", 70),
        ("fecha_ingreso", "Fecha de ingreso", 155),
        ("estado", "Estado", 190),
        ("fecha_ultimo_estado", "Fecha de último estado", 185),
        ("distribuidor_nombre", "Distribuidor", 200),
        ("distribuidor_dni", "DNI distribuidor", 115),
        ("distribuidor_telefono", "Tel. distribuidor", 200),
        ("__action__", "Acción", 125),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.thread = None
        self.worker = None
        self._chat_window = None
        self._build_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(12)

        nav = QHBoxLayout()
        back = QPushButton("← Inicio")
        back.clicked.connect(self.back_requested.emit)
        title = QLabel("Búsqueda de guías")
        title.setStyleSheet("font-size:22px;font-weight:800;")
        nav.addWidget(back)
        nav.addWidget(title)
        nav.addStretch(1)
        root.addLayout(nav)

        help_text = QLabel(
            "Pegá guías, remitos o guías agente. Con 4 dígitos se busca primero por guía agente "
            "(desde hace 7 días hasta hoy) y después por remito."
        )
        help_text.setWordWrap(True)
        help_text.setStyleSheet("color:#a5a7ba;")
        root.addWidget(help_text)

        self.input = QTextEdit()
        self.input.setPlaceholderText("Ejemplo:\n2085 2177 2223\n6190808\n48081585158\n2000015167962061")
        panels = panel_splitter(); root.addWidget(panels, 1)
        search_panel = QWidget(); search_layout = QVBoxLayout(search_panel)
        search_layout.setContentsMargins(0, 0, 0, 0)
        search_layout.addWidget(self.input)

        controls = QHBoxLayout()
        self.search_btn = QPushButton("BUSCAR")
        self.search_btn.setMinimumHeight(40)
        self.search_btn.clicked.connect(self._search)
        self.summary = QLabel("Listo para buscar.")
        self.summary.setStyleSheet("color:#a5a7ba;")
        controls.addWidget(self.search_btn)
        controls.addWidget(self.summary)
        controls.addStretch(1)
        search_layout.addLayout(controls)
        panels.addWidget(search_panel)

        self.table = CopyableTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels([label for _, label, _ in self.COLUMNS])
        self.table.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        self.table.setSortingEnabled(True)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.Interactive)
        for i, (_, _, width) in enumerate(self.COLUMNS):
            self.table.setColumnWidth(i, width)
        panels.addWidget(self.table); panels.setSizes([180, 450])

    def _set_busy(self, busy: bool):
        self.search_btn.setEnabled(not busy)
        self.input.setEnabled(not busy)
        self.search_btn.setText("Buscando…" if busy else "BUSCAR")

    def _clear_results(self):
        self.table.setSortingEnabled(False)
        self.table.setRowCount(0)
        self.table.setSortingEnabled(True)

    def _search(self):
        identifiers = extract_identifiers(self.input.toPlainText())
        if not identifiers:
            QMessageBox.warning(self, "Sin pedidos", "Pegá al menos una guía, remito o Guía Agente.")
            return
        if self.thread is not None:
            return
        self._clear_results()
        self._set_busy(True)
        self.summary.setText(f"Buscando {len(identifiers)} identificador(es)…")
        self.thread = QThread(self)
        self.worker = BusquedaGuiasWorker(identifiers)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.finished.connect(self._finished)
        self.worker.finished.connect(self.thread.quit)
        self.thread.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self.thread.deleteLater)
        self.thread.finished.connect(self._clear_worker)
        self.thread.start()

    def _clear_worker(self):
        self.thread = None
        self.worker = None

    def _finished(self, ok: bool, rows, detail: str):
        self._set_busy(False)
        if not ok:
            self.summary.setText("Error en la búsqueda.")
            ErrorDialog(detail, self).exec()
            return
        rows = list(rows or [])
        self._render_rows(rows)
        found = sum(1 for r in rows if not r.get("error"))
        errors = len(rows) - found
        repeated = sum(bool(r.get("aviso_busqueda")) for r in rows)
        note = f" · {repeated} código(s) repetidos. Se muestra el ingreso más reciente." if repeated else ""
        self.summary.setText(f"{found} envío(s) encontrado(s) · {errors} sin resolver/error(es).{note}")

    def _render_rows(self, rows):
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            if row.get("error"):
                self._render_error_row(r, row)
                continue
            for c, (key, _, _) in enumerate(self.COLUMNS):
                if key == "__action__":
                    btn = QPushButton("Abrir guía")
                    url = str(row.get("show_url") or "")
                    btn.setEnabled(bool(url))
                    btn.clicked.connect(lambda checked=False, u=url: self._open_in_chrome(u))
                    self.table.setCellWidget(r, c, btn)
                    continue
                if key == "distribuidor_nombre":
                    value = row.get(key, "") or row.get("distribuidor_raw", "")
                    dist_url = str(row.get("distribuidor_url") or "")
                    # Dejamos el QTableWidgetItem debajo para que Ctrl+C siga copiando
                    # el nombre aun cuando visualmente haya un enlace clickeable encima.
                    item = QTableWidgetItem(str(value or "—"))
                    item.setToolTip(dist_url or str(value or ""))
                    item.setTextAlignment(Qt.AlignVCenter | Qt.AlignLeft)
                    self.table.setItem(r, c, item)
                    if dist_url and value:
                        link = QLabel(f'<a href="{html.escape(dist_url, quote=True)}">{html.escape(str(value))}</a>')
                        link.setTextInteractionFlags(Qt.TextBrowserInteraction)
                        link.setOpenExternalLinks(False)
                        link.setStyleSheet("QLabel{background:transparent;color:#f1f0fa;padding:4px;} QLabel a{color:#c5b6ff;}")
                        link.setToolTip(dist_url)
                        link.linkActivated.connect(self._open_in_chrome)
                        self.table.setCellWidget(r, c, link)
                    continue
                if key == "distribuidor_telefono":
                    value = str(row.get(key) or '').strip()
                    item = QTableWidgetItem(value or '—')
                    item.setToolTip(value)
                    self.table.setItem(r, c, item)
                    if value:
                        link = QPushButton(value)
                        link.setCursor(Qt.PointingHandCursor)
                        link.setStyleSheet('QPushButton { background: transparent; border: 0; padding: 2px 6px; text-align: left; color: #d6caff; text-decoration: underline; } QPushButton:hover { color: white; }')
                        link.setToolTip('Abrir el chat del chofer en WhatsApp Web')
                        link.clicked.connect(lambda checked=False, number=value: self._open_driver_chat(number))
                        self.table.setCellWidget(r, c, link)
                    continue
                else:
                    value = row.get(key, "")
                item = QTableWidgetItem(str(value if value is not None and value != '' else "—"))
                hint = str(value or "")
                if key == "guia" and row.get("tipo_detectado"):
                    hint = f"{row['tipo_detectado']} {row.get('entrada', '')}"
                    if row.get("aviso_busqueda"):
                        hint += " · " + row["aviso_busqueda"]
                item.setToolTip(hint)
                item.setTextAlignment(Qt.AlignVCenter | Qt.AlignLeft)
                self.table.setItem(r, c, item)
        self.table.resizeRowsToContents()
        self.table.setSortingEnabled(True)

    def _open_driver_chat(self, number):
        try:
            phone = normalize_phone(number)
        except ValueError as exc:
            QMessageBox.warning(self, 'Teléfono del chofer', str(exc))
            return
        from app.core.config import load_config
        from app.delivery.gateway import abrir_chat_manual

        opened = abrir_chat_manual(load_config(), phone)
        if opened is not None:
            if not opened:
                self._chat_error("No pude abrir el chat de WhatsApp.")
            return
        current = self._chat_window
        if current is None or (current.thread.ident is not None and not current.thread.is_alive()):
            window = ChatWindow()
            window.signals.error.connect(self._chat_error)
            window.signals.closed.connect(lambda: self._chat_closed(window))
            self._chat_window = window
        self._chat_window.open(phone)

    def _chat_error(self, detail):
        QMessageBox.warning(self, 'WhatsApp Web', detail)

    def _chat_closed(self, window):
        if self._chat_window is window:
            self._chat_window = None

    def _render_error_row(self, row_index: int, row: dict):
        entrada = str(row.get("entrada") or "")
        error = str(row.get("error") or "No encontrado")
        first = QTableWidgetItem(entrada or "—")
        first.setToolTip(error)
        self.table.setItem(row_index, 0, first)
        second = QTableWidgetItem(f"ERROR: {error}")
        second.setToolTip(error)
        self.table.setItem(row_index, 1, second)
        for c in range(2, len(self.COLUMNS)):
            self.table.setItem(row_index, c, QTableWidgetItem("—"))

    @staticmethod
    def _open_in_chrome(url: str):
        if not url:
            return
        candidates = [
            Path(os.environ.get("PROGRAMFILES", "")) / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
        ]
        for chrome in candidates:
            if str(chrome) and chrome.exists():
                try:
                    subprocess.Popen([str(chrome), url])
                    return
                except Exception:
                    pass
        QDesktopServices.openUrl(QUrl(url))

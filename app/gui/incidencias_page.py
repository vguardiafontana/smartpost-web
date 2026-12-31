"""Domicilio incorrecto y Devoluciones de Control de Rutas IA."""
import asyncio
from contextlib import closing
from datetime import date, datetime
from threading import Event

from PySide6.QtCore import QDate, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDateEdit, QDialog, QGridLayout, QHBoxLayout, QHeaderView, QInputDialog,
    QLabel, QLineEdit, QMenu, QPlainTextEdit, QPushButton, QScrollArea,
    QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from app.gui.copyable import CopyableTableWidget
from app.gui.driver_notices import DriverNotices
from app.core.config import load_config
from app.core.dates import business_now, operation_date
from app.core.utils import normalize_text
from app.gui.date_defaults import follow_business_date
from app.gui.splitters import panel_splitter
from app.incidencias import service
from app.incidencias.model import (
    ADDRESS, DEFAULTS, FIELDS, ISSUES, IncidentError, management_stage, return_groups, return_rows,
    return_summary, totals, variables,
)
from app.nocturnos.service import FLEX


def button(label, handler, primary=False):
    b = QPushButton(label)
    b.setProperty("primary", primary)
    b.clicked.connect(handler)
    return b


def date_field():
    field = QDateEdit()
    field.setCalendarPopup(True)
    field.setDisplayFormat("dd/MM/yyyy")
    follow_business_date(field)
    return field


class ReturnCloseout(QDialog):
    MOTIVES = ((97, "Cancelados"), (51, "Rechazados"), (119, "Segunda visita"), (None, "Total"))
    STAGES = (("total", "Total"), ("sent", "Con aviso"), ("pending", "Sin iniciar"),
              ("started", "En proceso"), ("closed", "Devueltos"), ("waiting", "Por devolver"),
              ("not_managed", "Sin aviso"))

    def __init__(self, owner, rows, start, end):
        super().__init__(owner)
        self.setWindowTitle("Cierre de devoluciones")
        area = self.screen().availableGeometry()
        self.resize(min(970, area.width() - 36), min(710, area.height() - 74))
        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        heading = QLabel("Cierre de devoluciones")
        heading.setStyleSheet("font-size:21px;font-weight:700")
        header.addWidget(heading)
        header.addStretch()
        period = f"{start:%d/%m/%Y}" if start == end else f"{start:%d/%m/%Y} al {end:%d/%m/%Y}"
        header.addWidget(QLabel(period))
        layout.addLayout(header)
        hint = QLabel("Tocá una cifra para ver las guías. El seguimiento incluye los avisos confirmados por el equipo.")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.groups = return_groups(rows)
        self.table = CopyableTableWidget(len(self.MOTIVES), len(self.STAGES) + 1)
        self.table.setHorizontalHeaderLabels(["Motivo"] + [label for _, label in self.STAGES])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(35)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setMinimumSectionSize(105)
        self.table.setFixedHeight(194)
        self.table.viewport().setCursor(Qt.PointingHandCursor)
        for i, (code, label) in enumerate(self.MOTIVES):
            for j, (stage, name) in enumerate((("total", "Total"), *self.STAGES)):
                count = len(self.groups[code, stage])
                cell = QTableWidgetItem(str(count) if j else label)
                cell.setToolTip(f"Ver guías · {label} · {name}")
                if j:
                    cell.setTextAlignment(Qt.AlignCenter)
                if code is None:
                    font = cell.font()
                    font.setBold(True)
                    cell.setFont(font)
                self.table.setItem(i, j, cell)
        layout.addWidget(self.table)
        self.tabs = QTabWidget()
        self.summary = QPlainTextEdit(return_summary(rows, start, end))
        self.summary.setReadOnly(True)
        self.tabs.addTab(self.summary, "Resumen del período")

        panel = QWidget()
        box = QVBoxLayout(panel)
        line = QHBoxLayout()
        self.detail_title = QLabel()
        self.detail_title.setStyleSheet("color:#c5b9ff;font-weight:600")
        line.addWidget(self.detail_title, 1)
        self.reset = button("Ver todas", self.show_all)
        self.reset.setAutoDefault(False)
        line.addWidget(self.reset)
        box.addLayout(line)
        self.details = CopyableTableWidget(0, 8)
        self.details.setHorizontalHeaderLabels(
            ["Guía", "Remito", "Motivo", "Estado en Epresis", "WhatsApp", "Distribuidor", "Incidencia", "Teléfono"])
        self.details.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.details.setAlternatingRowColors(True)
        self.details.verticalHeader().hide()
        self.details.verticalHeader().setDefaultSectionSize(45)
        for col, width in enumerate((98, 135, 164, 173, 145, 185, 112, 145)):
            self.details.setColumnWidth(col, width)
        box.addWidget(self.details, 1)
        self.tabs.addTab(panel, "Guías")
        layout.addWidget(self.tabs, 1)
        actions = QHBoxLayout()
        self.feedback = QLabel()
        actions.addWidget(self.feedback, 1)
        actions.addWidget(button("Cerrar", self.accept))
        self.copy_button = button("Copiar resumen del período", self.copy_summary, True)
        actions.addWidget(self.copy_button)
        layout.addLayout(actions)
        self.table.cellClicked.connect(self.open_cell)
        self.table.cellActivated.connect(self.open_cell)
        self.detail_key = (None, "total")
        self.tabs.currentChanged.connect(self.fill_details)

    def open_cell(self, row, col):
        if QApplication.keyboardModifiers() & (Qt.ControlModifier | Qt.ShiftModifier):
            return
        if len(self.table.selectedIndexes()) > 1:
            return
        code = self.MOTIVES[row][0]
        stage = self.STAGES[max(0, col - 1)][0]
        self.detail_key = code, stage
        if self.tabs.currentIndex() != 1:
            self.tabs.setCurrentIndex(1)
        else:
            self.fill_details(1)

    def show_all(self):
        self.table.setCurrentCell(len(self.MOTIVES) - 1, 1)
        self.detail_key = None, "total"
        self.fill_details(1)

    def fill_details(self, tab):
        if tab != 1:
            return
        code, stage = self.detail_key
        rows = self.groups[code, stage]
        motive = dict(self.MOTIVES)[code] if code else "Todos los motivos"
        title = motive if stage == "total" else f"{motive} · {dict(self.STAGES)[stage]}"
        count = f"{len(rows)} guías" if len(rows) != 1 else "1 guía"
        self.detail_title.setText(f"{title} · {count}" if rows else f"{title} · Sin guías")
        self.reset.setEnabled(self.detail_key != (None, "total"))
        self.details.setRowCount(0)
        self.details.setRowCount(len(rows))
        for index, row in enumerate(rows):
            values = (row.guide, row.receipt, ISSUES[row.issue], row.status, row.result,
                      row.driver, date.fromisoformat(row.day).strftime("%d/%m/%Y"), row.phone)
            for col, value in enumerate(values):
                cell = QTableWidgetItem(value or "—")
                cell.setToolTip(value or "")
                self.details.setItem(index, col, cell)
        self.details.scrollToTop()
        self.details.horizontalScrollBar().setValue(0)

    def copy_summary(self):
        QApplication.clipboard().setText(self.summary.toPlainText())
        self.feedback.setText("Resumen del período copiado.")


class IncidentTask(QThread):
    progress = Signal(str)

    def __init__(self, owner, start, end, message, tracking, closeout=False):
        super().__init__(owner)
        self.module = owner.module
        self.start_day, self.end_day = start, end
        self.message, self.tracking = message, tracking
        self.closeout = closeout
        self.pin = None
        self.sync_only = False
        self.result = None
        self.error = ""
        self.stop = Event()

    def run(self):
        try:
            self.result = asyncio.run(service.run(
                self.module, self.start_day, self.end_day, self.progress.emit, self.stop.is_set,
                message=self.message, tracking_only=self.tracking, pin=self.pin, sync_only=self.sync_only))
        except IncidentError as exc:
            self.error = str(exc)
        except Exception:
            self.error = ("No pude terminar la consulta. Revisá la sesión de Epresis y que no haya "
                          "otra búsqueda en curso. Se conserva el último registro.")


class IncidenciasPage(QScrollArea):
    back_requested = Signal()

    def __init__(self, module):
        super().__init__()
        self.module = module
        self.address = module == ADDRESS
        self.task = None
        self.rows, self.images = [], {}
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.NoFrame)
        body = QWidget()
        self.setWidget(body)
        root = QVBoxLayout(body)
        root.setContentsMargins(0, 0, 4, 0)
        root.setSpacing(6)
        heading = QHBoxLayout()
        heading.addWidget(button("← Inicio", self.back_requested.emit))
        title = QLabel("Domicilio incorrecto" if self.address else "Devoluciones")
        title.setStyleSheet("font-size:22px;font-weight:700;")
        heading.addWidget(title)
        heading.addStretch()
        self.link_team = button("Vincular equipo", self.link)
        heading.addWidget(self.link_team)
        self.stop = button("Detener pendientes", self.stop_batch)
        self.stop.hide()
        heading.addWidget(self.stop)
        self.send = button("Buscar y enviar hoy", lambda: self.start(send=True), True)
        heading.addWidget(self.send)
        root.addLayout(heading)
        caption = QLabel("El botón busca todas las incidencias de hoy y envía por Baileys a cada cliente con teléfono."
                         if self.address else "Envía por Baileys todas las incidencias de hoy de los tres motivos. Omite los paquetes en devolución o devueltos.")
        caption.setWordWrap(True)
        caption.setStyleSheet("color:#bcb8d1")
        root.addWidget(caption)

        self.notice = QLabel()
        self.notice.setTextFormat(Qt.PlainText)
        self.notice.setWordWrap(True)
        self.notice.setStyleSheet("color:#b7dcff; font-size:12px")
        root.addWidget(self.notice)
        self.notices = DriverNotices()
        root.addWidget(self.notices)
        self.has_history = False
        split = panel_splitter()
        root.addWidget(split, 1)
        top = QWidget()
        edit = QVBoxLayout(top)
        edit.setContentsMargins(0, 0, 0, 2)
        edit.setSpacing(5)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Mensaje al cliente" if self.address else "Mensaje al distribuidor"))
        bar.addStretch()
        insert = QPushButton("Insertar dato")
        menu = QMenu(insert)
        for key in FIELDS[module]:
            label = key.replace("_", " ").capitalize()
            if key == "pedidos":
                label = "Guía, estado, seller y dirección"
            menu.addAction(label).triggered.connect(lambda checked=False, k=key: self.insert(k))
        insert.setMenu(menu)
        bar.addWidget(insert)
        bar.addWidget(button("Usar original", lambda: self.editor.setPlainText(DEFAULTS[module])))
        bar.addWidget(button("Guardar texto", self.save))
        edit.addLayout(bar)
        self.editor = QPlainTextEdit()
        self.editor.setMinimumHeight(76)
        self.editor.setPlainText(service.template(module))
        edit.addWidget(self.editor, 1)
        self.helper = QLabel()
        self.helper.setStyleSheet("color:#c5b9ff;font-size:12px")
        self.helper.setWordWrap(True)
        edit.addWidget(self.helper)
        split.addWidget(top)
        self.top = top
        bottom = QWidget()
        layout = QVBoxLayout(bottom)
        layout.setContentsMargins(0, 2, 0, 0)
        layout.setSpacing(5)
        toolbar = QHBoxLayout()
        toolbar.addWidget(QLabel("Estadísticas"))
        toolbar.addStretch()
        self.since, self.until = date_field(), date_field()
        for name, field in (("Desde", self.since), ("Hasta", self.until)):
            toolbar.addWidget(QLabel(name))
            toolbar.addWidget(field)
            field.dateChanged.connect(self.load_local)
        self.today = button("Hoy", self.select_today)
        toolbar.addWidget(self.today)
        self.refresh = button("Actualizar", self.start)
        self.refresh.setToolTip("Consultá el rango en Epresis sin enviar mensajes.")
        self.send.setToolTip("Envía todos los avisos pendientes de hoy. Los filtros sólo afectan a la tabla.")
        toolbar.addWidget(self.refresh)
        if not self.address:
            self.closeout = button("Ver cierre", lambda: self.start(closeout=True))
            self.closeout.setToolTip("Actualizá todo el período y copiá el cierre. No se envían mensajes.")
            toolbar.addWidget(self.closeout)
        layout.addLayout(toolbar)
        metrics = QGridLayout()
        metrics.setSpacing(5)
        self.metrics = {}
        fields = ([("total", "Incidencias"), ("contacts", "Clientes contactados"),
                   ("sent", "Guías avisadas"), ("no_phone", "Sin teléfono")]
                  if self.address else
                  [("total", "Incidencias"), (97, "Cancelados"), (51, "Rechazados"), (119, "Segunda visita"),
                   ("sent", "Gestionados con aviso"), ("pending", "Sin iniciar"),
                   ("started", "En proceso"), ("closed", "Devueltos")])
        for i, (key, label) in enumerate(fields):
            tile = button("", lambda checked=False, k=key: self.choose(k))
            tile.setCheckable(True)
            tile.setStyleSheet("QPushButton {padding:5px 4px;font-size:12px; min-height:36px;}")
            self.metrics[key] = (tile, label)
            metrics.addWidget(tile, i // 4, i % 4)
        layout.addLayout(metrics)
        if not self.address:
            self.tracking_info = QLabel()
            self.tracking_info.setStyleSheet("color:#c5b9ff;font-size:12px")
            self.tracking_info.setWordWrap(True)
            layout.addWidget(self.tracking_info)
        search = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setClearButtonEnabled(True)
        self.query.setPlaceholderText("Filtrá la tabla por guía, remito, nombre, estado, seller…")
        self.query.textChanged.connect(self.filter_rows)
        search.addWidget(self.query, 1)
        self.scope = QComboBox()
        for key, (_, label) in self.metrics.items():
            self.scope.addItem("Todos" if key == "total" else label, key)
        self.scope.addItem("Sin confirmar", "uncertain")
        if self.address:
            self.scope.addItem("Sin verificar en Epresis", "unknown")
            self.scope.addItem("Sin teléfono con QR Flex", "qr")
        else:
            self.scope.addItem("Por devolver con aviso", "waiting")
            self.scope.addItem("Sin aviso confirmado", "not_managed")
            self.scope.addItem("En proceso con o sin aviso", 135)
            self.scope.addItem("Devueltos con o sin aviso", 136)
            self.scope.addItem("Sin contacto verificado", "no_phone")
        self.scope.currentIndexChanged.connect(self.filter_rows)
        search.addWidget(self.scope)
        self.visible = QLabel()
        search.addWidget(self.visible)
        layout.addLayout(search)
        self.table = CopyableTableWidget()
        columns = ["Guía", "Cliente" if self.address else "Distribuidor", "Teléfono", "WhatsApp",
                   "QR" if self.address else "Motivo", "Estado en Epresis", "Remito", "Incidencia",
                   "Aviso enviado", "Seller", "Dirección"]
        self.table.setColumnCount(len(columns))
        self.table.setHorizontalHeaderLabels(columns)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(47)
        self.table.setMinimumHeight(127)
        for i, width in enumerate((80, 157, 135, 165, 112 if self.address else 147, 168, 125, 108, 134, 155, 210)):
            self.table.setColumnWidth(i, width)
        layout.addWidget(self.table, 1)
        split.addWidget(bottom)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([185, 480])
        self.timer = QTimer(self)
        self.timer.setInterval(300_000)
        self.timer.timeout.connect(self.track)
        self.editor.textChanged.connect(self.validate)
        self.load_local()

    def showEvent(self, event):
        super().showEvent(event)
        if not self.task and service.team_configured():
            self.start(sync_only=True)
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def select_today(self):
        day = operation_date()
        for field in (self.since, self.until):
            field.setDate(QDate(day.year, day.month, day.day))

    def dates(self):
        return self.since.date().toPython(), self.until.date().toPython()

    def insert(self, key):
        self.editor.insertPlainText("{" + key + "}")
        self.editor.setFocus()

    def save(self):
        try:
            service.save_template(self.module, self.editor.toPlainText().strip())
        except IncidentError as e:
            self.notice.setText(str(e))
            return False
        except Exception:
            self.notice.setText("No pude guardar el texto en la configuración de esta PC.")
            return False
        self.notice.setText("Mensaje guardado.")
        return True

    def validate(self):
        valid = False
        try:
            keys = variables(self.module, self.editor.toPlainText())
            if self.address:
                hint = "Sin teléfono, podés escanear el QR Flex desde la tabla."
            elif keys.intersection({"guia", "remito", "seller", "direccion"}):
                hint = "Se envía un mensaje por pedido con guía, estado, seller y dirección."
            elif "estado" in keys:
                hint = "Con {estado} se agrupan las guías por distribuidor y motivo."
            else:
                hint = "Un aviso por distribuidor. Cada pedido incluye guía, estado, seller y dirección."
            if self.dates() != (operation_date(), operation_date()):
                hint = "Para enviar, seleccioná Hoy. Los rangos anteriores son de consulta."
            else:
                valid = True
        except IncidentError as error:
            hint = str(error)
        self.helper.setText(hint)
        self.send.setEnabled(valid and self.task is None)

    def load_local(self):
        if self.task:
            return
        self.images = {}
        start, end = self.dates()
        self.rows = []
        if start <= end <= operation_date():
            try:
                with closing(service.history(load_config())) as db:
                    self.rows = db.read(self.module, start, end)
                self.notice.setText("Historial de esta PC. Tocá Actualizar para consultar Epresis sin enviar.")
            except Exception:
                self.notice.setText("No pude leer el historial de esta PC.")
        else:
            self.notice.setText("Revisá las fechas. El rango debe terminar como máximo hoy.")
        self.populate()
        self.validate()

    def link(self):
        pin, ok = QInputDialog.getText(self, "Vincular equipo",
            "Ingresá el PIN de SmartPost Web. Se compartirá el historial de ambos módulos con el equipo.",
            QLineEdit.Password)
        if ok and pin.strip():
            self.start(pin=pin.strip(), sync_only=True)

    def track(self):
        if self.isVisible() and not self.task and service.team_configured():
            self.start(tracking=True, sync_only=self.address or not self.has_history)

    def start(self, checked=False, *, send=False, tracking=False, closeout=False, pin=None, sync_only=False):
        if self.task:
            return
        start, end = self.dates()
        if not start <= end <= operation_date():
            self.notice.setText("Revisá las fechas del rango.")
            return
        if send:
            if (start, end) != (operation_date(), operation_date()) or not self.save():
                return
            self.query.clear()
            self.scope.setCurrentIndex(0)
        self.task = IncidentTask(self, start, end, self.editor.toPlainText().strip() if send else None,
                                 tracking, closeout=closeout)
        if not self.address:
            self.closeout.setEnabled(False)
        self.task.pin, self.task.sync_only = pin, sync_only
        self.link_team.setEnabled(False)
        self.task.progress.connect(self.notice.setText)
        self.task.finished.connect(self.finished)
        for control in (self.since, self.until, self.refresh, self.today, self.send):
            control.setEnabled(False)
        self.top.setEnabled(not send)
        self.stop.setVisible(send)
        self.stop.setEnabled(True)
        self.notice.setText("Sincronizando con el equipo…" if sync_only else "Conectando con Epresis…")
        self.task.start()

    def stop_batch(self):
        if self.task:
            self.task.stop.set()
            self.stop.setEnabled(False)
            self.notice.setText("Se detendrán los mensajes pendientes.")

    def finished(self):
        task, self.task = self.task, None
        task.deleteLater()
        self.link_team.setEnabled(True)
        if not self.address:
            self.closeout.setEnabled(True)
        self.stop.hide()
        for control in (self.since, self.until, self.refresh, self.today, self.top):
            control.setEnabled(True)
        self.validate()
        if self.dates() != (task.start_day, task.end_day):
            self.load_local()
            return
        if task.error:
            self.load_local()
            self.notice.setText(task.error)
            return
        self.rows = task.result.rows
        self.images = task.result.images
        self.populate()
        unknown = sum(not row.verified for row in task.result.rows)
        warning = f" · Sin verificar: {unknown}" if unknown else ""
        info = task.result.info
        if not self.address:
            info += " Seguimiento cada 5 min con el panel abierto."
        self.notice.setText(f"{business_now():%H:%M} · {info}{warning}")
        if task.closeout:
            self.timer.stop()
            dialog = ReturnCloseout(self, self.rows, task.start_day, task.end_day)
            dialog.exec()
            dialog.deleteLater()
            if self.isVisible():
                self.timer.start()

    def populate(self):
        self.has_history = bool(self.rows)
        if not self.address:
            self.rows = return_rows(self.rows)
        self.notices.refresh([row.guide for row in self.rows])
        data = totals(self.rows)
        if not self.address:
            self.tracking_info.setText(
                f"Con aviso · Por devolver: {data['waiting']} (sin iniciar + en proceso) · "
                f"Sin aviso confirmado: {data['not_managed']}")
        for key, (tile, label) in self.metrics.items():
            tile.setText(f"{data[key]}\n{label}")
        self.table.setRowCount(0)
        self.table.setRowCount(len(self.rows))
        self.index = []
        for i, row in enumerate(self.rows):
            moment = datetime.fromisoformat(row.sent_at).strftime("%d/%m %H:%M") if row.sent_at else ""
            qr = "Ver QR" if row.key in self.images else row.qr
            values = (row.guide, row.name, row.phone, row.result, qr if self.address else ISSUES[row.issue],
                      row.status, row.receipt, date.fromisoformat(row.day).strftime("%d/%m/%Y"),
                      moment, row.seller, row.address)
            self.index.append(normalize_text(" ".join((*values, row.qr))))
            for col, value in enumerate(values):
                cell = QTableWidgetItem(value or "—")
                cell.setToolTip(value or "")
                self.table.setItem(i, col, cell)
            if row.key in self.images:
                btn = button("Ver QR Flex", lambda checked=False, r=row: self.view_qr(r), True)
                btn.setStyleSheet("QPushButton {padding:4px}")
                self.table.setCellWidget(i, 4, btn)
        self.filter_rows()

    def choose(self, key):
        self.query.clear()
        self.scope.setCurrentIndex(self.scope.findData(key))
        self.filter_rows()

    def filter_rows(self):
        scope = self.scope.currentData()
        for key, (tile, _) in self.metrics.items():
            tile.setChecked(key == scope)
        terms = normalize_text(self.query.text()).split()
        visible = 0
        for i, row in enumerate(self.rows):
            match = (scope == "total" or scope == row.issue or
                     (scope in (135, 136) and row.verified and row.current == scope) or
                     (scope in ("sent", "contacts") and row.notified) or
                     (scope == "no_phone" and not row.phone and row.verified and row.current == row.issue) or
                     (scope == management_stage(row)) or
                     (scope == "waiting" and management_stage(row) in ("pending", "started")) or
                     (scope == "uncertain" and (row.delivery in ("sending", "unconfirmed") or row.prior_notice == "unconfirmed")) or
                     (scope == "unknown" and not row.verified) or
                     (scope == "qr" and row.qr == FLEX))
            show = match and all(t in self.index[i] for t in terms)
            self.table.setRowHidden(i, not show)
            visible += int(show)
        self.visible.setText(f"{visible} de {len(self.rows)}")

    def view_qr(self, row):
        dialog = QDialog(self)
        dialog.setWindowTitle(f"QR Flex · Guía {row.guide}")
        box = QVBoxLayout(dialog)
        pix = QPixmap()
        if not pix.loadFromData(self.images[row.key]):
            self.notice.setText("No pude abrir el QR. Actualizá las incidencias.")
            return
        label = QLabel()
        label.setStyleSheet("background:white; padding:18px")
        label.setAlignment(Qt.AlignCenter)
        size = min(500, int(self.screen().availableGeometry().height() * .6))
        label.setPixmap(pix.scaled(size, size, Qt.KeepAspectRatio, Qt.FastTransformation))
        box.addWidget(label)
        box.addWidget(button("Cerrar", dialog.accept))
        dialog.exec()
        dialog.deleteLater()

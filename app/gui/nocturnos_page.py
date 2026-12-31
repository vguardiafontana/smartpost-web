import asyncio
from collections import Counter
from dataclasses import replace
from app.gui.copyable import CheckDelegate, CopyableListWidget, CopyableTableWidget
from app.core.utils import normalize_text
from functools import partial

from PySide6.QtCore import QDate, Qt, QThread, Signal, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFormLayout,
    QGroupBox, QHBoxLayout, QMenu, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea,
    QTableWidgetItem, QVBoxLayout, QWidget, QSizePolicy, QListWidgetItem,
)

from app.core.dates import operation_date
from app.nocturnos import service as night
from app.nocturnos.reports import produce, group_name


async def panel_counts(start, end, service, credentials=None, *, session):
    door, route = await night.clover(start, end, service, credentials, session=session)
    flex_door = door
    if service != "flex":
        try:
            flex_door, _ = await night.clover(start, end, "flex", session=session)
        except Exception:
            # Conservar los contadores elegidos sin habilitar un cierre sin verificar.
            flex_door = None
    return door, route, flex_door


class Task(QThread):
    progress = Signal(str)

    def __init__(self, parent, action, fn):
        super().__init__(parent)
        self.action, self.fn = action, fn
        self.error = ""

    def run(self):
        try:
            self.result = asyncio.run(self.fn())
        except night.NightError as exc:
            self.error = str(exc)
        except Exception as exc:
            hint = {
                "send": "No pude procesar el reporte. Revisá Clover y WhatsApp antes de repetir.",
                "export": "No pude generar el reporte. Revisá la conexión y la cuenta de Clover BI.",
                "counts": "Revisá la conexión y la vinculación de Clover BI.",
                "search": "Revisá la sesión de Epresis y cerrá otros procesos que la estén usando.",
                "apply": "El lote pudo quedar parcial. Verificá los estados en Epresis antes de repetir.",
            }
            self.error = f"{hint[self.action]} ({type(exc).__name__})"
        finally:
            self.fn = None


def combo(options):
    widget = QComboBox()
    for text, value in options:
        widget.addItem(text, value)
    return widget


def calendar(offset=0):
    day = operation_date()
    field = QDateEdit(QDate(day.year, day.month, day.day).addDays(offset))
    field.setCalendarPopup(True)
    field.setDisplayFormat("dd/MM/yyyy")
    return field


def button(title, handler, primary=False):
    widget = QPushButton(title)
    widget.setProperty("primary", primary)
    widget.clicked.connect(handler)
    return widget


def line(layout, *widgets):
    row = QHBoxLayout()
    for widget in widgets:
        row.addWidget(QLabel(widget) if isinstance(widget, str) else widget)
    row.addStretch()
    layout.addLayout(row)


OPTIONS = [("Sin cambio", None)] + [(name, value) for value, name in night.TARGETS.items()]
KINDS = [("Todos los QR", ""), ("Flex", night.FLEX), ("Ecommerce", night.ECOM),
         ("Sin verificar", night.UNKNOWN)]


COLUMNS = ("Guía", "Remito", "Seller", "Dirección", "Estado", "QR", "Nuevo estado")
FILTERS = COLUMNS + ("Guía agente", "Destinatario", "Servicio", "Fecha de ingreso")


def search_terms(text):
    # Conservar juntos los componentes de remitos como ABC-01.
    return [term for word in text.split() if (term := normalize_text(word))]


def field_values(row):
    state = night.STATES.get(row.state, night.TARGETS.get(row.state, "—"))
    return (row.guide, row.receipt, row.seller, row.address, state, row.kind,
            night.TARGETS.get(row.target, "Sin cambio"), row.agent, row.customer,
            "Same Day" if row.service == "SM" else row.service,
            row.day.strftime("%d/%m/%Y") if row.day else "")


class FilterList(CopyableListWidget):
    def mousePressEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        if item is not None and event.button() == Qt.LeftButton and not event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier):
            self.setCurrentItem(item)
            item.setCheckState(Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and not event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier):
            event.accept()
            return
        super().mouseReleaseEvent(event)


class ColumnFilter(QDialog):
    def __init__(self, parent, column, counts, selected):
        super().__init__(parent)
        self.setWindowTitle(f"Filtrar por {FILTERS[column].lower()}")
        self.resize(450, 460)
        self.values = set(selected)
        self.counts = counts
        self.items = {}
        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText(f"Buscar por {FILTERS[column].lower()}…")
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        self.listing = FilterList()
        self.listing.setItemDelegate(CheckDelegate(self.listing))
        self.listing.setStyleSheet("QListWidget {background:#252735; border:1px solid #393b50; border-radius:8px}"
                                   "QListWidget::item {padding:6px} QListWidget::item:hover {background:#35364a}")
        layout.addWidget(self.listing, 1)
        for value in sorted(counts.keys() | self.values, key=normalize_text):
            label = value or "Sin dato"
            item = QListWidgetItem(f"{label}  ·  {counts[value]}", self.listing)
            item.setToolTip(label)
            item.setData(Qt.UserRole, value)
            item.setCheckState(Qt.Checked if value in selected else Qt.Unchecked)
            self.items[value] = (item, normalize_text(label))
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.uncheck = button("Desmarcar todo", self.uncheck_all)
        self.uncheck.setStyleSheet("QPushButton {padding:4px 10px; font-size:12px}")
        summary = QHBoxLayout()
        summary.addWidget(self.hint, 1)
        summary.addWidget(self.uncheck)
        layout.addLayout(summary)
        self.remove = button("Quitar filtro", self.clear_filter)
        self.remove.setEnabled(bool(selected))
        self.apply = button("Aplicar", self.accept, True)
        self.apply.setDefault(True)
        line(layout, self.remove, button("Cancelar", self.reject), self.apply)
        self.search.textChanged.connect(self.update_matches)
        self.listing.itemChanged.connect(self.toggle)
        self.update_matches()

    def toggle(self, item):
        value = item.data(Qt.UserRole)
        if item.checkState() == Qt.Checked:
            self.values.add(value)
        else:
            self.values.discard(value)
        self.update_hint()

    def update_matches(self):
        terms = search_terms(self.search.text())
        self.found = set()
        for value, (item, label) in self.items.items():
            match = all(term in label for term in terms)
            item.setHidden(not match)
            if match:
                self.found.add(value)
        self.update_hint()

    def uncheck_all(self):
        self.listing.blockSignals(True)
        for value in self.values:
            self.items[value][0].setCheckState(Qt.Unchecked)
        self.listing.blockSignals(False)
        self.values.clear()
        self.update_hint()

    def update_hint(self):
        self.uncheck.setVisible(bool(self.values))
        if self.values:
            count = sum(self.counts[v] for v in self.values)
            text = f"Opciones marcadas: {len(self.values)} · Pedidos: {count}"
        elif self.found:
            text = "Marcá opciones o escribí para aplicar todas las coincidencias."
        else:
            text = "Sin coincidencias. Probá con otro texto."
        self.hint.setText(text)
        self.apply.setEnabled(bool(self.values or (self.found and self.search.text().strip())))

    def accept(self):
        if not self.apply.isEnabled():
            return
        if not self.values:
            self.values = self.found.copy()
        super().accept()

    def clear_filter(self):
        self.values.clear()
        super().accept()


class StateCombo(QComboBox):
    def wheelEvent(self, event):
        # Desplazarse por la tabla no cambia ninguna decisión.
        event.ignore()


class LabelViewer(QDialog):
    def __init__(self, owner, initial):
        super().__init__(owner)
        self.owner = owner
        self.setWindowTitle("Códigos QR de Epresis")
        self.resize(1030, 880)
        layout = QVBoxLayout(self)
        self.kind = combo(KINDS)
        self.kind.setCurrentIndex(owner.kind.currentIndex())
        self.search = QLineEdit(owner.query.text())
        self.search.setPlaceholderText("Buscá por dirección, guía, remito, seller o destinatario")
        self.search.setClearButtonEnabled(True)
        filters = QHBoxLayout()
        filters.addWidget(self.kind)
        filters.addWidget(self.search, 1)
        layout.addLayout(filters)
        if owner.column_filters:
            active = QLabel(owner.filter_description())
            active.setTextFormat(Qt.PlainText)
            active.setWordWrap(True)
            layout.addWidget(active)
        self.caption = QLabel()
        self.caption.setAlignment(Qt.AlignCenter)
        self.caption.setTextFormat(Qt.PlainText)
        self.caption.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        layout.addWidget(self.caption)
        self.photo = QLabel()
        self.photo.setAlignment(Qt.AlignCenter)
        self.photo.setMinimumSize(250, 240)
        self.photo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.photo.setStyleSheet("background:white;color:#181822;")
        self.previous = button("← Anterior", lambda: self.step(-1))
        self.next = button("Siguiente →", lambda: self.step(1))
        panel = QHBoxLayout()
        panel.addWidget(self.previous)
        panel.addWidget(self.photo, 1)
        panel.addWidget(self.next)
        layout.addLayout(panel, 1)
        line(layout, button("Volver a la lista", self.accept))
        for btn in self.findChildren(QPushButton):
            btn.setAutoDefault(False)
            btn.setFocusPolicy(Qt.NoFocus)
        self.kind.setFocusPolicy(Qt.ClickFocus)
        self.photo.setFocusPolicy(Qt.StrongFocus)
        self.search.returnPressed.connect(self.photo.setFocus)
        self.search.textChanged.connect(self.reload)
        self.kind.currentIndexChanged.connect(self.reload)
        self.reload()
        if initial in self.matches:
            self.pos = self.matches.index(initial)
            self.render()
        self.photo.setFocus()

    def reload(self):
        self.matches = self.owner.matches(self.kind.currentData(), self.search.text())
        self.pos = 0
        self.render()

    def step(self, delta):
        if 0 <= self.pos + delta < len(self.matches):
            self.pos += delta
            self.render()
        self.photo.setFocus()

    def keyPressEvent(self, event):
        if not self.search.hasFocus():
            if event.key() in (Qt.Key_Left, Qt.Key_Right):
                self.step(1 if event.key() == Qt.Key_Right else -1)
                return
        super().keyPressEvent(event)

    def render(self):
        count = len(self.matches)
        row = self.owner.rows[self.matches[self.pos]] if count else None
        self.previous.setEnabled(self.pos > 0)
        self.next.setEnabled(self.pos + 1 < count)
        self.pix = QPixmap()
        self.photo.clear()
        if row is None:
            self.caption.setText("Sin coincidencias")
            return
        self.caption.setText(f"{self.pos+1} / {count}    ·    Guía {row.guide}    ·    {row.kind}    ·    {night.STATES.get(row.state, night.TARGETS.get(row.state, "—"))}")
        if row.image and self.pix.loadFromData(row.image):
            self.fit()
        else:
            self.photo.setText("No se pudo verificar el QR de esta guía.")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def fit(self):
        if hasattr(self, "pix") and not self.pix.isNull():
            side = max(1, int(min(self.photo.width(), self.photo.height()) * 0.87))
            self.photo.setPixmap(self.pix.scaled(side, side, Qt.KeepAspectRatio, Qt.FastTransformation))


class NocturnosPage(QScrollArea):
    back_requested = Signal()

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.NoFrame)
        body = QWidget()
        self.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(2, 0, 2, 0)
        layout.setSpacing(6)
        title = QLabel("Reportes nocturnos")
        title.setStyleSheet("font-size:22px;font-weight:700")
        self.rows = []
        self.index = []
        self.column_filters = {}
        self.service = combo([("FLEX", "flex"), ("Same Day", "ecommerce"),
                              ("24-48", "ecommerce2448"), ("Todos", night.ALL)])
        self.state = combo([("En la puerta", [night.DOOR]), ("En ruta", [night.ROUTE]),
                            ("Ambos", [night.DOOR, night.ROUTE])])
        self.start, self.end = calendar(), calendar(1)
        self.export21 = button("Enviar 21 · FLEX", lambda: self.export(21, "flex", send=True), True)
        self.export23 = button("Enviar 23 · FLEX", lambda: self.export(23, "flex", send=True), True)
        self.export_sd = button("Enviar Same Day", lambda: self.export(23, "ecommerce", send=True), True)
        self.local = QPushButton("Exportar sin enviar")
        self.local.setStyleSheet("QPushButton {font-size:12px; padding:6px 22px 6px 10px;}")
        menu = QMenu(self.local)
        self.local21 = menu.addAction("21 h · Efectividad por zona · FLEX")
        self.local21.triggered.connect(lambda: self.export(21, "flex"))
        menu.addAction("23 h · FLEX + En ruta").triggered.connect(lambda: self.export(23, "flex"))
        menu.addAction("Same Day + En ruta").triggered.connect(lambda: self.export(23, "ecommerce"))
        self.local.setMenu(menu)
        line(layout, button("← Inicio", self.back_requested.emit), title,
             button("Vincular Clover BI", self.link))
        line(layout, self.export21, self.export23, self.export_sd, self.local)
        self.destinations = QLabel()
        self.destinations.setTextFormat(Qt.PlainText)
        self.destinations.setWordWrap(True)
        layout.addWidget(self.destinations)
        self.session = {}
        self.polling = False
        self.pending_link = None
        self.revision = 0
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(10000)
        self.timer.timeout.connect(self.poll)
        group = QGroupBox("Corte personalizado   ·   Clover BI y Epresis")
        top = QVBoxLayout(group)
        layout.addWidget(group)
        line(top, "Desde", self.start, "Hasta", self.end, self.service, self.state,
             button("Buscar etiquetas", self.search, True))
        self.metrics = QLabel()
        self.metrics.setStyleSheet("font-size:16px;font-weight:600;color:#c3b8ff")
        line(top, self.metrics, button("Consultar Clover", self.counts))
        self.kind = combo(KINDS)
        self.query = QLineEdit()
        self.query.setPlaceholderText("Dirección, guía, remito, seller, destinatario…")
        self.query.setClearButtonEnabled(True)
        self.filter_button = QPushButton("Filtros")
        self.filter_button.setStyleSheet("QPushButton {padding:8px 22px 8px 12px}")
        menu = QMenu(self.filter_button)
        self.filter_actions = []
        for i, name in enumerate(FILTERS):
            action = menu.addAction(name)
            action.triggered.connect(lambda checked=False, col=i: self.open_filter(col))
            self.filter_actions.append(action)
        self.filter_button.setMenu(menu)
        self.filter_info = QLabel()
        self.filter_info.setTextFormat(Qt.PlainText)
        self.filter_info.setWordWrap(True)
        self.filter_info.setStyleSheet("color:#c3b8ff")
        self.clear_btn = button("Limpiar filtros", self.clear_filters)
        self.clear_btn.setStyleSheet("QPushButton {padding:4px 10px; font-size:12px}")
        self.view = button("Ver etiquetas", self.preview, True)
        self.copy = button("Copiar guías", self.copy_visible)
        tools = QHBoxLayout()
        for w in [self.kind, self.query, self.filter_button, self.view, self.copy]:
            tools.addWidget(w, 1 if w is self.query else 0)
        layout.addLayout(tools)
        self.summary = QLabel()
        line(layout, self.summary, self.clear_btn)
        layout.addWidget(self.filter_info)
        self.table = CopyableTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        header = self.table.horizontalHeader()
        header.setSectionsClickable(True)
        header.sectionClicked.connect(self.open_filter)
        header.setToolTip("Tocá el título de una columna para filtrar")
        self.table.setEditTriggers(CopyableTableWidget.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(43)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setAlternatingRowColors(True)
        self.table.setMinimumHeight(165)
        self.table.cellDoubleClicked.connect(lambda i, col: self.preview(i))
        for i, width in enumerate([90, 122, 155, 174, 105, 105, 167]):
            self.table.setColumnWidth(i, width)
        layout.addWidget(self.table, 1)
        self.bulk = combo(OPTIONS)
        self.bulk.setCurrentIndex(1)
        self.assign_btn = button("Asignar a visibles", self.assign_visible)
        self.apply = button("Aplicar cambios", self.confirm, True)
        line(layout, self.bulk, self.assign_btn, self.apply)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setTextFormat(Qt.PlainText)
        layout.addWidget(self.notice)
        self.kind.currentIndexChanged.connect(self.refresh)
        self.query.textChanged.connect(self.refresh)
        self.state.currentIndexChanged.connect(self.reset)
        for signal in [self.start.dateChanged, self.end.dateChanged, self.service.currentIndexChanged]:
            signal.connect(self.clear_metrics)
            signal.connect(self.reset)
        self.clear_metrics()
        self.reset()

    def clear_metrics(self):
        self.revision += 1
        self.export21.setEnabled(False)
        self.local21.setEnabled(False)
        self.metrics.setText("Clover BI     ·     En la puerta   —          En ruta   —")

    def show_metrics(self, result):
        door, route, flex_door = result
        self.export21.setEnabled(flex_door == 0)
        self.local21.setEnabled(flex_door == 0)
        self.export21.setToolTip("Disponible cuando no quedan pedidos FLEX en la puerta.")
        text = f"Clover BI     ·     En la puerta   {door}          En ruta   {route}"
        if self.service.currentData() != "flex":
            text += f"     ·     FLEX en la puerta   {flex_door if flex_door is not None else '—'}"
        self.metrics.setText(text)

    def reset(self):
        self.rows, self.index = [], []
        self.table.setRowCount(0)
        self.clear_filters()
        self.notice.setText("Elegí los filtros y buscá etiquetas. Consultar Clover sólo actualiza los contadores.")

    def link(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Vincular Clover BI")
        form = QFormLayout(dialog)
        user, password = QLineEdit(), QLineEdit()
        password.setEchoMode(QLineEdit.Password)
        form.addRow("Correo", user)
        form.addRow("Contraseña", password)
        form.addRow(QLabel("La cuenta se guarda en las credenciales de Windows."))
        buttons = QDialogButtonBox()
        buttons.addButton("Vincular", QDialogButtonBox.AcceptRole)
        buttons.addButton("Cancelar", QDialogButtonBox.RejectRole)
        form.addRow(buttons)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        if dialog.exec() and user.text().strip() and password.text():
            self.counts((user.text().strip(), password.text()))
        password.clear()
        dialog.deleteLater()

    def filters(self):
        return self.start.date().toPython(), self.end.date().toPython(), self.service.currentData()

    def showEvent(self, event):
        super().showEvent(event)
        self.clear_metrics()
        self.update_export_labels()
        self.timer.start()
        self.poll()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def poll(self):
        if self.isVisible() and not self.polling:
            self.counts(automatic=True)

    def counts(self, credentials=None, automatic=False):
        if self.polling:
            if credentials:
                self.pending_link = credentials
                self.clear_metrics()
                return
            if not automatic:
                self.notice.setText("Clover se está actualizando. Probá en unos segundos.")
            return
        if credentials:
            self.clear_metrics()
        self.polling = True
        task = Task(self, "counts", partial(panel_counts, *self.filters(), credentials or None,
                                            session=self.session))
        task.version = self.revision
        task.manual = not automatic
        task.finished.connect(self.counts_done)
        task.start()

    def counts_done(self):
        task = self.sender()
        self.polling = False
        task.deleteLater()
        if self.pending_link:
            credentials, self.pending_link = self.pending_link, None
            self.counts(credentials)
            return
        if task.version != self.revision:
            self.poll()
            return
        if task.error:
            self.clear_metrics()
            self.metrics.setToolTip(task.error)
            if task.manual:
                QMessageBox.warning(self, "Clover BI", task.error)
            return
        self.show_metrics(task.result)
        self.metrics.setToolTip("Actualización automática cada 10 segundos.")
        if task.manual:
            self.notice.setText("Contadores actualizados desde Clover BI.")

    def update_export_labels(self):
        cfg = night.load_config()
        g21, shared = (group_name(cfg, hour) or "Falta configurar el grupo" for hour in (21, 23))
        self.destinations.setText(f"WhatsApp    ·    21 h → {g21}    ·    FLEX y Same Day → {shared}")

    def export(self, hour, forced_service=None, *, send=False):
        if hour == 21 and not self.export21.isEnabled():
            return
        cfg = night.load_config()
        if send and not group_name(cfg, hour):
            QMessageBox.warning(self, "Falta el grupo de WhatsApp",
                                f"Completá el grupo de las {hour} en Configuración → WhatsApp "
                                "o elegí Exportar sin enviar.")
            return
        start, end, service = self.filters()
        self.run_task("send" if send else "export",
                      partial(produce, cfg, hour, start, end, forced_service or service,
                              self.session.copy(), send=send))

    def search(self):
        self.reset()
        self.poll()
        self.run_task("search", partial(night.analyze, *self.filters(), self.state.currentData()))

    def run_task(self, action, fn):
        self.widget().setEnabled(False)
        self.notice.setText({"search":"Consultando Epresis…", "export":"Guardando el reporte sin enviar…",
                             "send":"Generando el reporte y enviando las fotos por Baileys…",
                             "apply":"Verificando guías y aplicando cambios…"}[action])
        task = Task(self, action, fn)
        if action == "search":
            task.fn = partial(fn, task.progress.emit)
        task.progress.connect(self.notice.setText)
        task.finished.connect(self.done)
        task.start()

    def done(self):
        task = self.sender()
        task.deleteLater()
        self.widget().setEnabled(True)
        if task.action in ("export", "send"):
            self.clear_metrics()
            self.poll()
        if task.error:
            self.notice.setText(task.error)
            QMessageBox.warning(self, "Reportes nocturnos", task.error)
            return
        if task.action in ("export", "send"):
            photo, status = task.result
            self.notice.setText(status)
            if task.action == "export":
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(photo.parent)))
        elif task.action == "search":
            self.rows = task.result
            self.populate()
            self.notice.setText("Revisá las propuestas. Sólo se aplican los cambios visibles."
                                if self.rows else "Sin guías en Epresis con esos filtros.")
        else:
            by_id = {str(item.get("input_value")): item for item in task.result}
            ok = 0
            for i in self.pending:
                row = self.rows[i]
                item = by_id.get(row.guide, {})
                success = item.get("change_status") in ("ok", "already_assigned")
                if success:
                    ok += 1
                    row.state = row.target
                    row.detail = "Confirmado"
                    self.index[i] = self.search_text(row)
                    self.table.item(i, 4).setText(night.TARGETS[row.target])
                else:
                    row.detail = item.get("change_message") or item.get("message") or "Sin confirmar"
                self.update_detail(i)
            self.refresh()
            self.notice.setText(f"Confirmados {ok} de {len(self.pending)}. Volvé a consultar para actualizar los totales.")

    def update_detail(self, i):
        row = self.rows[i]
        cell = self.table.item(i, 4 if row.submitted else 5)
        cell.setToolTip("\n".join(filter(None, (cell.text(), row.detail))))

    def populate(self):
        self.index = []
        self.table.setRowCount(len(self.rows))
        for i, row in enumerate(self.rows):
            self.index.append(self.search_text(row))
            for j, text in enumerate((*field_values(row)[:6], "")):
                if j == 2 and not text:
                    text = "—"
                cell = QTableWidgetItem(text)
                cell.setToolTip(text)
                self.table.setItem(i, j, cell)
            self.update_detail(i)
            widget = StateCombo()
            for name, value in OPTIONS:
                if row.state != value:
                    widget.addItem(name, value)
            widget.setCurrentIndex(widget.findData(row.target) if row.target else 0)
            widget.setEnabled(row.editable())
            widget.currentIndexChanged.connect(partial(self.changed, i))
            self.table.setCellWidget(i, 6, widget)
        self.refresh()

    def changed(self, i, index):
        self.rows[i].target = self.table.cellWidget(i, 6).itemData(index)
        self.refresh()

    @staticmethod
    def search_text(row):
        fields = field_values(row)
        # El nuevo estado es una propuesta, no el estado actual del pedido.
        return normalize_text(" ".join((*fields[:6], *fields[7:], row.label_text, row.service)))

    def matches(self, kind, query, skip=None):
        terms = search_terms(query)
        filters = [(col, values) for col, values in self.column_filters.items() if col != skip]
        result = []
        for i, row in enumerate(self.rows):
            if (kind and row.kind != kind) or not all(t in self.index[i] for t in terms):
                continue
            if filters:
                fields = field_values(row)
                if not all(fields[col] in values for col, values in filters):
                    continue
            result.append(i)
        return result

    def open_filter(self, column):
        if not self.rows:
            return
        indices = self.matches(self.kind.currentData(), self.query.text(), skip=column)
        counts = Counter(field_values(self.rows[i])[column] for i in indices)
        dialog = ColumnFilter(self, column, counts, self.column_filters.get(column, set()))
        if dialog.exec() == QDialog.Accepted:
            if dialog.values:
                self.column_filters[column] = dialog.values
            else:
                self.column_filters.pop(column, None)
            self.refresh()
        dialog.deleteLater()

    def filter_description(self):
        parts = []
        for col, values in self.column_filters.items():
            choices = sorted(v or "Sin dato" for v in values)
            extra = f" (+{len(choices)-2})" if len(choices) > 2 else ""
            parts.append(f"{FILTERS[col]}: {', '.join(choices[:2])}{extra}")
        return "   ·   ".join(parts)

    def clear_filters(self):
        self.column_filters.clear()
        self.kind.blockSignals(True)
        self.query.blockSignals(True)
        self.kind.setCurrentIndex(0)
        self.query.clear()
        self.kind.blockSignals(False)
        self.query.blockSignals(False)
        self.refresh()

    def selected(self):
        return [i for i in self.visible if self.rows[i].editable() and self.rows[i].target]

    def refresh(self):
        self.filter_button.setEnabled(bool(self.rows))
        self.filter_button.setText(f"Filtros ({len(self.column_filters)})" if self.column_filters else "Filtros")
        self.clear_btn.setVisible(bool(self.column_filters or self.query.text() or self.kind.currentData()))
        self.filter_info.setText(self.filter_description())
        self.filter_info.setVisible(bool(self.column_filters))
        for col, name in enumerate(FILTERS):
            active = col in self.column_filters
            self.filter_actions[col].setText(("✓  " if active else "") + name)
            if col < len(COLUMNS):
                self.table.horizontalHeaderItem(col).setText(name + ("  ●" if active else "  ▼"))
        self.visible = self.matches(self.kind.currentData(), self.query.text())
        visible = set(self.visible)
        for i in range(len(self.rows)):
            self.table.setRowHidden(i, i not in visible)
        counts = Counter(r.kind for r in self.rows)
        self.summary.setText(f"Epresis   {len(self.rows)}    ·    Flex   {counts[night.FLEX]}    ·    "
                             f"Ecommerce   {counts[night.ECOM]}    ·    Sin verificar   {counts[night.UNKNOWN]}    "
                             f"·    Visibles   {len(visible)}")
        self.view.setEnabled(bool(visible))
        self.copy.setEnabled(bool(visible))
        self.assign_btn.setEnabled(any(self.rows[i].editable() for i in visible))
        selected = self.selected()
        self.apply.setEnabled(bool(selected))
        self.apply.setText(f"Aplicar cambios visibles ({len(selected)})")

    def assign(self, i, target, refresh=True):
        row = self.rows[i]
        if not row.editable():
            return
        row.target = None if target == row.state else target
        widget = self.table.cellWidget(i, 6)
        widget.blockSignals(True)
        widget.setCurrentIndex(widget.findData(row.target) if row.target else 0)
        widget.blockSignals(False)
        if refresh:
            self.refresh()

    def assign_visible(self):
        for i in self.visible:
            self.assign(i, self.bulk.currentData(), False)
        self.refresh()
        self.notice.setText("Asignación preparada. Podés ajustar las excepciones en la tabla.")

    def copy_visible(self):
        QApplication.clipboard().setText("\n".join(self.rows[i].guide for i in self.visible))
        self.notice.setText("Copié las guías visibles.")

    def preview(self, initial=None):
        dialog = LabelViewer(self, initial if type(initial) is int else None)
        dialog.setWindowState(Qt.WindowMaximized)
        dialog.exec()
        dialog.deleteLater()

    def confirm(self):
        indices = self.selected()
        if not indices:
            return
        chosen = [replace(self.rows[i], image=b"", label_text="") for i in indices]
        counts = Counter(row.target for row in chosen)
        summary = "\n".join(f"{night.TARGETS[k]}: {v}" for k, v in counts.items())
        question = (f"Vas a cambiar {len(chosen)} guías visibles en Epresis.\n\n{summary}\n\n"
                    "Las ocultas quedan afuera. El QR no acredita una entrega. "
                    "Verificá los pedidos antes de confirmar. ¿Aplicar?")
        if QMessageBox.question(self, "Confirmar cambios reales", question,
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.pending = indices
        for i in indices:
            self.rows[i].submitted = True
            self.rows[i].detail = "Sin confirmar"
            self.update_detail(i)
            self.table.cellWidget(i, 6).setEnabled(False)
        self.refresh()
        self.run_task("apply", partial(night.apply_changes, chosen))

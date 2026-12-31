"""Selección y copiado de resultados de SmartPost Desktop."""
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QGuiApplication, QKeySequence, QMouseEvent
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QListWidget, QMenu,
    QPushButton, QStyledItemDelegate, QTableWidget,
)


_MODIFIERS = Qt.ControlModifier | Qt.ShiftModifier


class CheckDelegate(QStyledItemDelegate):
    def editorEvent(self, event, model, option, index):
        # Seleccionar un rango sobre una casilla no debe activar o desactivar un seller.
        if (event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick)
                and event.modifiers() & _MODIFIERS):
            return False
        return super().editorEvent(event, model, option, index)


class _CopySelection:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setStatusTip("Ctrl + clic para elegir celdas · Shift para un rango · Ctrl+A todo · Ctrl+C copiar")

    def _value(self, index):
        value = index.data()
        if value in ("", None):
            state = index.data(Qt.CheckStateRole)
            if state is not None:
                return "Sí" if Qt.CheckState(state) == Qt.Checked else "No"
            return ""
        return str(value)

    def selection_text(self):
        # selectedIndexes() de la vista excluye las filas y columnas ocultas.
        cells = {}
        columns = set()
        for index in self.selectedIndexes():
            cells.setdefault(index.row(), {})[index.column()] = self._value(index)
            columns.add(index.column())
        if not cells:
            return ""
        if len(cells) == len(columns) == 1:
            row = next(iter(cells.values()))
            return next(iter(row.values()))
        if isinstance(self, QTableWidget):
            columns = sorted(columns, key=self.visualColumn)
            rows = sorted(cells, key=self.visualRow)
        else:
            rows = sorted(cells)
        # Una columna por campo elegido. Los huecos nunca contienen datos sin seleccionar.
        def field(value):
            if any(c in value for c in "\t\r\n"):
                return '"' + value.replace('"', '""') + '"'
            return value
        return "\n".join("\t".join(field(cells[r].get(c, "")) for c in columns) for r in rows)

    def copy_selection(self):
        if self.selectionModel().hasSelection():
            QGuiApplication.clipboard().setText(self.selection_text())

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.Copy):
            self.copy_selection()
            event.accept()
        elif event.matches(QKeySequence.SelectAll):
            self.selectAll()
            event.accept()
        else:
            super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        index = self.indexAt(event.pos())
        if index.isValid() and not self.selectionModel().isSelected(index):
            self.setCurrentIndex(index)
        menu = QMenu(self)
        copy = menu.addAction("Copiar selección\tCtrl+C")
        copy.setEnabled(self.selectionModel().hasSelection())
        select = menu.addAction("Seleccionar todo\tCtrl+A")
        all_visible = menu.addAction("Copiar todo lo visible")
        action = menu.exec(event.globalPos())
        menu.deleteLater()
        if action == select or action == all_visible:
            self.selectAll()
        if action == copy or action == all_visible:
            self.copy_selection()


class CopyableResultCombo(QComboBox):
    """Resultados que se eligen de a uno sin modificar el destinatario al copiar."""

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.Copy) and self.currentIndex() >= 0:
            QGuiApplication.clipboard().setText(self.currentText())
            event.accept()
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        if not self.count():
            return
        menu = QMenu(self)
        current = menu.addAction("Copiar dato actual\tCtrl+C")
        current.setEnabled(self.currentIndex() >= 0)
        everything = menu.addAction("Copiar todos los resultados")
        action = menu.exec(event.globalPos())
        menu.deleteLater()
        if action == current:
            QGuiApplication.clipboard().setText(self.currentText())
        elif action == everything:
            QGuiApplication.clipboard().setText("\n".join(self.itemText(i) for i in range(self.count())))


class CopyableListWidget(_CopySelection, QListWidget):
    pass


class CopyableTableWidget(_CopySelection, QTableWidget):
    def setCellWidget(self, row, column, widget):
        super().setCellWidget(row, column, widget)
        if widget is not None:
            # Evitar que el control seleccione la celda por segunda vez al tomar el foco.
            widget.setFocusPolicy(Qt.TabFocus)
            widget.installEventFilter(self)

    def _value(self, index):
        widget = self.cellWidget(index.row(), index.column())
        if isinstance(widget, QComboBox):
            return widget.currentText()
        if isinstance(widget, QPushButton) and not self.item(index.row(), index.column()):
            return widget.property("copyValue") or widget.text()
        return super()._value(index)

    def eventFilter(self, watched, event):
        # Con modificadores el clic selecciona la celda en vez de abrir WhatsApp,
        # el QR o el selector de estado. El clic simple conserva la acción original.
        if watched.parent() == self.viewport():
            if (event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick)
                    and event.button() == Qt.LeftButton and event.modifiers() & _MODIFIERS):
                self.setFocus(Qt.MouseFocusReason)
                pos = watched.mapTo(self.viewport(), event.position())
                forwarded = QMouseEvent(event.type(), pos, event.globalPosition(), event.button(),
                                        event.buttons(), event.modifiers())
                watched.setFocusPolicy(Qt.NoFocus)
                try:
                    QApplication.sendEvent(self.viewport(), forwarded)
                finally:
                    watched.setFocusPolicy(Qt.TabFocus)
                return True
            if event.type() == QEvent.KeyPress and (
                    event.matches(QKeySequence.Copy) or event.matches(QKeySequence.SelectAll)):
                self.keyPressEvent(event)
                return True
        return super().eventFilter(watched, event)

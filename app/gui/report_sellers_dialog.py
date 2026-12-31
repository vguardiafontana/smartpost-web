"""ABM de sellers en Reportes Desktop."""
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QFormLayout,
    QTableWidgetItem, QHeaderView, QAbstractItemView, QPushButton,
    QLineEdit, QCheckBox, QLabel, QMessageBox, QDialogButtonBox, QWidget, QComboBox, QListWidgetItem)
from PySide6.QtCore import Qt
from app.gui.copyable import CheckDelegate, CopyableListWidget, CopyableTableWidget
from app.reportes import desktop_sellers
from app.reportes.filter_reports import SERVICES, desktop_options, save_desktop
from app.cambio_estado.states import STATES
from app.core.config import load_config

DAYS = ('Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom')


class FilterEditor(QDialog):
    def __init__(self, report=None, parent=None):
        super().__init__(parent)
        self.data = dict(report or {})
        self.setWindowTitle('Reporte por filtro'); self.resize(560, 500)
        layout = QVBoxLayout(self); form = QFormLayout(); layout.addLayout(form)
        self.name = QLineEdit(self.data.get('name', '')); form.addRow('Nombre del reporte', self.name)
        self.group = QLineEdit(self.data.get('group', '')); form.addRow('Grupo de WhatsApp', self.group)
        self.service = QComboBox(); self.service.addItem('Todos los servicios', '')
        for service in SERVICES[1:]: self.service.addItem(service, service)
        self.service.setCurrentIndex(max(0, self.service.findData(self.data.get('service', ''))))
        form.addRow('Servicio', self.service)
        layout.addWidget(QLabel('Estados incluidos (elegí uno o más)'))
        self.states = CopyableListWidget()
        self.states.setItemDelegate(CheckDelegate(self.states))
        layout.addWidget(self.states)
        for ident, label in STATES:
            item = QListWidgetItem(label); item.setData(Qt.UserRole, ident)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if ident in self.data.get('states', []) else Qt.Unchecked)
            self.states.addItem(item)
        self.enabled = QCheckBox('Reporte activo'); self.enabled.setChecked(self.data.get('enabled', True)); layout.addWidget(self.enabled)
        note = QLabel('Se usa la fecha elegida para Reportes. El servicio se filtra en el archivo descargado.'); note.setWordWrap(True); layout.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); layout.addWidget(buttons)

    def value(self):
        return {**self.data, 'name': self.name.text(), 'group': self.group.text(),
                'service': self.service.currentData(), 'enabled': self.enabled.isChecked(),
                'states': [self.states.item(i).data(Qt.UserRole) for i in range(self.states.count()) if self.states.item(i).checkState() == Qt.Checked]}


class SellerEditor(QDialog):
    def __init__(self, seller=None, parent=None):
        super().__init__(parent)
        self.original = seller['seller'] if seller else None
        self.setWindowTitle('Editar seller' if seller else 'Agregar seller')
        self.resize(540, 270)
        data = seller or {}
        layout = QVBoxLayout(self)
        form = QFormLayout(); layout.addLayout(form)
        self.name = QLineEdit(data.get('seller', '')); form.addRow('Nombre del seller', self.name)
        self.client = QLineEdit(data.get('client', '')); form.addRow('Cliente exacto en Precis', self.client)
        self.group = QLineEdit(data.get('group', '')); form.addRow('Grupo exacto de WhatsApp', self.group)
        row = QWidget(); days = QHBoxLayout(row); days.setContentsMargins(0, 0, 0, 0)
        self.days = []
        for i, day in enumerate(DAYS):
            box = QCheckBox(day); box.setChecked(i in data.get('days', range(5))); days.addWidget(box); self.days.append(box)
        form.addRow('Días de reporte', row)
        self.enabled = QCheckBox('Seller habilitado'); self.enabled.setChecked(data.get('enabled', True)); layout.addWidget(self.enabled)
        note = QLabel('El grupo de WhatsApp es necesario para el flujo actual de Reportes. Los días se aplican a la fecha seleccionada.'); note.setWordWrap(True); layout.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText('Guardar'); buttons.button(QDialogButtonBox.Cancel).setText('Cancelar')
        buttons.accepted.connect(self._save); buttons.rejected.connect(self.reject); layout.addWidget(buttons)

    def _save(self):
        try:
            desktop_sellers.update_seller(self.original, self.name.text(), self.client.text(),
                [i for i, box in enumerate(self.days) if box.isChecked()], self.group.text(), self.enabled.isChecked())
        except Exception as exc:
            QMessageBox.warning(self, 'No se pudo guardar', str(exc)); return
        self.accept()


class ReportSellersDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Administrar sellers — Reportes'); self.resize(840, 460)
        layout = QVBoxLayout(self)
        note = QLabel('Configuración local de Desktop. No modifica los sellers de otros módulos ni la configuración de Web.'); note.setWordWrap(True); layout.addWidget(note)
        options = desktop_options(load_config())
        self.visits_enabled = QCheckBox('Generar VISITAS'); self.visits_enabled.setChecked(options['visitas'])
        self.sameday_enabled = QCheckBox('Habilitar botón SAMEDAY EN RUTA'); self.sameday_enabled.setChecked(options['sameday'])
        switches = QHBoxLayout(); switches.addWidget(self.visits_enabled); switches.addWidget(self.sameday_enabled); switches.addStretch(); layout.addLayout(switches)
        self.custom = options.get('custom', [])
        self.filter_list = CopyableListWidget(); self.filter_list.setMaximumHeight(105); layout.addWidget(QLabel('Reportes por filtro')); layout.addWidget(self.filter_list)
        filter_actions = QHBoxLayout(); layout.addLayout(filter_actions)
        for text, slot in [('+ Agregar filtro', self._add_filter), ('Editar filtro', self._edit_filter), ('Eliminar filtro', self._delete_filter)]:
            button = QPushButton(text); button.clicked.connect(slot); filter_actions.addWidget(button)
        save_options = QPushButton('Guardar opciones de reportes'); save_options.clicked.connect(self._save_filters); filter_actions.addWidget(save_options)
        self.table = CopyableTableWidget(0, 5); self.table.setHorizontalHeaderLabels(['Seller', 'Cliente en Precis', 'Días', 'Grupo WhatsApp', 'Estado'])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch); layout.addWidget(self.table)
        actions = QHBoxLayout(); layout.addLayout(actions)
        for text, slot in [('+ Agregar seller', self._add), ('Editar', self._edit), ('Eliminar', self._delete)]:
            button = QPushButton(text); button.clicked.connect(slot); actions.addWidget(button)
        actions.addStretch(); close = QPushButton('Cerrar'); close.clicked.connect(self.accept); actions.addWidget(close)
        self.table.cellDoubleClicked.connect(lambda *_: self._edit())
        self._reload()
        self._reload_filters()
        self.visits_enabled.toggled.connect(lambda _checked: self._save_filters())
        self.sameday_enabled.toggled.connect(lambda _checked: self._save_filters())

    def _reload_filters(self):
        self.filter_list.clear()
        for report in self.custom:
            self.filter_list.addItem(report['name'] + (' · activo' if report.get('enabled', True) else ' · inactivo'))

    def _save_filters(self):
        try:
            save_desktop({'visitas': self.visits_enabled.isChecked(), 'sameday': self.sameday_enabled.isChecked(), 'custom': self.custom})
        except Exception as exc:
            QMessageBox.warning(self, 'No se pudo guardar', str(exc)); return False
        self.custom = desktop_options(load_config())['custom']; self._reload_filters(); return True

    def _add_filter(self):
        editor = FilterEditor(parent=self)
        if editor.exec():
            self.custom.append(editor.value())
            if not self._save_filters(): self.custom.pop()

    def _edit_filter(self):
        index = self.filter_list.currentRow()
        if index < 0: return
        editor = FilterEditor(self.custom[index], self)
        if editor.exec():
            previous = self.custom[index]; self.custom[index] = editor.value()
            if not self._save_filters(): self.custom[index] = previous

    def _delete_filter(self):
        index = self.filter_list.currentRow()
        if index < 0: return
        if QMessageBox.question(self, 'Eliminar filtro', f"¿Eliminar {self.custom[index]['name']}?") != QMessageBox.Yes: return
        previous = self.custom.pop(index)
        if not self._save_filters(): self.custom.insert(index, previous)

    def _reload(self):
        self.rows = desktop_sellers.list_sellers(); self.table.setRowCount(len(self.rows))
        for r, seller in enumerate(self.rows):
            values = (seller['seller'], seller['client'], ', '.join(DAYS[i] for i in sorted(seller['days'])), seller['group'], 'Activo' if seller['enabled'] else 'Inactivo')
            for c, value in enumerate(values):
                self.table.setItem(r, c, QTableWidgetItem(str(value)))

    def _selected(self):
        row = self.table.currentRow()
        if row < 0:
            QMessageBox.information(self, 'Seller', 'Seleccioná un seller de la tabla.'); return None
        return self.rows[row]

    def _add(self):
        if SellerEditor(parent=self).exec(): self._reload()

    def _edit(self):
        seller = self._selected()
        if seller and SellerEditor(seller, self).exec(): self._reload()

    def _delete(self):
        seller = self._selected()
        if not seller: return
        if QMessageBox.question(self, 'Eliminar seller', f"¿Eliminar {seller['seller']} de Reportes Desktop?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes: return
        try:
            desktop_sellers.delete_seller(seller['seller']); self._reload()
        except Exception as exc:
            QMessageBox.warning(self, 'No se pudo eliminar', str(exc))

"""Editor local de plantillas para mensajes a choferes."""
from __future__ import annotations

import uuid
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
    QLineEdit, QTextEdit, QPushButton, QMessageBox)
from app.gui.copyable import CopyableListWidget
from app.mensajes_choferes.service import VARIABLES, initial_templates, save_templates, validate_template, render


class MessageTemplatesDialog(QDialog):
    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Administrar plantillas')
        self.resize(800, 650)
        self.templates = initial_templates(cfg)
        self.index = -1
        layout = QVBoxLayout(self)
        self.list = CopyableListWidget()
        self.list.currentRowChanged.connect(self.select)
        layout.addWidget(self.list)
        controls = QHBoxLayout()
        for label, action in [('Crear', self.create), ('Duplicar', self.duplicate), ('Borrar', self.delete)]:
            button = QPushButton(label); button.clicked.connect(action); controls.addWidget(button)
        layout.addLayout(controls)
        self.name = QLineEdit(); self.name.setPlaceholderText('Nombre de la plantilla')
        layout.addWidget(self.name)
        layout.addWidget(QLabel('Variables: ' + ', '.join('{' + x + '}' for x in VARIABLES) + ', {detalle}'))
        layout.addWidget(QLabel('Mensaje para un pedido'))
        self.individual = QTextEdit(); layout.addWidget(self.individual)
        layout.addWidget(QLabel('Mensaje para varios pedidos'))
        self.grouped = QTextEdit(); layout.addWidget(self.grouped)
        self.preview = QTextEdit(); self.preview.setReadOnly(True); self.preview.setMaximumHeight(120)
        layout.addWidget(QLabel('Vista previa con datos de ejemplo')); layout.addWidget(self.preview)
        for field in (self.name, self.individual, self.grouped):
            (field.textChanged).connect(self.update_preview)
        buttons = QHBoxLayout()
        save = QPushButton('Guardar cambios'); save.clicked.connect(self.save_current); buttons.addWidget(save)
        close = QPushButton('Cerrar'); close.clicked.connect(self.accept); buttons.addWidget(close)
        layout.addLayout(buttons)
        self.reload()

    def reload(self, select=0):
        self.list.blockSignals(True); self.list.clear()
        self.list.addItems([x['nombre'] for x in self.templates]); self.list.blockSignals(False)
        self.index = -1
        if self.templates:
            self.list.setCurrentRow(min(select, len(self.templates)-1))
            self.select(self.list.currentRow())
        else:
            self.name.clear(); self.individual.clear(); self.grouped.clear()

    def select(self, row):
        self.index = row
        if 0 <= row < len(self.templates):
            item = self.templates[row]
            self.name.setText(item['nombre']); self.individual.setPlainText(item['individual']); self.grouped.setPlainText(item['agrupado'])
            self.update_preview()

    def candidate(self):
        item = dict(self.templates[self.index])
        item.update(nombre=self.name.text().strip(), individual=self.individual.toPlainText(), agrupado=self.grouped.toPlainText())
        return item

    def update_preview(self):
        if self.index < 0: return
        example = {'entrada':'12345', 'guia':'12345', 'cliente':'Cliente de ejemplo', 'servicio':'SAMEDAY',
                   'destinatario':'Destinatario de ejemplo', 'domicilio':'Calle 123', 'localidad':'Localidad',
                   'provincia':'Buenos Aires', 'codigo_postal':'1000', 'estado':'En ruta', 'distribuidor_nombre':'Chofer de ejemplo', 'distribuidor_dni':'30123456'}
        try: self.preview.setPlainText(render(self.candidate(), [example]))
        except ValueError as exc: self.preview.setPlainText(str(exc))

    def save_current(self):
        if self.index < 0: return
        item = self.candidate()
        try:
            if not item['nombre']: raise ValueError('Ingresá un nombre.')
            validate_template(item)
            self.templates[self.index] = item; save_templates(self.templates)
            self.reload(self.index)
        except Exception as exc: QMessageBox.warning(self, 'No se pudo guardar', str(exc))

    def create(self):
        self.templates.append({'id': uuid.uuid4().hex, 'nombre':'Nueva plantilla',
                               'individual':'Buenas, por el pedido {pedido}\n{detalle}',
                               'agrupado':'Buenas, por los pedidos:\n{pedidos}', 'required':['pedido']})
        save_templates(self.templates); self.reload(len(self.templates)-1)

    def duplicate(self):
        if self.index < 0: return
        item = self.candidate(); item['id'] = uuid.uuid4().hex; item['nombre'] += ' (copia)'
        try:
            validate_template(item); self.templates.append(item); save_templates(self.templates); self.reload(len(self.templates)-1)
        except Exception as exc: QMessageBox.warning(self, 'No se pudo duplicar', str(exc))

    def delete(self):
        if self.index < 0: return
        if QMessageBox.question(self, 'Borrar plantilla', '¿Querés borrar esta plantilla?') != QMessageBox.StandardButton.Yes: return
        del self.templates[self.index]; save_templates(self.templates); self.reload()

"""Asistente de escritorio. Las acciones requieren una vista previa vigente."""
import asyncio
from pathlib import Path
import tempfile

from PySide6.QtCore import Qt, QThread, QTimer, Signal, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog,
    QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QScrollArea, QTabBar, QVBoxLayout, QWidget)

from app.ia import actions, assistant, cloud, conversation, zones, planner
from app.core.config import save_config
from PySide6.QtWidgets import QDialog, QDialogButtonBox
from app.ia.local import Recorder
from app.gui.ia_transcript import Transcript


class Job(QThread):
    def __init__(self, parent, fn):
        super().__init__(parent)
        self.fn, self.error, self.value = fn, "", None

    def run(self):
        try:
            self.value = self.fn()
        except Exception as exc:
            self.error = (str(exc)[:680] if isinstance(exc,ValueError) and str(exc)
                          else "No pude completar la operación. Revisá la conexión y las sesiones de SmartPost.")


class Prompt(QPlainTextEdit):
    submitted = Signal()
    pasted = Signal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return,Qt.Key_Enter) and not (event.modifiers() & Qt.ShiftModifier):
            if not event.isAutoRepeat():
                self.submitted.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def insertFromMimeData(self, source):
        if source.hasImage():
            self.pasted.emit()
        else:
            super().insertFromMimeData(source)


class Confirmation(QDialog):
    def __init__(self,parent,description):
        super().__init__(parent)
        self.setWindowTitle("Confirmar tarea")
        self.resize(640,420)
        layout=QVBoxLayout(self)
        title=QLabel("¿Querés que lo haga?")
        title.setStyleSheet("font-size:21px;font-weight:700")
        layout.addWidget(title)
        info=QPlainTextEdit()
        info.setReadOnly(True)
        info.setPlainText(description)
        layout.addWidget(info)
        no=button("No",self.reject)
        yes=button("Sí",self.accept,True)
        for btn in (no,yes):
            btn.setAutoDefault(False)
            btn.setDefault(False)
        layout.addLayout(line(no,yes))
        no.setFocus()

    def keyPressEvent(self,event):
        if event.key() in (Qt.Key_Return,Qt.Key_Enter):
            event.accept()
            return
        super().keyPressEvent(event)


def button(text, fn, main=False):
    b = QPushButton(text)
    b.setProperty("primary",main)
    b.clicked.connect(fn)
    return b


def line(*widgets):
    layout = QHBoxLayout()
    for w in widgets:
        layout.addWidget(w)
    return layout


class IAPage(QScrollArea):
    back_requested = Signal()

    def __init__(self, native=None):
        super().__init__()
        self.native=native
        self.setWidgetResizable(True)
        self.panel = QWidget()
        self.setWidget(self.panel)
        self.job = self.folder = self.photo = self.photo_tmp = None
        self.confirming=False
        self.turns=[]
        self.last_numbers=()
        self.snapshot=None
        self.rec = Recorder()
        QApplication.instance().aboutToQuit.connect(self.rec.cancel)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.mic)
        layout = QVBoxLayout(self.panel)
        layout.setContentsMargins(24,22,24,24)
        layout.setSpacing(14)
        top=QHBoxLayout()
        top.addWidget(button("← Inicio",self.back_requested.emit))
        top.addStretch()
        toggle=button("Ajustes",self.toggle_settings)
        top.addWidget(toggle)
        layout.addLayout(top)
        self.settings=QWidget()
        settings=QVBoxLayout(self.settings)
        self.online=QCheckBox("Groq · texto y voz")
        self.online.setChecked(cloud.configured())
        self.extra=QCheckBox("Gemini de respaldo · texto")
        self.extra.setChecked(cloud.configured("gemini"))
        self.share=QCheckBox("Transcribir también con Groq al adjuntar una foto")
        self.learn=QCheckBox("Recordar los filtros que confirmo en esta PC")
        settings.addLayout(line(self.online,self.extra))
        settings.addWidget(self.share)
        settings.addWidget(self.learn)
        settings.addLayout(line(button("Clave Groq",lambda:self.configure("groq")),
                                button("Clave Gemini",lambda:self.configure("gemini")),
                                button("Grupos por zona",self.bind_zones)))
        hint=QLabel("La nube recibe tu consulta y hasta cinco intercambios recientes del chat o el dictado. Para analizar pedidos también recibe conteos por categoría sin nombres. Las fotos se leen en esta PC salvo que actives Groq para fotos. Evitá datos sensibles.")
        hint.setWordWrap(True)
        settings.addWidget(hint)
        layout.addWidget(self.settings)
        self.settings.hide()
        eyebrow=QLabel("SMARTPOST   /   ASISTENTE IA")
        eyebrow.setStyleSheet("color:#b7a4ff;font-size:12px;font-weight:700;")
        layout.addWidget(eyebrow)
        title=QLabel("¿Qué necesitás hacer?")
        title.setStyleSheet("font-size:26px;font-weight:700;")
        layout.addWidget(title)
        self.headings=(eyebrow,title)
        self.tabs=QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.addTab("Consulta")
        self.tabs.addTab("Respuesta")
        layout.addWidget(self.tabs)
        self.response_panel=QWidget()
        replies=QVBoxLayout(self.response_panel)
        replies.setContentsMargins(0,0,0,0)
        self.transcript=Transcript()
        self.transcript.setPlaceholderText("Las respuestas y transcripciones van a aparecer acá. Podés preguntar sobre los resultados anteriores.")
        self.transcript.setMinimumHeight(245)
        replies.addWidget(self.transcript)
        tools=QHBoxLayout()
        self.copy_reply=button("Copiar respuesta",self.copy_answer)
        self.copy_reply.setEnabled(False)
        tools.addWidget(self.copy_reply)
        tools.addStretch()
        tools.addWidget(button("Nueva conversación",self.reset_chat))
        replies.addLayout(tools)
        layout.addWidget(self.response_panel,1)
        self.response_panel.hide()
        self.prompt=Prompt()
        self.prompt.setMinimumHeight(116)
        self.prompt.setMaximumHeight(175)
        self.prompt.setStyleSheet("QPlainTextEdit {font-size:16px;padding:12px;border-radius:12px;border:1px solid #57516e;background:#1d1f2c} QPlainTextEdit:focus {border-color:#9981f5}")
        self.prompt.setPlaceholderText("Preguntame algo, pedime una tarea o pegá una foto para transcribirla.")
        self.prompt.submitted.connect(self.interpret)
        self.prompt.pasted.connect(lambda:self.picture(True))
        self.prompt.textChanged.connect(self.invalidate)
        layout.addWidget(self.prompt)
        self.attachment=button("",self.clear_photo)
        self.attachment.hide()
        layout.addWidget(self.attachment)
        self.record=button("Micrófono",self.mic)
        controls=QHBoxLayout()
        controls.addWidget(self.record)
        controls.addWidget(button("Adjuntar foto",lambda:self.picture(False)))
        controls.addStretch()
        controls.addWidget(button("Continuar  ↵",self.interpret,True))
        layout.addLayout(controls)
        hint=QLabel("Enter para continuar   ·   Mayús + Enter para otra línea   ·   Ctrl + V para pegar una foto")
        hint.setStyleSheet("color:#aaaac1;font-size:12px")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.status=QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.setStyleSheet("color:#c4b5fd")
        layout.addWidget(self.status)
        self.output=QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setMinimumHeight(210)
        self.output.hide()
        layout.addWidget(self.output,1)
        self.open=button("Abrir carpeta",lambda:QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder))))
        self.open.hide()
        layout.addWidget(self.open)
        self.spacer=QWidget()
        layout.addWidget(self.spacer,1)
        self.tabs.currentChanged.connect(self.switch_tab)
        self.online.toggled.connect(self.cancel_recording)

    def switch_tab(self,index):
        for heading in self.headings:
            heading.setVisible(index==0)
        self.response_panel.setVisible(index==1)
        self.spacer.setVisible(index==0)
        self.prompt.setMinimumHeight(72 if index else 116)
        self.prompt.setMaximumHeight(94 if index else 175)
        self.prompt.setFocus()
        self.status.clear()

    def reset_chat(self):
        self.turns.clear()
        self.last_numbers=()
        self.snapshot=None
        self.transcript.clear()
        self.copy_reply.setEnabled(False)
        self.status.clear()
        self.prompt.setFocus()

    def copy_answer(self):
        if self.turns:
            QApplication.clipboard().setText(self.turns[-1][1].text)
            self.status.setText("Respuesta copiada.")

    def show_answer(self,question,answer):
        if answer.selection is not None:
            self.snapshot=answer.selection
        self.turns.append((question,answer))
        self.turns=self.turns[-20:]
        self.last_numbers=answer.numbers
        self.tabs.setCurrentIndex(1)
        self.transcript.show_turns(self.turns)
        self.copy_reply.setEnabled(True)
        self.prompt.clear()
        self.clear_photo()
        self.status.setText(answer.notice)
        self.prompt.setFocus()

    def toggle_settings(self):
        self.settings.setVisible(self.settings.isHidden())

    def showEvent(self,event):
        super().showEvent(event)
        if not self.job:
            self.prompt.setFocus()

    def bind_zones(self):
        if self.rec.temp or self.job:
            return
        from app.gui.whatsapp_tools import execute, _groups
        self.invalidate()
        snapshot = execute(self,lambda worker:_groups(actions.load_config(),worker))
        if not snapshot:
            return
        account,groups = snapshot
        if not account or not groups:
            self.status.setText("No encontré grupos. Vinculá WhatsApp con Baileys y volvé a intentar.")
            return
        cfg = actions.load_config()
        dialog = QDialog(self)
        dialog.setWindowTitle("Grupos por zona · WhatsApp")
        dialog.setMinimumWidth(460)
        form = QFormLayout(dialog)
        form.addRow(QLabel("Elegí el grupo de cada zona. Se guarda para esta cuenta."))
        boxes = {}
        initial = {}
        for zone in zones.AREAS:
            box = QComboBox()
            box.addItem("Sin vincular",None)
            saved = zones.binding(cfg,zone)
            for group in sorted(groups,key=lambda x:x.titulo.casefold()):
                box.addItem(f"{group.titulo} · …{group.id_opaco.split('@')[0][-8:]}",group.id_opaco)
                if saved.get("jid")==group.id_opaco and saved.get("cuenta")==account and saved.get("titulo")==group.titulo:
                    box.setCurrentIndex(box.count()-1)
            if saved and box.currentIndex()==0:
                box.setItemText(0,"Sin vincular · revisá la cuenta o el grupo")
            form.addRow(zone,box)
            boxes[zone]=box
            initial[zone]=box.currentData()
        buttons = QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("Guardar")
        buttons.button(QDialogButtonBox.Cancel).setText("Cancelar")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if not dialog.exec():
            return
        current = actions.load_config()
        bindings = current["whatsapp"].setdefault("baileys_groups",{})
        for zone,box in boxes.items():
            role = "ia:zona:"+zone
            jid = box.currentData()
            if jid == initial[zone]:
                continue
            if jid:
                group = next(g for g in groups if g.id_opaco==jid)
                bindings[role] = {"jid":jid,"titulo":group.titulo,"cuenta":account}
            else:
                bindings.pop(role,None)
        try:
            save_config(current)
            self.status.setText("Grupos por zona guardados. Revisá el destino en cada vista previa.")
        except Exception:
            self.status.setText("No pude guardar los grupos. Revisá la configuración.")

    def configure(self, provider):
        key, ok = QInputDialog.getText(self, "Clave de "+provider,
            "Usá una cuenta gratuita sin facturación. SmartPost no puede verificar tu plan.\n"
            "La clave se guarda en Windows. Al usar la nube se comparte tu consulta.\n"
            + ("console.groq.com/keys" if provider=="groq" else "aistudio.google.com/apikey · Google puede usar los datos para mejorar sus modelos."),
            QLineEdit.Password)
        if ok and key:
            try:
                cloud.save_key(key.strip(), provider)
                (self.online if provider=="groq" else self.extra).setChecked(True)
                self.status.setText("Clave guardada. Probá una instrucción sin datos personales.")
            except Exception:
                self.status.setText("No pude guardar la clave. Revisá el valor y las credenciales de Windows.")

    def invalidate(self):
        self.open.hide()
        self.output.hide()
        self.status.clear()

    def run(self, msg, fn, done):
        if self.job:
            return
        self.invalidate()
        self.panel.setEnabled(False)
        self.status.setText(msg)
        self.job = Job(self,fn)
        self.done = done
        self.job.finished.connect(self.complete)
        self.job.start()

    def complete(self):
        job, self.job = self.job,None
        self.panel.setEnabled(True)
        job.deleteLater()
        if job.error:
            self.status.setText(job.error)
        else:
            self.done(job.value)

    def cancel_recording(self):
        if self.rec.temp:
            self.timer.stop()
            self.rec.cancel()
            self.record.setText("Micrófono")
            self.prompt.setEnabled(True)
            self.status.setText("Dictado cancelado. Se descartó el audio.")

    def hideEvent(self,event):
        self.cancel_recording()
        super().hideEvent(event)

    def mic(self):
        try:
            if self.rec.temp:
                self.timer.stop()
                self.record.setText("Micrófono")
                self.prompt.setEnabled(True)
                tmp = self.rec.stop()
                self.run("Transcribiendo…",lambda:cloud.dictate(tmp),self.dictated)
            elif self.online.isChecked() and cloud.configured():
                self.invalidate()
                self.rec.start()
                self.timer.start(55000)
                self.record.setText("Terminar dictado")
                self.prompt.setEnabled(False)
                self.status.setText("Grabando hasta 55 segundos. Al terminar se envía el audio a Groq.")
            else:
                self.status.setText("Para dictar, configurá y activá Groq.")
        except ValueError as exc:
            self.status.setText(str(exc))

    def dictated(self,text):
        self.prompt.setPlainText(text)
        self.status.setText("Revisá el dictado y presioná Enter.")

    def clear_photo(self):
        if self.photo_tmp:
            self.photo_tmp.cleanup()
        self.photo_tmp=self.photo=None
        self.attachment.hide()
        self.invalidate()

    def picture(self,paste):
        if self.rec.temp or self.job:
            return
        tmp=tempfile.TemporaryDirectory()
        path=Path(tmp.name)/"foto.png"
        if paste:
            image=QApplication.clipboard().image()
            name="Foto pegada"
        else:
            source=QFileDialog.getOpenFileName(self,"Adjuntar foto","","Fotos (*.jpg *.jpeg *.png *.webp *.bmp)")[0]
            if not source:
                tmp.cleanup()
                return
            from PySide6.QtGui import QImageReader
            reader=QImageReader(source)
            reader.setAutoTransform(True)
            image=reader.read()
            name=Path(source).name
        if image.isNull() or not image.save(str(path)):
            tmp.cleanup()
            self.status.setText("No pude cargar la foto. Probá con un PNG o JPG.")
            return
        self.clear_photo()
        self.photo_tmp,self.photo=tmp,path
        self.attachment.setText(name+"   × Quitar")
        self.attachment.show()
        self.status.setText("Presioná Enter para transcribir. Si querés solo los números, escribí «Transcribime los números».")
        self.prompt.setFocus()

    def interpret(self):
        if self.rec.temp or self.job or self.confirming:
            return
        text=self.prompt.toPlainText().strip()
        if not text and not self.photo:
            self.status.setText("Escribí o dictá el pedido, o adjuntá una foto.")
            return
        history=tuple((q,a.text) for q,a in self.turns if a.conversational)
        selections=tuple(a.selection for _,a in self.turns if a.selection is not None)
        args=(text,self.online.isChecked(),self.extra.isChecked(),self.photo,
              self.share.isChecked(),history,self.last_numbers,self.snapshot,selections,tuple(self.turns))
        question=(text or "Transcribí la foto") + ("  ·  Foto" if self.photo else "")
        def received(value):
            if isinstance(value,conversation.Answer):
                self.show_answer(question,value)
            else:
                self.review(value)
        self.run("Leyendo la foto…" if self.photo else "Procesando tu consulta…",
                 lambda:asyncio.run(conversation.respond(*args)),received)

    def review(self,plan):
        if not self.isVisible():
            self.status.setText("La tarea no se ejecutó. Volvé a presionar Enter.")
            return
        self.confirming=True
        try:
            dialog=Confirmation(self,assistant.summary(plan))
            accepted=dialog.exec()==QDialog.Accepted
            dialog.deleteLater()
            if not accepted:
                self.status.setText("Cancelado. Podés corregir el pedido y volver a presionar Enter.")
                self.prompt.setFocus()
                return
            action=plan.options["action"]
            if self.learn.isChecked() and action in ("buscar","etiquetas","estado"):
                try:
                    planner.remember(self.prompt.toPlainText(),plan.options)
                except OSError:
                    pass
            if action in assistant.NATIVE:
                if not self.native:
                    raise ValueError("Abrí el asistente desde SmartPost Desktop.")
                self.native(plan)
                self.prompt.clear()
                self.status.setText("Tarea iniciada en SmartPost.")
            else:
                question=self.prompt.toPlainText()
                def completed(pair):
                    if action=="buscar":
                        self.snapshot=plan.snapshot
                        self.show_answer(question,conversation.Answer(pair[0],selection=plan.snapshot,notice="Podés pedirme otros datos de esta lista o cambiar el formato."))
                    elif action in {"conteo","fotos","distribuidor"}:
                        self.show_answer(question,conversation.Answer(pair[0]))
                    else:
                        self.result(pair)
                self.run("Ejecutando la tarea confirmada…",lambda:asyncio.run(assistant.execute(plan)),completed)
        except Exception as exc:
            self.status.setText(str(exc).splitlines()[0] if str(exc) else "No se pudo iniciar la tarea.")
        finally:
            self.confirming=False

    def result(self,pair):
        text,self.folder=pair
        self.prompt.clear()
        self.clear_photo()
        self.tabs.setCurrentIndex(0)
        self.status.setText("Resultado")
        self.output.setPlainText(text or "Sin resultados.")
        self.output.show()
        self.open.setVisible(bool(self.folder))
        self.prompt.setFocus()
        QTimer.singleShot(0,lambda:self.ensureWidgetVisible(self.output))

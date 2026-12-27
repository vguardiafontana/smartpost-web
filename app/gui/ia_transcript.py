"""Conversación de solo lectura. Únicamente la app genera el formato visual."""
from html import escape
import re

from PySide6.QtCore import QTimer
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QTextEdit

from app.ia.presentation import FIELDS

_LABELS=set(FIELDS.values())


def inline(text):
    text=escape(text,quote=True)
    text=re.sub(r"\*\*([^*]+)\*\*",r"<b>\1</b>",text)
    return re.sub(r"\x60([^\x60]+)\x60",r'<span style="color:#d4c7ff">\1</span>',text)


def table(lines):
    parts=['<table width="100%" border="0" cellspacing="1" cellpadding="7" bgcolor="#383b53">']
    for i,line in enumerate(lines):
        bg="#3a365c" if i==0 else ("#242637" if i%2 else "#292c40")
        parts.append("<tr>")
        for j,value in enumerate(line.split("\t")):
            color="#e0d8ff" if i==0 else ("#c5b7ff" if j==0 else "#edeef7")
            value=escape(value)
            if not i or not j:
                value="<b>"+value+"</b>"
            parts.append(f'<td bgcolor="{bg}" valign="middle"><span style="color:{color}">{value}</span></td>')
        parts.append("</tr>")
    return "".join(parts)+"</table>"


def formatted(text):
    lines=text.splitlines()
    blocks=[]
    index=0
    while index<len(lines):
        line=lines[index]
        index+=1
        if not line:
            continue
        if "\t" in line and set(line.split("\t"))<=_LABELS:
            start=index-1
            while index<len(lines) and lines[index].count("\t")==line.count("\t"):
                index+=1
            blocks.append(table(lines[start:index]))
            continue
        label,sep,value=line.partition("  ·  ")
        if sep and label in _LABELS:
            margin=12 if label=="Guía" else 2
            color="#cabdff" if label=="Guía" else "#acb1d0"
            blocks.append(f'<p style="margin:{margin}px 0 1px"><span style="color:{color}"><b>{label}</b></span> &nbsp; {escape(value)}</p>')
            continue
        if re.fullmatch(r"\d+",line):
            start=index-1
            while index<len(lines) and lines[index].isdigit():
                index+=1
            numbers="<br>".join(lines[start:index])
            blocks.append(f'<p style="color:#d7ceff;font-family:Consolas;font-size:16px">{numbers}</p>')
            continue
        if line.startswith(("- ","* ")):
            line="•  "+line[2:]
        value=inline(line)
        if line.startswith("Encontré ") or line.startswith("#"):
            value="<b>"+value.lstrip("# ")+"</b>"
        blocks.append(f'<p style="margin:5px 0">{value}</p>')
    return "".join(blocks)


def exchange(question,answer):
    return ('<table width="100%" cellspacing="0" cellpadding="10"><tr>'
            '<td bgcolor="#332e50"><span style="color:#c9baff;font-size:12px"><b>VOS</b></span><br>'
            +escape(question).replace("\n","<br>")+'</td></tr></table>'
            '<p style="margin:14px 0 6px;color:#b8a3ff;font-weight:700">SmartPost</p>'
            +formatted(answer.text)+'<p style="margin:4px 0">&nbsp;</p>')


class Transcript(QTextEdit):
    def __init__(self):
        super().__init__()
        self.setReadOnly(True)
        self._last_count=0
        self.setUndoRedoEnabled(False)
        self.setAcceptRichText(False)
        self.document().setDocumentMargin(12)
        self.setStyleSheet("QTextEdit {font-size:15px;color:#eef0fb;background:#1d1f2c;border:1px solid #484659;border-radius:10px}")

    def show_turns(self,turns):
        # Mostrar el comienzo de la respuesta nueva, incluso si la lista es larga.
        append=not self.document().isEmpty() and len(turns)==self._last_count+1
        if not append:
            self.clear()
        self._last_count=len(turns)
        cursor=self.textCursor()
        cursor.movePosition(QTextCursor.End)
        for question,answer in (turns[-1:] if append else turns):
            start=cursor.position()
            cursor.insertHtml(exchange(question,answer))
            cursor.movePosition(QTextCursor.End)
            cursor.insertBlock()
        cursor.setPosition(start)
        self.setTextCursor(cursor)
        QTimer.singleShot(0,self.scroll_to_answer)

    def scroll_to_answer(self):
        bar=self.verticalScrollBar()
        bar.setValue(bar.value()+self.cursorRect().top()-8)

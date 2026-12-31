from __future__ import annotations

from datetime import datetime
from pathlib import Path
import threading
import sys

from PySide6.QtCore import Qt, QDate, QThread, QTimer, QUrl, QSize, QObject, Signal
from PySide6.QtGui import QColor, QBrush, QDesktopServices, QIcon
from PySide6.QtWidgets import (
    QDialog, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QDateEdit,
    QPushButton, QTextEdit, QProgressBar, QGroupBox, QGridLayout,
    QTableWidgetItem, QHeaderView, QMessageBox, QStackedWidget,
    QFrame, QSizePolicy, QScrollArea, QApplication
)

from app.gui.copyable import CopyableTableWidget
from app.gui.date_defaults import follow_business_date
from app.gui.splitters import panel_splitter
from app.core.config import load_config, resolve_path, report_seller_configs
from app.reportes.desktop_sellers import apply_desktop_sellers
from app.gui.report_sellers_dialog import ReportSellersDialog
from app.core.runtime_paths import resource_path
from app.gui.error_dialog import ErrorDialog
from app.gui.settings_dialog import SettingsDialog
from app.gui.setup_wizard import InitialSetupWizard
from app.gui.workers import PipelineWorker, WhatsAppLoginWorker, WhatsAppArchiveToggleWorker
from app.gui.denuncias_page import DenunciasPage
from app.gui.cambio_estado_v2_page import CambioEstadoV2Page
from app.gui.cambio_estado_page import CambioEstadoPage
from app.gui.busqueda_guias_page import BusquedaGuiasPage
from app.gui.visitas_fotos_page import VisitasFotosPage
from app.gui.mensajes_choferes_page import DriverMessagesPage
from app.gui.distribuidor_page import DistribuidorPage
from app.gui.etiquetas_page import EtiquetasPage
from app.gui.nocturnos_page import NocturnosPage
from app.gui.incidencias_page import IncidenciasPage
from app.incidencias.model import ADDRESS, RETURNS


class UpdateSignals(QObject):
    finished = Signal(str, str)
    progress = Signal(int, str)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        from app.gui.theme import apply_theme
        apply_theme(QApplication.instance())
        self.setWindowTitle("SmartPost")
        # Arranque cómodo, pero la ventana queda completamente redimensionable.
        # El mínimo es deliberadamente bajo; las páginas extensas usan scroll.
        self.resize(1240, 820)
        self.setMinimumSize(720, 520)
        icon = resource_path("assets/smartpost.ico")
        if icon.exists():
            self.setWindowIcon(QIcon(str(icon)))
        self.thread = None
        self.worker = None
        self.chat_thread = None
        self.chat_worker = None
        self._pending_update = None
        self.restart_target = None
        self._update_dialog = None
        self._update_prompted = None
        self._update_running = False
        self._update_manual = False
        self._available_update = None
        self._update_signals = UpdateSignals(self)
        self._update_signals.finished.connect(self._update_finished)
        self._update_signals.progress.connect(self._update_progress)
        self._build_ui()
        QTimer.singleShot(100, self._first_run_if_needed)
        if '--self-test' not in sys.argv:
            QTimer.singleShot(10000, self._check_for_update)
            self._update_timer = QTimer(self)
            self._update_timer.timeout.connect(self._check_for_update)
            self._update_timer.start(4 * 60 * 60 * 1000)

    def _check_for_update(self, manual=False):
        from app.core.desktop_update import installed_version, check_update
        if self._update_dialog:
            if manual:
                self._update_dialog.show()
                self._update_dialog.raise_()
            return
        if self._update_running:
            if manual:
                self._update_manual = True
            return
        version = installed_version()
        if not version:
            if manual:
                QMessageBox.information(self, 'Actualizaciones', 'La búsqueda de actualizaciones está disponible en la versión instalada de SmartPost.')
            return
        self._update_running = True
        self._update_manual = manual
        if manual:
            self.statusBar().showMessage('Buscando actualizaciones…')
        signals = self._update_signals

        def check():
            try:
                import json
                release = check_update(version)
                signals.finished.emit('available' if release else 'current', json.dumps(release) if release else '')
            except Exception:
                signals.finished.emit('error', '')

        threading.Thread(target=check, daemon=True, name='smartpost-update').start()

    def _update_finished(self, status, path):
        manual = self._update_manual
        self._update_running = False
        self._update_manual = False
        if status == 'available':
            import json
            self._available_update = json.loads(path)
            if not manual and self._update_prompted == self._available_update['version']:
                return
            self._update_prompted = self._available_update['version']
            self.statusBar().showMessage('Hay una actualización disponible.')
            prompt = QMessageBox(self)
            prompt.setWindowTitle('Actualización disponible')
            prompt.setText(f"SmartPost {self._available_update['version']} está disponible. "
                           "¿Querés descargarla e instalarla mientras seguís trabajando?")
            download = prompt.addButton('Descargar e instalar', QMessageBox.ButtonRole.AcceptRole)
            prompt.addButton('Más tarde', QMessageBox.ButtonRole.RejectRole)
            prompt.exec()
            if prompt.clickedButton() == download:
                self._download_update()
        elif status == 'ready':
            self._pending_update = Path(path)
            version = self._available_update['version']
            self._update_progress(100, f'Versión {version} instalada')
            self.update_btn.setText('Reiniciar SmartPost')
            self._restart_btn.show()
            self._later_btn.setText('Más tarde')
            self._update_dialog.show()
            self._update_dialog.raise_()
        elif manual and status == 'current':
            self.statusBar().showMessage('SmartPost está actualizado.')
            QMessageBox.information(self, 'Actualizaciones', 'Ya tenés la última versión de SmartPost.')
        elif manual:
            if self._update_dialog:
                self._update_dialog.close()
                self._update_dialog.deleteLater()
                self._update_dialog = None
            self.update_btn.setText('Buscar actualizaciones')
            self.statusBar().showMessage('No se pudo completar la actualización.')
            QMessageBox.warning(self, 'Actualizaciones', path or 'No pude buscar actualizaciones. Revisá tu conexión y volvé a intentar.')

    def _update_progress(self, percent, stage):
        self._update_bar.setValue(percent)
        self._update_label.setText(stage)
        self.statusBar().showMessage(f'{stage} · {percent} %')
        self.update_btn.setText(f'Actualizando · {percent} %')

    def _restart_now(self):
        if not self._pending_update or self._update_running:
            return
        self.restart_target = self._pending_update
        if not self.close():
            self.restart_target = None

    def _download_update(self):
        from app.core.desktop_update import install_update, installed_version
        if self._update_running or not self._available_update:
            return
        self._update_running = True
        self._update_manual = True
        dialog = self._update_dialog = QDialog(self)
        dialog.setWindowTitle('Actualizar SmartPost')
        dialog.setMinimumWidth(395)
        layout = QVBoxLayout(dialog)
        self._update_label = QLabel()
        layout.addWidget(self._update_label)
        self._update_bar = QProgressBar()
        self._update_bar.setRange(0, 100)
        layout.addWidget(self._update_bar)
        actions = QHBoxLayout()
        self._later_btn = QPushButton('Seguir trabajando')
        self._later_btn.clicked.connect(dialog.hide)
        actions.addWidget(self._later_btn)
        self._restart_btn = QPushButton('Reiniciar ahora')
        self._restart_btn.setProperty('primary', True)
        self._restart_btn.clicked.connect(self._restart_now)
        self._restart_btn.hide()
        actions.addWidget(self._restart_btn)
        layout.addLayout(actions)
        self._update_progress(0, 'Descargando')
        dialog.show()
        signals = self._update_signals
        release = self._available_update
        version = installed_version()

        def download():
            try:
                exe = install_update(version, release, signals.progress.emit)
            except ValueError as exc:
                signals.finished.emit('error', str(exc))
            except Exception:
                signals.finished.emit('error', 'No pude instalar la actualización. Revisá la conexión y el espacio disponible. Tu versión actual sigue funcionando.')
            else:
                signals.finished.emit('ready', str(exe))
        threading.Thread(target=download, daemon=True, name='smartpost-download').start()

    def _build_ui(self):
        central = QWidget(); self.setCentralWidget(central)
        outer = QHBoxLayout(central); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
        rail = QFrame(); rail.setObjectName("rail"); rail.setFixedWidth(58)
        rail_layout = QVBoxLayout(rail); rail_layout.setContentsMargins(6, 18, 6, 16)
        monogram = QLabel("S"); monogram.setAlignment(Qt.AlignCenter)
        monogram.setStyleSheet("font-size:26px;font-weight:800;color:white;")
        rail_layout.addWidget(monogram); rail_layout.addSpacing(26)
        home = QPushButton(); home.setIcon(QIcon(str(resource_path('assets/icons/home.svg')))); home.setIconSize(QSize(22, 22)); home.setObjectName("railButton"); home.setToolTip("Inicio"); home.setAccessibleName("Inicio")
        home.clicked.connect(lambda: self.stack.setCurrentWidget(self.home_page)); rail_layout.addWidget(home)
        rail_layout.addStretch()
        settings = QPushButton(); settings.setIcon(QIcon(str(resource_path('assets/icons/settings.svg')))); settings.setIconSize(QSize(22, 22)); settings.setObjectName("railButton"); settings.setToolTip("Configuración"); settings.setAccessibleName("Configuración")
        settings.clicked.connect(self._settings); rail_layout.addWidget(settings)
        outer.addWidget(rail)
        sidebar = QFrame(); sidebar.setObjectName("sidebar"); sidebar.setFixedWidth(190)
        side = QVBoxLayout(sidebar); side.setContentsMargins(16, 24, 16, 18); side.setSpacing(5)
        brand = QLabel("SmartPost"); brand.setObjectName("sidebarBrand"); side.addWidget(brand)
        label = QLabel("TU ESPACIO DE TRABAJO"); label.setObjectName("eyebrow"); side.addWidget(label)
        side.addSpacing(12)
        sidebar.setStyleSheet("QPushButton#navButton {padding: 7px 12px;}")
        nav_scroll = QScrollArea()
        nav_scroll.setWidgetResizable(True)
        nav_scroll.setFrameShape(QFrame.NoFrame)
        nav_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        nav_scroll.setStyleSheet("QScrollArea, QWidget#navList { background:transparent; } QScrollBar:vertical {width:6px;}")
        nav_list = QWidget()
        nav_list.setObjectName("navList")
        nav_layout = QVBoxLayout(nav_list)
        nav_layout.setContentsMargins(0, 0, 0, 0)
        nav_layout.setSpacing(4)
        nav_scroll.setWidget(nav_list)
        side.addWidget(nav_scroll, 1)
        self.nav_buttons = {}
        for key, text in (("home_page", "Inicio"), ("cambio_estado_v2_page", "Cambio de estado v2"),
                          ("cambio_estado_page", "Cambio de estado v1"), ("reports_page", "Reportes y Visitas"),
                          ("denuncias_page", "Denuncias"), ("busqueda_guias_page", "Búsqueda de guías"),
                          ("visitas_fotos_page", "Visitas sin foto"), ("mensajes_choferes_page", "Mensajes a choferes"),
                          ("distribuidor_page", "Distribuidor"), ("etiquetas_page", "Creación de etiquetas"),
                          ("nocturnos_page", "Reportes nocturnos"), ("ia_page", "Asistente IA"),
                          ("domicilio_page", "Domicilio incorrecto"), ("devoluciones_page", "Devoluciones")):
            button = QPushButton(text); button.setObjectName("navButton"); button.setCheckable(True)
            button.clicked.connect(lambda checked=False, key=key: self._navigate(key))
            self.nav_buttons[key] = button; nav_layout.addWidget(button)
        nav_layout.addStretch()
        from app.core.desktop_update import installed_version
        version = installed_version()
        foot = QLabel(f"SMARTPOST DESKTOP\nVersión {version}" if version else "SMARTPOST DESKTOP\nVersión de desarrollo")
        foot.setStyleSheet("color:#a5a7ba;font-size:11px;"); foot.setWordWrap(True)
        side.addWidget(foot)
        self.update_btn = QPushButton('Buscar actualizaciones')
        self.update_btn.setStyleSheet('QPushButton { padding: 10px 4px; font-size: 11px; }')
        self.update_btn.clicked.connect(lambda: self._check_for_update(manual=True))
        side.addWidget(self.update_btn); outer.addWidget(sidebar)
        workspace = QWidget(); workspace.setObjectName("workspace")
        root = QVBoxLayout(workspace); root.setContentsMargins(24, 20, 24, 16); root.setSpacing(20)
        outer.addWidget(workspace, 1)
        header = QHBoxLayout()
        caption = QLabel("OPERACIONES / SMARTPOST"); caption.setObjectName("eyebrow"); header.addWidget(caption)
        header.addStretch(1)
        self.settings_btn = QPushButton("Configuración"); self.settings_btn.clicked.connect(self._settings)
        self.login_btn = QPushButton("Vincular WhatsApp"); self.login_btn.clicked.connect(self._login_whatsapp)
        header.addWidget(self.login_btn); header.addWidget(self.settings_btn); root.addLayout(header)

        self.stack = QStackedWidget(); root.addWidget(self.stack, 1)
        self.home_page = self._build_home_page(); self.stack.addWidget(self.home_page)
        self.reports_page = self._build_reports_page(); self.stack.addWidget(self.reports_page)
        self.cambio_estado_v2_page = CambioEstadoV2Page()
        self.cambio_estado_v2_page.back_requested.connect(lambda: self.stack.setCurrentWidget(self.home_page))
        self.stack.addWidget(self.cambio_estado_v2_page)
        self.cambio_estado_page = CambioEstadoPage()
        self.cambio_estado_page.back_requested.connect(lambda: self.stack.setCurrentWidget(self.home_page))
        self.stack.addWidget(self.cambio_estado_page)
        self.denuncias_page = DenunciasPage(); self.denuncias_page.back_requested.connect(lambda: self.stack.setCurrentWidget(self.home_page))
        self.stack.addWidget(self.denuncias_page)
        self.busqueda_guias_page = BusquedaGuiasPage(); self.busqueda_guias_page.back_requested.connect(lambda: self.stack.setCurrentWidget(self.home_page))
        self.stack.addWidget(self.busqueda_guias_page)
        self.visitas_fotos_page = VisitasFotosPage()
        self.visitas_fotos_page.back_requested.connect(lambda: self.stack.setCurrentWidget(self.home_page))
        self.stack.addWidget(self.visitas_fotos_page)
        self.mensajes_choferes_page = DriverMessagesPage()
        self.mensajes_choferes_page.back_requested.connect(lambda: self.stack.setCurrentWidget(self.home_page))
        self.stack.addWidget(self.mensajes_choferes_page)
        self.distribuidor_page = DistribuidorPage()
        self.distribuidor_page.back_requested.connect(lambda: self.stack.setCurrentWidget(self.home_page))
        self.stack.addWidget(self.distribuidor_page)
        self.etiquetas_page = EtiquetasPage()
        self.etiquetas_page.back_requested.connect(lambda: self.stack.setCurrentWidget(self.home_page))
        self.stack.addWidget(self.etiquetas_page)
        self.nocturnos_page = NocturnosPage()
        self.nocturnos_page.back_requested.connect(lambda: self.stack.setCurrentWidget(self.home_page))
        self.stack.addWidget(self.nocturnos_page)
        from app.gui.ia_page import IAPage
        self.ia_page = IAPage(self._assistant_action)
        self.ia_page.back_requested.connect(lambda: self.stack.setCurrentWidget(self.home_page))
        self.stack.addWidget(self.ia_page)
        self.domicilio_page = IncidenciasPage(ADDRESS)
        self.devoluciones_page = IncidenciasPage(RETURNS)
        for page in (self.domicilio_page, self.devoluciones_page):
            page.back_requested.connect(lambda: self.stack.setCurrentWidget(self.home_page))
            self.stack.addWidget(page)
        self.stack.currentChanged.connect(self._sync_navigation)
        self._sync_navigation()
        self.statusBar().showMessage("Listo")
        self._load_sellers_table()

    def _assistant_action(self, plan):
        from app.ia.assistant import claim, report_summary
        o = plan.options
        action = o["action"]
        claim(plan)
        if action == "sitio":
            self.denuncias_page._open_denuncias_site()
        elif action == "descargas":
            self.denuncias_page._open_downloads()
        elif action == "denuncia":
            self.denuncias_page.prepare_from_assistant(o)
            self._navigate("denuncias_page")
        elif action in ("ruta_sd", "reportes"):
            if not self.run_btn.isEnabled():
                raise ValueError("Ya hay un proceso en curso. Esperá a que termine.")
            if report_summary(load_config(),o) != plan.items[0][0]:
                raise ValueError("Cambió la configuración de los reportes. Volvé a presionar Enter.")
            self._navigate("reports_page")
            self.date.setDate(o["day"])
            self._start_pipeline(not o["send"],sameday_only=action=="ruta_sd")

    def _navigate(self, name):
        self.stack.setCurrentWidget(getattr(self, name))
        self._sync_navigation()

    def _sync_navigation(self, *_):
        for name, button in self.nav_buttons.items():
            button.setChecked(self.stack.currentWidget() is getattr(self, name, None))

    def _build_home_page(self):
        scroll = QScrollArea(); scroll.setWidgetResizable(True)
        page = QWidget(); scroll.setWidget(page)
        layout = QVBoxLayout(page); layout.setContentsMargins(0, 8, 0, 8); layout.setSpacing(22)
        label = QLabel("PANEL GENERAL"); label.setObjectName("eyebrow"); layout.addWidget(label)
        title = QLabel("Tu operación, más simple."); title.setStyleSheet("font-size:28px;font-weight:800;")
        title.setWordWrap(True); layout.addWidget(title)
        sub = QLabel("Consultá envíos, prepará reportes y gestioná tus chats desde un mismo espacio.")
        sub.setStyleSheet("color:#a5a7ba;font-size:14px;"); sub.setWordWrap(True); layout.addWidget(sub)
        tools = QHBoxLayout()
        self.archive_toggle_btn = QPushButton("Archivar / desarchivar")
        self.archive_toggle_btn.setProperty("primary", True)
        self.archive_toggle_btn.setToolTip("Si hay chats en Archivados, desarchiva todos. Si está vacío, archiva la lista Smart Post.")
        self.archive_toggle_btn.clicked.connect(lambda: self._toggle_whatsapp_archive("auto"))
        tools.addWidget(self.archive_toggle_btn); tools.addStretch(); layout.addLayout(tools)
        cards = QGridLayout(); cards.setHorizontalSpacing(16); cards.setVerticalSpacing(16)
        modules = (
            ("01", "Cambio de estado v2", "Actualizá pedidos por Rendición de Chofer con la fecha y el estado elegidos.", "cambio_estado_v2_page"),
            ("02", "Reportes y Visitas", "Descargá los Excel de Epresis y enviá los reportes a tus grupos.", "reports_page"),
            ("03", "Denuncias", "Prepará denuncias, abrí la carpeta de PDF y copiá los mensajes de la última denuncia.", "denuncias_page"),
            ("04", "Búsqueda de guías", "Encontrá envíos por guía, remito o guía agente y consultá sus datos.", "busqueda_guias_page"),
            ("05", "Visitas sin foto", "Detectá fotos pendientes según la cantidad de visitas de cada envío.", "visitas_fotos_page"),
            ("06", "Mensajes a choferes", "Prepará mensajes por pedido y revisalos antes de enviar.", "mensajes_choferes_page"),
            ("07", "Distribuidor", "Buscá un distribuidor y escribile directamente.", "distribuidor_page"),
            ("08", "Creación de etiquetas", "Creá guías nuevas y guardá sus etiquetas en PNG.", "etiquetas_page"),
            ("09", "Cambio de estado v1", "Actualizá pedidos desde Arribo de paquetes.", "cambio_estado_page"),
            ("10", "Reportes nocturnos", "Consultá Clover BI y separá los QR Flex y Ecommerce de Epresis.", "nocturnos_page"),
            ("11", "Asistente IA", "Escribí o dictá tu pedido y revisá el resumen antes de confirmar.", "ia_page"),
            ("12", "Domicilio incorrecto", "Pedí la dirección correcta al cliente o escaneá el QR Flex si falta el teléfono.", "domicilio_page"),
            ("13", "Devoluciones", "Avisá a los distribuidores y seguí los paquetes hasta su devolución.", "devoluciones_page"),
        )
        for index, (number, title, body, target) in enumerate(modules):
            card = self._module_card(title, body, "Abrir módulo", number)
            card.findChild(QPushButton).clicked.connect(lambda checked=False, target=target: self.stack.setCurrentWidget(getattr(self, target)))
            cards.addWidget(card, index // 2, index % 2)
        cards.setColumnStretch(0, 1); cards.setColumnStretch(1, 1)
        layout.addLayout(cards); layout.addStretch(1)
        return scroll

    def _module_card(self, title_text, body_text, button_text, number=""):
        frame = QFrame(); frame.setObjectName("moduleCard")
        v = QVBoxLayout(frame); v.setContentsMargins(22, 20, 22, 20); v.setSpacing(12)
        tag = QLabel(number + "  /  MÓDULO"); tag.setObjectName("eyebrow"); v.addWidget(tag)
        title = QLabel(title_text); title.setWordWrap(True); title.setStyleSheet("font-size:20px;font-weight:700;")
        body = QLabel(body_text); body.setWordWrap(True); body.setStyleSheet("color:#a5a7ba;")
        btn = QPushButton(button_text); btn.setMinimumHeight(36); btn.setProperty("primary", True)
        v.addWidget(title); v.addWidget(body); v.addStretch(1); v.addWidget(btn)
        return frame

    def _build_reports_page(self):
        page = QWidget(); root = QVBoxLayout(page); root.setContentsMargins(8,8,8,8); root.setSpacing(12)
        nav = QHBoxLayout(); back = QPushButton("← Inicio"); back.clicked.connect(lambda: self.stack.setCurrentWidget(self.home_page))
        title = QLabel("Reportes y Visitas"); title.setStyleSheet("font-size:22px;font-weight:800;")
        nav.addWidget(back); nav.addWidget(title); nav.addStretch(1); root.addLayout(nav)

        controls = QHBoxLayout(); controls.addWidget(QLabel("Fecha del reporte:"))
        self.date = QDateEdit(); follow_business_date(self.date); self.date.setCalendarPopup(True); self.date.setDisplayFormat("dd-MM-yyyy"); self.date.setMinimumWidth(150)
        controls.addWidget(self.date)
        self.run_btn = QPushButton("Ejecutar"); self.dry_btn = QPushButton("Probar sin enviar"); self.open_reports_btn = QPushButton("Abrir reportes")
        self.run_btn.setProperty('primary', True)
        self.run_btn.clicked.connect(lambda: self._start_pipeline(False)); self.dry_btn.clicked.connect(lambda: self._start_pipeline(True)); self.open_reports_btn.clicked.connect(self._open_reports)
        for b in (self.run_btn,self.dry_btn,self.open_reports_btn): controls.addWidget(b)
        controls.addStretch(1); root.addLayout(controls)
        seller_controls = QHBoxLayout(); self.sellers_btn = QPushButton("Administrar sellers"); self.sellers_btn.clicked.connect(self._manage_report_sellers); seller_controls.addWidget(self.sellers_btn)
        self.sameday_btn = QPushButton("SAMEDAY EN RUTA"); self.sameday_btn.setToolTip("Generar y enviar SAMEDAY EN RUTA por separado para la fecha elegida.")
        self.sameday_btn.clicked.connect(lambda: self._start_pipeline(False, sameday_only=True)); seller_controls.addWidget(self.sameday_btn)
        seller_controls.addStretch(1); root.addLayout(seller_controls)

        stages = QGroupBox("Progreso"); sg = QGridLayout(stages); self.stage_labels = {}
        for i,(key,label) in enumerate((("epresis","Epresis"),("reportes","Reportes"),("visitas","Visitas"),("whatsapp","WhatsApp"))):
            name=QLabel(label); name.setStyleSheet("font-weight:700;")
            state=QLabel("Pendiente"); state.setAlignment(Qt.AlignCenter); state.setMinimumWidth(130); state.setStyleSheet("padding:6px;border-radius:6px;background:#303244;color:#a5a7ba;")
            self.stage_labels[key]=state; sg.addWidget(name,0,i); sg.addWidget(state,1,i)
        self.progress=QProgressBar(); self.progress.setRange(0,100); self.progress.setValue(0); sg.addWidget(self.progress,2,0,1,4); root.addWidget(stages)

        body=panel_splitter(Qt.Horizontal); logs_box=QGroupBox("Actividad en tiempo real"); lv=QVBoxLayout(logs_box)
        self.logs=QTextEdit(); self.logs.setReadOnly(True); self.logs.setLineWrapMode(QTextEdit.NoWrap); self.logs.setStyleSheet("font-family:Consolas,monospace;font-size:11px;")
        lv.addWidget(self.logs); body.addWidget(logs_box)
        summary_box=QGroupBox("Resumen por seller"); sv=QVBoxLayout(summary_box)
        self.summary=CopyableTableWidget(0,4); self.summary.setHorizontalHeaderLabels(["Seller","Epresis","Reporte","WhatsApp"])
        self.summary.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        for c in (1,2,3): self.summary.horizontalHeader().setSectionResizeMode(c,QHeaderView.ResizeToContents)
        self.summary.verticalHeader().setVisible(False); sv.addWidget(self.summary); body.addWidget(summary_box); body.setSizes([400, 600]); root.addWidget(body,1)
        return page

    def _toggle_whatsapp_archive(self, mode="auto"):
        if self.chat_thread is not None:
            return
        from app.delivery.gateway import motor_elegido
        from app.delivery.baileys_engine import detalle
        use_legacy = motor_elegido(load_config()) == "baileys"
        if use_legacy and QMessageBox.question(self, "Archivar / desarchivar",
                                              detalle("ARCHIVE_WEB_REQUIRED")) != QMessageBox.Yes:
            return
        self.archive_toggle_btn.setEnabled(False)
        self.statusBar().showMessage("Abriendo WhatsApp para archivar/desarchivar chats…")
        self.chat_thread = QThread(self)
        self.chat_worker = WhatsAppArchiveToggleWorker(mode, permitir_playwright=use_legacy)
        self.chat_worker.log_line.connect(self.statusBar().showMessage)
        self.chat_worker.moveToThread(self.chat_thread)
        self.chat_thread.started.connect(self.chat_worker.run)
        self.chat_worker.finished.connect(self._toggle_whatsapp_archive_finished)
        self.chat_worker.finished.connect(self.chat_thread.quit)
        self.chat_thread.finished.connect(self.chat_worker.deleteLater)
        self.chat_thread.finished.connect(self.chat_thread.deleteLater)
        self.chat_thread.finished.connect(self._clear_chat_worker)
        self.chat_thread.start()

    def _clear_chat_worker(self):
        self.chat_thread = None
        self.chat_worker = None

    def _toggle_whatsapp_archive_finished(self, ok: bool, result, detail: str):
        self.archive_toggle_btn.setEnabled(True)
        if not ok:
            self.statusBar().showMessage("Error al archivar/desarchivar chats")
            ErrorDialog(detail, self).exec()
            return
        mode = str((result or {}).get("mode") or "")
        count = int((result or {}).get("count") or 0)
        if mode == "unarchive":
            action = "desarchivado" if count == 1 else "desarchivados"
            text = f"{count} chat(s) {action}."
        else:
            action = "archivado" if count == 1 else "archivados"
            text = f"{count} chat(s) {action} desde Smart Post."
        self.statusBar().showMessage(text)
        QMessageBox.information(self, "WhatsApp", text)

    def _first_run_if_needed(self):
        cfg = load_config()
        if not cfg.get("app", {}).get("first_run_complete", False):
            wiz = InitialSetupWizard(self)
            if wiz.exec():
                self._load_sellers_table()
                QMessageBox.information(self, "Configuración guardada", "Configuración inicial completa. Ahora vinculá WhatsApp si todavía no está conectado.")

    def _load_sellers_table(self):
        if not hasattr(self, "summary"): return
        from app.reportes.filter_reports import desktop_options
        cfg=apply_desktop_sellers(load_config()); sellers=cfg.get("sellers",[]); options=desktop_options(cfg)
        self.sameday_btn.setEnabled(options['sameday'])
        extras=['VISITAS', 'SAMEDAY EN RUTA'] + [x['name'] for x in options.get('custom', [])]
        self.summary.setRowCount(len(sellers)+len(extras))
        for r,s in enumerate(sellers):
            self.summary.setItem(r,0,QTableWidgetItem(str(s["seller"])))
            for c in (1,2,3): self.summary.setItem(r,c,QTableWidgetItem("—"))
        for vr,name in enumerate(extras, start=len(sellers)):
            item=QTableWidgetItem(name); item.setBackground(QBrush(QColor("#303244"))); self.summary.setItem(vr,0,item)
            for c in (1,2,3): self.summary.setItem(vr,c,QTableWidgetItem("—"))

    def _set_busy(self,busy:bool):
        for b in (self.run_btn,self.dry_btn,self.sameday_btn,self.settings_btn,self.login_btn,self.sellers_btn): b.setEnabled(not busy)
        if not busy:
            from app.reportes.filter_reports import desktop_options
            self.sameday_btn.setEnabled(desktop_options(load_config())['sameday'])
        self.date.setEnabled(not busy)

    def _reset_stages(self):
        for label in self.stage_labels.values():
            label.setText("Pendiente"); label.setStyleSheet("padding:6px;border-radius:6px;background:#303244;color:#a5a7ba;")
        self.progress.setValue(0); self._load_sellers_table()

    def _stage(self,stage,status,payload):
        if stage in self.stage_labels:
            label=self.stage_labels[stage]
            if status=="running": label.setText("En curso…"); label.setStyleSheet("padding:6px;border-radius:6px;background:#463c2b;color:#f5cf85;")
            elif status=="ok": label.setText("✓ Completado"); label.setStyleSheet("padding:6px;border-radius:6px;background:#25433d;color:#95ddbb;")
            elif status=="error": label.setText("✗ Error"); label.setStyleSheet("padding:6px;border-radius:6px;background:#4b303d;color:#ffb4c1;")
        values={"epresis":8 if status=="running" else 28,"reportes":36 if status=="running" else 58,"visitas":64 if status=="running" else 76,"whatsapp":82 if status=="running" else 95}
        if stage in values:self.progress.setValue(max(self.progress.value(),values[stage]))
        if stage=="pipeline" and status=="ok":self.progress.setValue(100)

    def _manage_report_sellers(self):
        ReportSellersDialog(self).exec()
        self._load_sellers_table()

    def _start_pipeline(self,dry_run:bool,sameday_only:bool=False):
        qd=self.date.date(); selected=datetime(qd.year(),qd.month(),qd.day())
        from app.reportes.filter_reports import report_run_config
        cfg=report_run_config(apply_desktop_sellers(load_config()), sameday_only); scheduled=report_seller_configs(cfg, selected)
        from app.reportes.filter_reports import desktop_options, validate
        try: options=validate(desktop_options(cfg), cfg, require_group=True)
        except ValueError as exc:
            QMessageBox.warning(self,'Revisá los reportes',str(exc)); return
        active_filters=[x for x in options.get('custom',[]) if x.get('enabled',True)]
        if not scheduled and not (options['visitas'] or options['sameday'] or active_filters):
            QMessageBox.warning(self,"Sin sellers","No hay sellers habilitados para la fecha seleccionada."); return
        missing=[s["seller"] for s in scheduled if not str(s.get("whatsapp_group","")).strip()]
        if missing:
            QMessageBox.warning(self,"Faltan grupos","Completá en Administrar sellers los grupos de WhatsApp de:\n\n"+"\n".join(missing)); return
        visits_cfg=cfg.get("visitas") or {}
        if (options['visitas'] or options['sameday']) and not str(visits_cfg.get("whatsapp_group","")).strip():
            QMessageBox.warning(self,"Falta grupo de Visitas","Completá en Configuración el grupo de WhatsApp para VISITAS."); return
        self._reset_stages(); self.logs.clear(); self._set_busy(True)
        self.statusBar().showMessage("Preparando SAMEDAY EN RUTA…" if sameday_only else ("Ejecutando prueba…" if dry_run else "Ejecutando…"))
        self.thread=QThread(self); self.worker=PipelineWorker(selected,dry_run,sameday_only=sameday_only); self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run); self.worker.log_line.connect(self.logs.append); self.worker.stage.connect(self._stage); self.worker.finished.connect(self._pipeline_finished); self.worker.finished.connect(self.thread.quit)
        self.thread.finished.connect(self.worker.deleteLater); self.thread.finished.connect(self.thread.deleteLater); self.thread.start()

    def _pipeline_finished(self,code,summary,detail):
        self._set_busy(False); self._fill_summary(summary)
        if code==0:
            self.progress.setValue(100)
            pending=summary.get("whatsapp_pending",[]) or []
            if pending:
                self.statusBar().showMessage(f"Proceso finalizado con {len(pending)} envío(s) pendiente(s)")
                names="\n".join(f"• {x.get('seller')}: {x.get('reason','Error de WhatsApp')}" for x in pending)
                QMessageBox.warning(self,"SmartPost - envíos pendientes",f"Los reportes se generaron correctamente.\n\nQuedaron {len(pending)} envío(s) de WhatsApp pendientes después de los reintentos:\n\n{names}\n\nLos que figuran como enviados NO se volverán a enviar automáticamente.")
            else:
                self.statusBar().showMessage("Proceso finalizado correctamente")
                route = summary.get('en_ruta_sameday') or {}
                if self.worker.sameday_only and route.get('status') == 'no_data':
                    mode = 'No hay pedidos SAMEDAY EN RUTA para la fecha seleccionada. No se envió ningún archivo.'
                else:
                    mode="Prueba finalizada: los mensajes quedaron preparados pero no se enviaron." if summary.get("dry_run") else "Proceso finalizado: los reportes fueron enviados correctamente."
                QMessageBox.information(self,"SmartPost",mode)
        else:
            self.statusBar().showMessage("Proceso detenido por un error"); ErrorDialog(detail or str(summary.get("fatal_error","Error desconocido")),self).exec()

    def _fill_summary(self,summary):
        cfg=load_config(); row_by={self.summary.item(r,0).text():r for r in range(self.summary.rowCount())}; ep=summary.get("epresis",{}) or {}
        for s in ep.get("downloaded",[]):self._cell(row_by.get(s),1,"✓ Descargado","ok")
        for s in ep.get("no_data",[]):self._cell(row_by.get(s),1,"Sin guías","warn")
        for s in (ep.get("errors",{}) or {}):self._cell(row_by.get(s),1,"✗ Error","bad")
        proc=summary.get("processing",{}) or {}
        for s in (proc.get("reports",{}) or {}):self._cell(row_by.get(s),2,"✓ OK","ok")
        for b in proc.get("blocked",[]) or []:
            s=b.get("seller");
            if s in row_by:self._cell(row_by[s],2,"✗ Bloqueado","bad")
        for item in summary.get("whatsapp",[]) or []:
            s=item.get("seller");status=item.get("status","")
            if s not in row_by:continue
            if status in {"sent","already_sent"}:self._cell(row_by[s],3,"✓ Enviado","ok")
            elif status=="preview_only":self._cell(row_by[s],3,"✓ Preparado","ok")
            else:self._cell(row_by[s],3,"✗ Error","bad")
        visits=summary.get("visitas",{}) or {};vr=row_by.get("VISITAS");vstatus=visits.get("status") or visits.get("download_status")
        if vstatus=="generated":
            rows=visits.get("rows");self._cell(vr,1,f"✓ {rows} registros" if rows is not None else "✓ Descargado","ok");self._cell(vr,2,"✓ XLSX","ok")
        elif vstatus=="no_data":self._cell(vr,1,"Sin registros","warn");self._cell(vr,2,"—","warn");self._cell(vr,3,"No enviado","warn")
        elif vstatus=="disabled":self._cell(vr,1,"Deshabilitado","warn");self._cell(vr,2,"—","warn");self._cell(vr,3,"—","warn")
        elif vstatus=="error":self._cell(vr,1,"✗ Error","bad")
        route=summary.get('en_ruta_sameday',{}) or {}; rr=row_by.get('SAMEDAY EN RUTA'); route_status=route.get('status')
        if route_status=='generated': self._cell(rr,1,'✓ Descargado','ok'); self._cell(rr,2,'✓ XLSX','ok')
        elif route_status=='no_data': self._cell(rr,1,'Sin registros','warn'); self._cell(rr,2,'—','warn'); self._cell(rr,3,'No enviado','warn')
        elif route_status=='disabled': self._cell(rr,1,'Deshabilitado','warn'); self._cell(rr,2,'—','warn'); self._cell(rr,3,'—','warn')
        for item in summary.get('reportes_filtros',[]) or []:
            row=row_by.get(item.get('name')); status=item.get('status')
            if status=='generated': self._cell(row,1,'✓ Descargado','ok'); self._cell(row,2,'✓ XLSX','ok')
            elif status=='no_data': self._cell(row,1,'Sin registros','warn'); self._cell(row,2,'—','warn')

    def _cell(self,row,col,text,kind):
        if row is None:return
        item=QTableWidgetItem(text);item.setTextAlignment(Qt.AlignCenter);colors={"ok":QColor("#25433d"),"warn":QColor("#463c2b"),"bad":QColor("#4b303d")};item.setBackground(QBrush(colors[kind]));self.summary.setItem(row,col,item)

    def _settings(self):
        if SettingsDialog(self).exec():
            self._load_sellers_table()
            self.nocturnos_page.update_export_labels()

    def _login_whatsapp(self):
        from app.delivery.gateway import motor_elegido

        cfg = load_config()
        if motor_elegido(cfg) == "baileys":
            from app.gui.whatsapp_link_dialog import vincular_baileys

            result, error = vincular_baileys(cfg, self)
            if error:
                QMessageBox.warning(self, "WhatsApp", error)
            elif result and result.estado == "vinculado":
                number = result.cuenta.split("@")[0][-4:] if result.cuenta and result.cuenta.endswith("@s.whatsapp.net") else ""
                suffix = f" (terminación {number})" if number else ""
                QMessageBox.information(self, "WhatsApp", "WhatsApp quedó vinculado" + suffix + ".")
            return
        QMessageBox.information(self,"Vincular WhatsApp","Se abrirá una ventana de WhatsApp Web. Si aparece un QR, escanealo con el teléfono. SmartPost cerrará la ventana automáticamente cuando detecte que la sesión quedó vinculada.")
        self._set_busy(True);self.statusBar().showMessage("Esperando vinculación de WhatsApp…");self.thread=QThread(self);self.worker=WhatsAppLoginWorker();self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run);self.worker.finished.connect(self._login_finished);self.worker.finished.connect(self.thread.quit);self.thread.finished.connect(self.worker.deleteLater);self.thread.finished.connect(self.thread.deleteLater);self.thread.start()

    def _login_finished(self,ok,detail):
        self._set_busy(False);self.statusBar().showMessage("Listo")
        if ok:QMessageBox.information(self,"WhatsApp",detail)
        else:ErrorDialog(detail,self).exec()

    def _open_reports(self):
        cfg=load_config();folder=resolve_path(cfg,"reports");folder.mkdir(parents=True,exist_ok=True);QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def closeEvent(self, event):
        from app.delivery.gateway import hay_operacion_activa

        if hay_operacion_activa() or any(thread.isRunning() for thread in self.findChildren(QThread)):
            QMessageBox.information(self, "Proceso en curso", "Esperá a que termine el proceso antes de cerrar SmartPost.")
            event.ignore()
            return
        if self._update_running and self._update_dialog:
            QMessageBox.information(self, 'Actualización', 'Esperá a que termine la actualización antes de cerrar SmartPost.')
            event.ignore()
            return
        if self._update_dialog:
            self._update_dialog.hide()
        super().closeEvent(event)

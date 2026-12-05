from PySide6.QtCore import Qt
from PySide6.QtWidgets import QSplitter


def panel_splitter(orientation=Qt.Orientation.Vertical):
    splitter = QSplitter(orientation)
    splitter.setHandleWidth(9)
    splitter.setChildrenCollapsible(False)
    splitter.setToolTip('Arrastrá el separador para cambiar el tamaño de los paneles.')
    splitter.setStyleSheet('QSplitter::handle { background: #49465f; border-radius: 3px; } QSplitter::handle:hover { background: #8b70e7; }')
    return splitter

import os
from unittest import TestCase

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QPushButton, QTableWidgetItem

from app.gui.copyable import CheckDelegate, CopyableListWidget, CopyableResultCombo, CopyableTableWidget


class TestCopySelection(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.table = CopyableTableWidget(4, 3)
        self.table.resize(440, 245)
        for r in range(4):
            for c in range(3):
                self.table.setItem(r, c, QTableWidgetItem(f"{r}{c}"))
        self.table.show()
        self.app.processEvents()
        self.addCleanup(self.table.close)

    def click(self, r, c, keys=Qt.NoModifier):
        pos = self.table.visualItemRect(self.table.item(r, c)).center()
        QTest.mouseClick(self.table.viewport(), Qt.LeftButton, keys, pos)

    def test_single_ctrl_toggle_shift_and_clipboard(self):
        self.click(0, 0)
        self.assertEqual(self.table.selection_text(), "00")
        self.click(2, 0, Qt.ControlModifier)
        self.assertEqual(self.table.selection_text(), "00\n20")
        self.click(0, 0, Qt.ControlModifier)
        self.assertEqual(self.table.selection_text(), "20")
        self.click(1, 1)
        self.click(3, 2, Qt.ShiftModifier)
        self.assertEqual(self.table.selection_text(), "11\t12\n21\t22\n31\t32")
        if self.app.platformName() == "offscreen":
            QTest.keyClick(self.table, Qt.Key_C, Qt.ControlModifier)
            self.assertEqual(self.app.clipboard().text(), self.table.selection_text())

    def test_all_only_visible_and_in_display_order(self):
        self.table.hideRow(1)
        self.table.hideColumn(1)
        self.table.horizontalHeader().moveSection(2, 0)
        QTest.keyClick(self.table, Qt.Key_A, Qt.ControlModifier)
        self.assertEqual(self.table.selection_text(), "02\t00\n22\t20\n32\t30")
        self.table.hideRow(2)
        self.assertEqual(self.table.selection_text(), "02\t00\n32\t30")

    def test_sparse_selection_omits_unselected_data(self):
        self.click(0, 0)
        self.click(2, 2, Qt.ControlModifier)
        self.assertEqual(self.table.selection_text(), "00\t\n\t22")
        self.click(2, 0, Qt.ControlModifier)
        self.assertEqual(self.table.selection_text(), "00\t\n20\t22")

    def test_control_click_phone_and_shift_click_state_select_without_opening(self):
        button = QPushButton("Teléfono")
        clicked = []
        button.clicked.connect(lambda: clicked.append(1))
        self.table.setCellWidget(0, 1, button)
        combo = QComboBox()
        combo.addItems(["No cambiar", "En ruta"])
        combo.setCurrentIndex(1)
        self.table.setCellWidget(1, 1, combo)
        self.app.processEvents()
        self.click(0, 0)
        QTest.mouseClick(button, Qt.LeftButton, Qt.ControlModifier)
        self.assertEqual(clicked, [])
        self.assertEqual(self.table.selection_text(), "00\t01")
        self.click(0, 0)
        QTest.mouseClick(combo, Qt.LeftButton, Qt.ShiftModifier)
        self.assertFalse(combo.view().isVisible())
        self.assertEqual(self.table.selection_text(), "00\t01\n10\tEn ruta")
        QTest.mouseClick(button, Qt.LeftButton)
        self.assertEqual(clicked, [1])

    def test_copy_check_state_without_changing_it(self):
        item = self.table.item(0, 0)
        self.table.setItemDelegateForColumn(0, CheckDelegate(self.table))
        item.setText("")
        item.setCheckState(Qt.Checked)
        pos = self.table.visualItemRect(item).center()
        pos.setX(8)
        QTest.mouseClick(self.table.viewport(), Qt.LeftButton, Qt.ControlModifier, pos)
        self.assertEqual(item.checkState(), Qt.Checked)
        self.assertEqual(self.table.selection_text(), "Sí")
        QTest.mouseClick(self.table.viewport(), Qt.LeftButton, Qt.NoModifier, pos)
        self.assertEqual(item.checkState(), Qt.Unchecked)

    def test_copy_result_does_not_change_distributor(self):
        results = CopyableResultCombo()
        results.addItems(["Primero", "Segundo"])
        results.setCurrentIndex(1)
        if self.app.platformName() == "offscreen":
            QTest.keyClick(results, Qt.Key_C, Qt.ControlModifier)
            self.assertEqual(self.app.clipboard().text(), "Segundo")
        self.assertEqual(results.currentIndex(), 1)
        results.close()

    def test_right_click_copy_all_and_copy_selected(self):
        from unittest.mock import patch
        from PySide6.QtGui import QContextMenuEvent
        from PySide6.QtWidgets import QMenu

        class TestMenu(QMenu):
            choice = 0

            def exec(self, pos):
                return self.actions()[self.choice]

        self.click(0, 0)
        self.click(2, 0, Qt.ControlModifier)
        pos = self.table.visualItemRect(self.table.item(0, 0)).center()
        event = QContextMenuEvent(QContextMenuEvent.Mouse, pos, self.table.mapToGlobal(pos))
        with patch("app.gui.copyable.QMenu", TestMenu):
            self.table.contextMenuEvent(event)
        self.assertEqual(self.table.selection_text(), "00\n20")
        self.table.hideRow(2)
        TestMenu.choice = 2
        with patch("app.gui.copyable.QMenu", TestMenu):
            self.table.contextMenuEvent(event)
        self.assertEqual(self.table.selection_text(), "00\t01\t02\n10\t11\t12\n30\t31\t32")

    def test_return_closeout_drills_down_to_the_guides_behind_each_count(self):
        from datetime import date
        from app.gui.incidencias_page import ReturnCloseout
        from app.incidencias.model import Incident

        day = date(2026, 12, 30)
        rows = [
            Incident(day.isoformat(), str(i), issue, current=current, delivery=delivery,
                     verified=True, driver="Chofer de prueba")
            for i, (issue, current, delivery) in enumerate([
                (97, 97, "sent"), (51, 135, "sent"), (119, 136, "sent"), (119, 136, ""),
            ], 1)
        ]
        dialog = ReturnCloseout(None, rows, day, day)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        original = dialog.summary.toPlainText()

        def guides(r, c, keys=Qt.NoModifier):
            item = dialog.table.item(r, c)
            pos = dialog.table.visualItemRect(item).center()
            QTest.mouseClick(dialog.table.viewport(), Qt.LeftButton, keys, pos)
            self.assertEqual(dialog.tabs.currentIndex(), 1)
            return [dialog.details.item(i, 0).text() for i in range(dialog.details.rowCount())]

        self.assertEqual(guides(0, 1), ["1"])
        self.assertEqual(guides(3, 1), ["1", "2", "3", "4"])
        self.assertEqual(guides(1, 4), ["2"])
        self.assertEqual(guides(3, 5), ["3"])
        self.assertEqual(guides(2, 7), ["4"])
        self.assertEqual(guides(2, 1, Qt.ControlModifier), ["4"])
        self.assertEqual(dialog.table.selection_text(), "2\t1")
        self.assertEqual(guides(2, 3), [])
        dialog.reset.click()
        self.assertEqual(dialog.details.rowCount(), 4)
        for r in range(dialog.table.rowCount()):
            for c in range(1, dialog.table.columnCount()):
                self.assertEqual(len(guides(r, c)), int(dialog.table.item(r, c).text()))
        self.assertEqual(dialog.summary.toPlainText(), original)
        if self.app.platformName() == "offscreen":
            dialog.copy_button.click()
            self.assertEqual(self.app.clipboard().text(), original)

    def test_copy_list(self):
        items = CopyableListWidget()
        items.addItems(["Primero", "Segundo", "Tercero"])
        items.item(1).setHidden(True)
        items.selectAll()
        self.assertEqual(items.selection_text(), "Primero\nTercero")
        items.close()

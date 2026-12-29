from types import SimpleNamespace
from unittest import TestCase

from app.gui.nocturnos_page import NocturnosPage
from app.nocturnos import service as night


class NightFiltersTest(TestCase):
    def test_filtros_combinados_y_cambios_visibles(self):
        rows = [
            night.Order(str(i), f"R-{i}", night.DOOR, qr, seller=seller, address=street)
            for i, (qr, seller, street) in enumerate([
                (night.FLEX, "A", "San Martín 100"),
                (night.ECOM, "B", "San Martín 100"),
                (night.FLEX, "C", "San Martín 100"),
                (night.FLEX, "A", "Calle 10"),
            ])
        ]
        for row in rows:
            row.propose()
        page = SimpleNamespace(rows=rows, index=list(map(NocturnosPage.search_text, rows)),
                               column_filters={2: {"A", "B"}, 3: {"San Martín 100"}})
        page.visible = NocturnosPage.matches(page, "", "san martin")
        self.assertEqual(page.visible, [0, 1])
        self.assertEqual(NocturnosPage.selected(page), [0, 1])
        self.assertEqual(NocturnosPage.matches(page, night.FLEX, ""), [0])
        self.assertEqual(NocturnosPage.matches(page, "", "R-1"), [1])
        self.assertEqual(NocturnosPage.matches(page, "", "", skip=2), [0, 1, 2])
        page.column_filters[1] = {"R-3"}
        self.assertEqual(NocturnosPage.matches(page, "", ""), [])

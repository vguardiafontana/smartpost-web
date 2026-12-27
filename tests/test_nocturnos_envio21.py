from types import SimpleNamespace

import pytest

from app.core.state import RecentDispatch, StateDB


def test_cierre_21_evitar_reenvio_de_otra_tanda(tmp_path):
    db = StateDB(tmp_path / "test.db")
    dest = SimpleNamespace(cuenta="test", id_opaco="grupo", motor="baileys")
    def send(key, at, hour=21):
        db.begin_file_attempt(key, "png"+key, "grupo", f"Reporte {hour} FLEX - 2026-12-26.png",
                              f"Reporte {hour}", "26-12-2026", dest, at)
    try:
        send("uno", 1000)
        with pytest.raises(RecentDispatch, match="sending"):
            send("dos", 1001)
        db.finish_file_attempt("uno","sent","test")
        with pytest.raises(RecentDispatch, match="sent"):
            send("tres", 1100)
        send("cuatro", 1101, 23)
        send("cinco", 1121)
        db.finish_file_attempt("cinco","not_sent",None)
        send("seis", 1122)
    finally:
        db.close()

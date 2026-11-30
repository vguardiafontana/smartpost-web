from pathlib import Path


def test_final_visitas_close_delay_present():
    src = (Path(__file__).parents[1] / "app" / "delivery" / "report_delivery.py").read_text(encoding="utf-8")
    assert 'final_visitas_close_delay_ms' in src
    assert '5000' in src
    assert 'auto_send and results[job[0]]["status"] == "sent"' in src

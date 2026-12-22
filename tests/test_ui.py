from pathlib import Path
from unittest.mock import Mock

import pytest
import requests
from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[1] / "frontend" / "app.py"


@pytest.mark.parametrize("error", [requests.ConnectionError(), requests.Timeout()])
def test_unavailable(monkeypatch, error):
    monkeypatch.setattr(requests, "request", Mock(side_effect=error))
    ui = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not ui.exception and ui.error


def test_new_place(monkeypatch):
    response = Mock(status_code=200, ok=True)
    response.json.return_value = []
    http = Mock(return_value=response)
    monkeypatch.setattr(requests, "request", http)
    ui = AppTest.from_file(str(APP), default_timeout=30).run()
    ui.radio[0].set_value("Добавить город").run()
    ui.text_input[0].input("Тула")
    response.json.return_value = {"id": 1}
    ui.button[0].click().run()
    assert http.call_args.args[0] == "POST"
    assert http.call_args.kwargs["json"]["name"] == "Тула"
    assert ui.success and not ui.exception

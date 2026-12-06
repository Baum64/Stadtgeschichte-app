"""Gemeinsame Vorkehrungen: Tests laufen offline und schreiben nicht in den echten Cache."""

import pytest
import requests


@pytest.fixture(autouse=True)
def no_network(monkeypatch, tmp_path):
    """Echte HTTP-Anfragen sind in Tests ein Fehler (Fakes ersetzen die Session)."""

    def refuse(self, method, url, *args, **kwargs):
        raise RuntimeError(f"Netzzugriff im Test: {method} {url}")

    monkeypatch.setattr(requests.Session, "request", refuse)
    # Datei-Cache der App (http.default_cache_path) in ein temporäres Verzeichnis
    monkeypatch.setenv("STADTGESCHICHTE_CACHE", str(tmp_path / "http.sqlite"))

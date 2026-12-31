"""No test reaches the network through the source-trust step: its one transport is replaced for every test."""

import pytest


@pytest.fixture(autouse=True)
def _no_trust_network(monkeypatch):
    def refuse(url, timeout):
        raise OSError("tests do not use the network")

    monkeypatch.setattr("core.trust.http.open_url", refuse)

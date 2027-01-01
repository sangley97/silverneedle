"""No test reaches the network through the source-trust step: its one transport is replaced for every test."""

import pytest


@pytest.fixture(autouse=True)
def _no_trust_network(monkeypatch):
    def refuse(url, timeout):
        raise OSError("tests do not use the network")

    monkeypatch.setattr("core.trust.http.open_url", refuse)


@pytest.fixture(autouse=True)
def _no_summary_model(monkeypatch):
    """The summary of a split check would call the claude CLI; a test passes its own summarizer to use it."""
    monkeypatch.setattr("core.workflow.check.real_summarizer", lambda outcome, items, observer: None)

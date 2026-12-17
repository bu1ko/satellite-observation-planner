"""All tests run offline, including the real end-to-end replay."""

import json
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from datetime import datetime, timedelta

import pytest

from data_source import load_demo_catalog
from models import ObservationInterval, SatelliteRecord
from data_source import ROOT, read_snapshot
from models import UTC


@pytest.fixture(autouse=True)
def prohibit_network(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Tests must not connect to the network.")
    monkeypatch.setattr(socket.socket, "connect", forbidden)


@pytest.fixture
def omm():
    return load_demo_catalog()[0]


@pytest.fixture
def satellite(omm):
    return SatelliteRecord(omm)


@pytest.fixture
def interval(satellite):
    """Artificial minutes/weights are algorithm fixtures, not predicted passes."""
    base = datetime(2026, 1, 1, tzinfo=UTC)
    def make(identifier, start, end, weight):
        return ObservationInterval(identifier, satellite, base + timedelta(minutes=start),
                                   base + timedelta(minutes=end), weight)
    return make


@pytest.fixture(scope="session")
def replay():
    manifest = json.loads((ROOT / "data" / "demo.json").read_text())
    return manifest, read_snapshot(ROOT / manifest["snapshot"])

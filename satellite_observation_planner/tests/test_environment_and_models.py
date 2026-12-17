"""Offline checks of domain invariants and the installed orbital engine."""

import math
from zoneinfo import ZoneInfoNotFoundError

import pytest
from skyfield.api import EarthSatellite, load

from data_source import load_demo_catalog
from models import Observer


@pytest.mark.parametrize("latitude,longitude", [(90, 180), (-90, -180), (42.2808, -83.743)])
def test_observer_preserves_wgs84_coordinates(latitude, longitude):
    location = Observer(latitude, longitude, elevation_m=250).as_skyfield()
    assert location.latitude.degrees == pytest.approx(latitude)
    assert location.longitude.degrees == pytest.approx(longitude)
    assert location.elevation.m == pytest.approx(250)


@pytest.mark.parametrize("kwargs", [
    {"latitude": 90.01}, {"latitude": -90.01},
    {"longitude": 180.01}, {"longitude": -180.01},
    {"latitude": math.nan}, {"longitude": math.inf}, {"elevation_m": math.nan},
])
def test_observer_rejects_invalid_coordinates(kwargs):
    values = {"latitude": 0, "longitude": 0, **kwargs}
    with pytest.raises(ValueError):
        Observer(**values)


def test_observer_rejects_unknown_timezone():
    with pytest.raises(ZoneInfoNotFoundError):
        Observer(0, 0, timezone="Invalid/Nowhere")


def test_real_omm_sample_propagates_at_its_epoch_without_network():
    record, = load_demo_catalog()
    satellite = EarthSatellite.from_omm(load.timescale(builtin=True), record)
    position = satellite.at(satellite.epoch)
    assert satellite.name == "ISS (ZARYA)"
    assert satellite.model.satnum == 25544
    assert satellite.epoch.utc_strftime("%Y-%m-%d") == "2024-05-06"
    assert position.message is None
    assert all(math.isfinite(float(value)) for value in position.xyz.km)

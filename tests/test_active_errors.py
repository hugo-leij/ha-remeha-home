"""Test the active errors sensor."""

from __future__ import annotations

from datetime import timedelta
import logging
from unittest.mock import MagicMock

from aiohttp import ClientError, ClientResponseError
import pytest
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)

from .conftest import APPLIANCE_ID, entity_id, refresh, setup_integration

ACTIVE_ERRORS = "activeErrors"
# The fields of an error aren't known, so the sensor must not depend on them
ERRORS = [{"example": "first"}, {"example": "second"}]


def api_error(status: int) -> ClientResponseError:
    """Return an error response of the API."""
    return ClientResponseError(MagicMock(), (), status=status)


def sensor(hass: HomeAssistant):
    """Return the state of the active errors sensor."""
    return hass.states.get(entity_id(hass, "sensor", APPLIANCE_ID, ACTIVE_ERRORS))


def warnings(caplog) -> list[logging.LogRecord]:
    """Return the log records about the active errors from warning level."""
    return [
        record
        for record in caplog.records
        if record.levelno >= logging.WARNING
        and "active errors" in record.getMessage().lower()
    ]


async def test_no_errors(hass: HomeAssistant, config_entry, mock_api) -> None:
    """Without active errors the sensor shows 0."""
    await setup_integration(hass, config_entry, mock_api)

    assert sensor(hass).state == "0"
    assert sensor(hass).attributes["errors"] == []
    assert sensor(hass).attributes["friendly_name"] == "Home Active Errors"
    # A count, so Home Assistant shows a graph and keeps long-term statistics
    assert sensor(hass).attributes["state_class"] == "measurement"


async def test_active_errors(
    hass: HomeAssistant, hass_client, config_entry, mock_api
) -> None:
    """The sensor counts the errors, the attribute and the diagnostics have them."""
    mock_api.async_get_active_errors.return_value = ERRORS
    await setup_integration(hass, config_entry, mock_api)

    assert sensor(hass).state == "2"
    assert sensor(hass).attributes["errors"] == ERRORS
    diagnostics = await get_diagnostics_for_config_entry(
        hass, hass_client, config_entry
    )
    assert diagnostics["dashboard"]["appliances"][0][ACTIVE_ERRORS] == ERRORS


async def test_requested_every_15_minutes(
    hass: HomeAssistant, config_entry, mock_api, freezer
) -> None:
    """The errors are requested every 15 minutes while the error status is the same."""
    await setup_integration(hass, config_entry, mock_api)
    mock_api.async_get_active_errors.return_value = ERRORS

    freezer.tick(timedelta(minutes=5))
    await refresh(hass, config_entry)
    assert mock_api.async_get_active_errors.call_count == 1
    assert sensor(hass).state == "0"

    freezer.tick(timedelta(minutes=10))
    await refresh(hass, config_entry)
    assert mock_api.async_get_active_errors.call_count == 2
    assert sensor(hass).state == "2"


async def test_requested_when_the_error_status_changes(
    hass: HomeAssistant, config_entry, mock_api, appliance, freezer
) -> None:
    """A change of the error status requests the errors right away, once."""
    await setup_integration(hass, config_entry, mock_api)

    mock_api.async_get_active_errors.return_value = ERRORS
    appliance["errorStatus"] = "Error"
    for _ in range(2):
        freezer.tick(timedelta(minutes=1))
        await refresh(hass, config_entry)
        assert mock_api.async_get_active_errors.call_count == 2
        assert sensor(hass).state == "2"


@pytest.mark.parametrize(
    "failure", [api_error(500), api_error(404), ClientError(), TimeoutError()]
)
async def test_failed_request_keeps_the_errors(
    hass: HomeAssistant, config_entry, mock_api, freezer, failure
) -> None:
    """A failed request keeps the last errors and is tried again after 15 minutes."""
    mock_api.async_get_active_errors.return_value = ERRORS
    await setup_integration(hass, config_entry, mock_api)

    mock_api.async_get_active_errors.side_effect = failure
    freezer.tick(timedelta(minutes=15))
    await refresh(hass, config_entry)
    assert sensor(hass).state == "2"

    mock_api.async_get_active_errors.side_effect = None
    mock_api.async_get_active_errors.return_value = []
    freezer.tick(timedelta(minutes=15))
    await refresh(hass, config_entry)
    assert sensor(hass).state == "0"


@pytest.mark.parametrize("failure", [api_error(500), ClientError(), TimeoutError()])
async def test_first_request_fails(
    hass: HomeAssistant, config_entry, mock_api, freezer, caplog, failure
) -> None:
    """The errors are unknown until a request succeeds, the integration still loads."""
    mock_api.async_get_active_errors.side_effect = failure
    await setup_integration(hass, config_entry, mock_api)
    assert sensor(hass).state == STATE_UNKNOWN
    assert sensor(hass).attributes["errors"] is None
    assert len(warnings(caplog)) == 1

    mock_api.async_get_active_errors.side_effect = None
    freezer.tick(timedelta(minutes=15))
    await refresh(hass, config_entry)
    assert sensor(hass).state == "0"


@pytest.mark.parametrize("status", [400, 404])
async def test_not_available(
    hass: HomeAssistant, config_entry, mock_api, freezer, caplog, status
) -> None:
    """An appliance without this request is asked once and gets no sensor."""
    mock_api.async_get_active_errors.side_effect = api_error(status)
    await setup_integration(hass, config_entry, mock_api)
    freezer.tick(timedelta(minutes=15))
    await refresh(hass, config_entry)

    assert entity_id(hass, "sensor", APPLIANCE_ID, ACTIVE_ERRORS) is None
    assert mock_api.async_get_active_errors.call_count == 1
    assert not warnings(caplog)


async def test_unexpected_response(
    hass: HomeAssistant, config_entry, mock_api, caplog
) -> None:
    """A response that isn't a list is not counted."""
    mock_api.async_get_active_errors.return_value = {"example": "first"}
    await setup_integration(hass, config_entry, mock_api)

    assert sensor(hass).state == STATE_UNKNOWN
    assert len(warnings(caplog)) == 1

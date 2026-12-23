"""Fixtures wiring the integration to a real Home Assistant core, a scripted Proton CLI and scripted Proton HTTP."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from homeassistant.config_entries import ConfigEntryState
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proton_drive.cli import ProtonCLI
from custom_components.proton_drive.const import CLI_CHECKSUMS, CONF_BACKUP_FOLDER, DOMAIN

from .api_double import API
from .cli_double import CLI
from .double import Double

if TYPE_CHECKING:
    from collections.abc import Generator, Iterator

    from homeassistant.core import HomeAssistant

BINARY = b"proton-drive binary"
BACKUP_FOLDER = "/my-files/HA Backups"
EMAIL = "user@example.com"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(request: pytest.FixtureRequest) -> None:
    request.getfixturevalue("enable_custom_integrations")


@pytest.fixture(autouse=True)
def fresh_auth_serialization(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ProtonCLI, "_ProtonCLI__critical", ProtonCLI._CriticalState())  # noqa: SLF001


@pytest.fixture(autouse=True)
def double_checks() -> Generator[None]:
    Double.reset()
    yield
    Double.ensure()


@pytest.fixture
def cli(hass: HomeAssistant, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[CLI]:
    hass.config.config_dir = str(tmp_path / "config")
    for key in CLI_CHECKSUMS:
        monkeypatch.setitem(CLI_CHECKSUMS, key, hashlib.sha512(BINARY).hexdigest())
    double = CLI(
        binary=Path(hass.config.cache_path(DOMAIN, "proton-drive")),
        xdg=Path(hass.config.cache_path(DOMAIN, "xdg")),
        monkeypatch=monkeypatch,
    )
    yield double
    assert double.unexpected == []


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Iterator[API]:
    double = API.install(monkeypatch)
    yield double
    assert double.unexpected == []


@pytest.fixture
def entry(hass: HomeAssistant) -> MockConfigEntry:
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        title=EMAIL,
        unique_id=DOMAIN,
        data={CONF_BACKUP_FOLDER: BACKUP_FOLDER},
    )
    config_entry.add_to_hass(hass)
    return config_entry


@pytest.fixture
async def loaded(hass: HomeAssistant, entry: MockConfigEntry, cli: CLI, api: API) -> MockConfigEntry:
    cli.signed_in()
    cli.installed(BINARY)
    cli.starts()
    api.knows_user(EMAIL)
    cli.has(BACKUP_FOLDER)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.LOADED
    return entry

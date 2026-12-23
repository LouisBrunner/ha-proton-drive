from __future__ import annotations

from typing import TYPE_CHECKING

import aiohttp
import pytest
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.proton_drive.const import CONF_BACKUP_FOLDER, DOMAIN

from .conftest import BACKUP_FOLDER, BINARY, EMAIL

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .api_double import API
    from .cli_double import CLI


def reauth_flows(hass: HomeAssistant) -> list[str]:
    return [flow["context"]["source"] for flow in hass.config_entries.flow.async_progress()]


async def set_up(hass: HomeAssistant, entry: MockConfigEntry) -> ConfigEntryState:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry.state


async def test_first_start_downloads_the_cli_and_uses_the_existing_backup_folder(
    hass: HomeAssistant, entry: MockConfigEntry, cli: CLI, api: API
) -> None:
    cli.signed_in()
    api.serves_cli(BINARY)
    cli.starts()
    api.knows_user(EMAIL)
    cli.has(BACKUP_FOLDER)

    assert await set_up(hass, entry) is ConfigEntryState.LOADED
    assert cli.binary.read_bytes() == BINARY
    assert cli.binary.stat().st_mode & 0o111
    assert [env["XDG_DATA_HOME"] for env in cli.environments] == [str(cli.xdg)] * 2


async def test_the_backup_folder_is_created_when_it_does_not_exist_yet(
    hass: HomeAssistant, entry: MockConfigEntry, cli: CLI, api: API
) -> None:
    cli.signed_in()
    cli.installed(BINARY)
    cli.starts()
    api.knows_user(EMAIL)
    cli.lacks(BACKUP_FOLDER)
    cli.creates_folder("/my-files", "HA Backups")

    assert await set_up(hass, entry) is ConfigEntryState.LOADED


async def test_a_cli_with_the_wrong_checksum_is_downloaded_again(
    hass: HomeAssistant, entry: MockConfigEntry, cli: CLI, api: API
) -> None:
    cli.signed_in()
    cli.installed(b"tampered with")
    api.serves_cli(BINARY)
    cli.starts()
    api.knows_user(EMAIL)
    cli.has(BACKUP_FOLDER)

    assert await set_up(hass, entry) is ConfigEntryState.LOADED
    assert cli.binary.read_bytes() == BINARY


async def test_a_downloaded_cli_with_the_wrong_checksum_is_refused(
    hass: HomeAssistant, entry: MockConfigEntry, cli: CLI, api: API
) -> None:
    api.serves_cli(b"not what Proton published")

    assert await set_up(hass, entry) is ConfigEntryState.SETUP_ERROR
    assert not cli.binary.exists()


async def test_the_placeholder_title_is_replaced_by_the_account_email(hass: HomeAssistant, cli: CLI, api: API) -> None:
    placeholder = MockConfigEntry(
        domain=DOMAIN, title="CLI", unique_id=DOMAIN, data={CONF_BACKUP_FOLDER: BACKUP_FOLDER}
    )
    placeholder.add_to_hass(hass)
    cli.signed_in()
    cli.installed(BINARY)
    cli.starts()
    api.knows_user(EMAIL, times=2)
    cli.has(BACKUP_FOLDER)

    assert await set_up(hass, placeholder) is ConfigEntryState.LOADED
    assert placeholder.title == EMAIL


async def test_the_placeholder_title_survives_when_the_email_cannot_be_fetched_yet(
    hass: HomeAssistant, cli: CLI, api: API
) -> None:
    placeholder = MockConfigEntry(
        domain=DOMAIN, title="Proton Drive", unique_id=DOMAIN, data={CONF_BACKUP_FOLDER: BACKUP_FOLDER}
    )
    placeholder.add_to_hass(hass)
    cli.signed_in()
    cli.installed(BINARY)
    cli.starts()
    api.rejects_user_lookup(400)
    api.knows_user(EMAIL)
    cli.has(BACKUP_FOLDER)

    assert await set_up(hass, placeholder) is ConfigEntryState.LOADED
    assert placeholder.title == "Proton Drive"


async def test_legacy_entries_without_a_backup_folder_must_be_recreated(hass: HomeAssistant, cli: CLI) -> None:
    legacy = MockConfigEntry(domain=DOMAIN, title="Proton Drive", unique_id=DOMAIN, data={})
    legacy.add_to_hass(hass)

    assert await set_up(hass, legacy) is ConfigEntryState.SETUP_ERROR
    assert cli.environments == []


async def test_start_is_retried_while_the_cli_cannot_be_downloaded(
    hass: HomeAssistant, entry: MockConfigEntry, cli: CLI, api: API
) -> None:
    api.cli_download_fails(aiohttp.ClientConnectionError())

    assert await set_up(hass, entry) is ConfigEntryState.SETUP_RETRY
    assert not cli.binary.exists()


async def test_start_fails_when_the_cli_refuses_to_run(hass: HomeAssistant, entry: MockConfigEntry, cli: CLI) -> None:
    cli.installed(BINARY)
    cli.fails_to_start("illegal instruction")

    assert await set_up(hass, entry) is ConfigEntryState.SETUP_ERROR


@pytest.mark.parametrize("status", [401, 403])
async def test_a_rejected_session_asks_the_user_to_sign_in_again(
    hass: HomeAssistant, entry: MockConfigEntry, cli: CLI, api: API, status: int
) -> None:
    cli.signed_in()
    cli.installed(BINARY)
    cli.starts()
    api.rejects_user_lookup(status)
    cli.starts()

    assert await set_up(hass, entry) is ConfigEntryState.SETUP_ERROR
    assert reauth_flows(hass) == [SOURCE_REAUTH]


async def test_never_having_signed_in_asks_the_user_to_sign_in(
    hass: HomeAssistant, entry: MockConfigEntry, cli: CLI
) -> None:
    cli.installed(BINARY)
    cli.starts()
    cli.starts()

    assert await set_up(hass, entry) is ConfigEntryState.SETUP_ERROR
    assert reauth_flows(hass) == [SOURCE_REAUTH]


@pytest.mark.parametrize("status", [500, 503])
async def test_start_is_retried_while_proton_is_down(
    hass: HomeAssistant, entry: MockConfigEntry, cli: CLI, api: API, status: int
) -> None:
    cli.signed_in()
    cli.installed(BINARY)
    cli.starts()
    api.rejects_user_lookup(status)

    assert await set_up(hass, entry) is ConfigEntryState.SETUP_RETRY
    assert reauth_flows(hass) == []


async def test_start_is_retried_while_proton_is_unreachable(
    hass: HomeAssistant, entry: MockConfigEntry, cli: CLI, api: API
) -> None:
    cli.signed_in()
    cli.installed(BINARY)
    cli.starts()
    api.user_lookup_fails(aiohttp.ClientConnectionError())

    assert await set_up(hass, entry) is ConfigEntryState.SETUP_RETRY


async def test_start_fails_on_an_unexpected_api_answer(
    hass: HomeAssistant, entry: MockConfigEntry, cli: CLI, api: API
) -> None:
    cli.signed_in()
    cli.installed(BINARY)
    cli.starts()
    api.rejects_user_lookup(400)

    assert await set_up(hass, entry) is ConfigEntryState.SETUP_ERROR
    assert reauth_flows(hass) == []


async def test_a_stored_session_the_cli_no_longer_accepts_asks_the_user_to_sign_in_again(
    hass: HomeAssistant, entry: MockConfigEntry, cli: CLI, api: API
) -> None:
    cli.signed_in()
    cli.installed(BINARY)
    cli.starts()
    api.knows_user(EMAIL)
    cli.rejects_session(BACKUP_FOLDER)
    cli.starts()

    assert await set_up(hass, entry) is ConfigEntryState.SETUP_ERROR
    assert reauth_flows(hass) == [SOURCE_REAUTH]


async def test_unloading_and_loading_again_reuses_the_cli(
    hass: HomeAssistant, loaded: MockConfigEntry, cli: CLI, api: API
) -> None:
    assert await hass.config_entries.async_unload(loaded.entry_id)
    assert loaded.state is ConfigEntryState.NOT_LOADED

    cli.starts()
    api.knows_user(EMAIL)
    cli.has(BACKUP_FOLDER)

    assert await hass.config_entries.async_setup(loaded.entry_id)
    assert loaded.state is ConfigEntryState.LOADED

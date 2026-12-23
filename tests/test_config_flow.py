from __future__ import annotations

from typing import TYPE_CHECKING, Any

import aiohttp
import pytest
from homeassistant.config_entries import SOURCE_RECONFIGURE, ConfigEntryState

from custom_components.proton_drive.const import CONF_BACKUP_FOLDER, DOMAIN

from .cli_double import file, folder
from .conftest import BACKUP_FOLDER, BINARY, EMAIL
from .frontend import Frontend, aborted, created, fields, form, progress

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from .api_double import API
    from .cli_double import CLI

SIGN_IN_URL = "https://account.proton.me/sign-in?token=abc"


def folder_options(step: dict[str, Any]) -> list[str]:
    [backup_folder] = fields(step)
    assert backup_folder["name"] == CONF_BACKUP_FOLDER
    return backup_folder["selector"]["select"]["options"]


async def test_a_new_user_signs_in_in_the_browser_then_picks_a_backup_folder(
    hass: HomeAssistant, cli: CLI, api: API
) -> None:
    api.serves_cli(BINARY)
    cli.starts()
    cli.opens_login(SIGN_IN_URL)
    cli.lists("/", {"path": "/my-files"}, {"path": "/devices"})
    cli.lists("/my-files", folder("Documents"), file("notes.txt"))
    ui = Frontend(hass)

    step = await ui.start()
    step = await ui.waits_for(step, progress("awaiting_user"))
    assert step["description_placeholders"] == {"url": SIGN_IN_URL}

    cli.next_login().approved()
    step = await ui.waits_for(step, form("backup_folder"))
    assert folder_options(step) == ["/my-files", "/devices", "/my-files/Documents"]

    api.knows_user(EMAIL, times=2)
    cli.starts()
    cli.has(BACKUP_FOLDER)
    step = await ui.submit(step, {CONF_BACKUP_FOLDER: BACKUP_FOLDER})
    await hass.async_block_till_done()

    assert created(step)
    assert step["title"] == EMAIL
    [entry] = hass.config_entries.async_entries(DOMAIN)
    assert entry.data == {CONF_BACKUP_FOLDER: BACKUP_FOLDER}
    assert entry.state is ConfigEntryState.LOADED


@pytest.mark.usefixtures("api")
async def test_folders_that_cannot_be_listed_are_left_out_of_the_choices(hass: HomeAssistant, cli: CLI) -> None:
    cli.installed(BINARY)
    cli.starts()
    cli.opens_login(SIGN_IN_URL)
    cli.lists("/", {"path": "/my-files"})
    cli.listing_fails("/my-files", "Node not found")
    ui = Frontend(hass)

    step = await ui.waits_for(await ui.start(), progress("awaiting_user"))
    cli.next_login().approved()
    step = await ui.waits_for(step, form("backup_folder"))

    assert folder_options(step) == ["/my-files"]


async def test_a_refused_sign_in_ends_the_flow(hass: HomeAssistant, cli: CLI) -> None:
    cli.installed(BINARY)
    cli.starts()
    cli.opens_login(SIGN_IN_URL)
    ui = Frontend(hass)

    step = await ui.waits_for(await ui.start(), progress("awaiting_user"))
    cli.next_login().rejected("access denied")
    step = await ui.waits_for(step, aborted("failed_auth"))

    assert step["description_placeholders"] == {"error": "access denied"}


async def test_a_cli_that_cannot_run_ends_the_flow(hass: HomeAssistant, cli: CLI) -> None:
    cli.installed(BINARY)
    cli.fails_to_start("illegal instruction")
    ui = Frontend(hass)

    step = await ui.waits_for(await ui.start(), aborted("cli_failed"))

    assert step["description_placeholders"] == {"error": "illegal instruction"}


async def test_a_cli_that_cannot_be_downloaded_ends_the_flow(hass: HomeAssistant, cli: CLI, api: API) -> None:
    api.cli_download_fails(aiohttp.ClientConnectionError())
    ui = Frontend(hass)

    step = await ui.waits_for(await ui.start(), aborted("cli_failed"))

    assert step["description_placeholders"] == {"error": "Failed to download Proton Drive CLI"}
    assert not cli.binary.exists()


@pytest.mark.usefixtures("loaded")
async def test_only_one_account_can_be_added(hass: HomeAssistant) -> None:
    ui = Frontend(hass)

    step = await ui.start()

    assert aborted("already_configured")(step)


async def test_signing_in_again_keeps_the_backup_folder(
    hass: HomeAssistant, loaded: MockConfigEntry, cli: CLI, api: API
) -> None:
    cli.starts()
    cli.opens_login(SIGN_IN_URL)
    ui = Frontend(hass)
    loaded.async_start_reauth(hass)
    await hass.async_block_till_done()
    [flow] = hass.config_entries.flow.async_progress()

    step = await ui.waits_for(await ui.attach(flow["flow_id"]), progress("awaiting_user"))
    assert step["description_placeholders"] == {"url": SIGN_IN_URL}

    cli.starts()
    api.knows_user(EMAIL)
    cli.has(BACKUP_FOLDER)
    cli.next_login().approved()
    step = await ui.waits_for(step, aborted("reauth_successful"))
    await hass.async_block_till_done()

    assert loaded.state is ConfigEntryState.LOADED
    assert loaded.data == {CONF_BACKUP_FOLDER: BACKUP_FOLDER}


async def test_the_backup_folder_can_be_changed_without_signing_in_again(
    hass: HomeAssistant, loaded: MockConfigEntry, cli: CLI, api: API
) -> None:
    cli.starts()
    cli.lists("/", {"path": "/my-files"})
    cli.lists("/my-files", folder("HA Backups"), folder("Elsewhere"))
    cli.lists("/my-files/HA Backups")
    ui = Frontend(hass)

    step = await ui.waits_for(await ui.start(SOURCE_RECONFIGURE, entry_id=loaded.entry_id), form("backup_folder"))
    assert folder_options(step) == ["/my-files", "/my-files/HA Backups", "/my-files/Elsewhere"]

    cli.starts()
    api.knows_user(EMAIL)
    cli.lacks("/my-files/Elsewhere")
    cli.creates_folder("/my-files", "Elsewhere")
    step = await ui.submit(step, {CONF_BACKUP_FOLDER: "/my-files/Elsewhere"})
    await hass.async_block_till_done()

    assert aborted("reconfigure_successful")(step)
    assert loaded.data == {CONF_BACKUP_FOLDER: "/my-files/Elsewhere"}
    assert loaded.state is ConfigEntryState.LOADED

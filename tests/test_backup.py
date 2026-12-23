from __future__ import annotations

import io
import json
import re
from http import HTTPStatus
from typing import TYPE_CHECKING, Any

import aiohttp
import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import instance_id
from homeassistant.setup import async_setup_component

from . import backups
from .backups import BACKUP_ID, Files
from .cli_double import STALE_AGE_S, file
from .conftest import BACKUP_FOLDER, EMAIL

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from pytest_homeassistant_custom_component.typing import ClientSessionGenerator, WebSocketGenerator

    from .cli_double import CLI

AGENT_ID = "proton_drive.CLI"
ANY_DIRECTORY = re.compile(".+")


@pytest.fixture
def expected_lingering_timers() -> bool:
    return True


@pytest.fixture
async def ha_backups(hass: HomeAssistant, loaded: MockConfigEntry) -> MockConfigEntry:
    assert await async_setup_component(hass, "backup", {})
    await hass.async_block_till_done()
    return loaded


@pytest.fixture
async def stored(hass: HomeAssistant, ha_backups: MockConfigEntry) -> Files:
    del ha_backups
    return Files(await instance_id.async_get(hass))


async def upload(client: Any, content: bytes) -> aiohttp.ClientResponse:
    form = aiohttp.FormData()
    form.add_field("file", io.BytesIO(content), filename="backup.tar")
    return await client.post(f"/api/backup/upload?agent_id={AGENT_ID}", data=form)


async def listing(ws_client: WebSocketGenerator) -> dict[str, Any]:
    ws = await ws_client()
    await ws.send_json_auto_id({"type": "backup/info"})
    return (await ws.receive_json())["result"]


async def delete(ws_client: WebSocketGenerator, backup_id: str) -> dict[str, Any]:
    ws = await ws_client()
    await ws.send_json_auto_id({"type": "backup/delete", "backup_id": backup_id})
    return (await ws.receive_json())["result"]


async def agents(ws_client: WebSocketGenerator) -> list[dict[str, str]]:
    ws = await ws_client()
    await ws.send_json_auto_id({"type": "backup/agents/info"})
    return (await ws.receive_json())["result"]["agents"]


@pytest.mark.usefixtures("ha_backups")
async def test_proton_drive_is_offered_as_a_place_to_store_backups(hass_ws_client: WebSocketGenerator) -> None:
    assert {"agent_id": AGENT_ID, "name": EMAIL} in await agents(hass_ws_client)


async def test_proton_drive_stops_being_offered_when_the_account_is_unloaded(
    hass: HomeAssistant, ha_backups: MockConfigEntry, hass_ws_client: WebSocketGenerator
) -> None:
    assert await hass.config_entries.async_unload(ha_backups.entry_id)
    await hass.async_block_till_done()

    assert AGENT_ID not in [agent["agent_id"] for agent in await agents(hass_ws_client)]
    assert ha_backups.state is ConfigEntryState.NOT_LOADED


async def test_a_backup_is_stored_as_an_archive_and_its_metadata(
    hass_client: ClientSessionGenerator, stored: Files, cli: CLI
) -> None:
    content = backups.archive()
    metadata_upload = cli.receives(stored.metadata, BACKUP_FOLDER)
    archive_upload = cli.receives(stored.archive, BACKUP_FOLDER)

    response = await upload(await hass_client(), content)

    assert response.status == HTTPStatus.CREATED
    assert archive_upload.content == content
    assert json.loads(metadata_upload.content) == json.loads(stored.stored_metadata(len(content)))


async def test_stored_backups_are_listed_from_their_metadata(
    hass_ws_client: WebSocketGenerator, stored: Files, cli: CLI
) -> None:
    cli.lists(BACKUP_FOLDER, file(stored.metadata), file(stored.archive), file("holiday-photos.zip"))
    cli.serves(stored.path(stored.metadata), stored.stored_metadata(1234))

    result = await listing(hass_ws_client)

    assert result["agent_errors"] == {}
    [backup] = result["backups"]
    assert backup["backup_id"] == BACKUP_ID
    assert backup["name"] == backups.NAME
    assert backup["agents"] == {AGENT_ID: {"protected": False, "size": 1234}}


@pytest.mark.usefixtures("ha_backups")
async def test_the_listing_reports_the_agent_as_failing_when_proton_drive_cannot_be_read(
    hass_ws_client: WebSocketGenerator, cli: CLI
) -> None:
    cli.listing_fails(BACKUP_FOLDER, "network unreachable")

    result = await listing(hass_ws_client)

    assert result["backups"] == []
    assert list(result["agent_errors"]) == [AGENT_ID]


async def test_a_stored_backup_is_downloaded_whole(
    hass_client: ClientSessionGenerator, stored: Files, cli: CLI
) -> None:
    content = backups.archive()
    cli.lists(BACKUP_FOLDER, file(stored.metadata), file(stored.archive), times=2)
    cli.serves(stored.path(stored.metadata), stored.stored_metadata(len(content)))
    cli.serves(stored.path(stored.archive), content)

    response = await (await hass_client()).get(f"/api/backup/download/{BACKUP_ID}?agent_id={AGENT_ID}")

    assert response.status == HTTPStatus.OK
    assert await response.read() == content


async def test_a_backup_stored_in_chunks_is_downloaded_in_order(
    hass_client: ClientSessionGenerator, stored: Files, cli: CLI
) -> None:
    content = backups.archive()
    middle = len(content) // 2
    cli.lists(BACKUP_FOLDER, file(stored.metadata), file(stored.chunk(0)), file(stored.chunk(1)), times=2)
    cli.serves(stored.path(stored.metadata), stored.stored_metadata(len(content), chunks=2))
    cli.serves(stored.path(stored.chunk(0)), content[:middle])
    cli.serves(stored.path(stored.chunk(1)), content[middle:])

    response = await (await hass_client()).get(f"/api/backup/download/{BACKUP_ID}?agent_id={AGENT_ID}")

    assert response.status == HTTPStatus.OK
    assert await response.read() == content


async def test_backups_stored_by_an_older_version_are_listed(
    hass_ws_client: WebSocketGenerator, stored: Files, cli: CLI
) -> None:
    cli.lists(BACKUP_FOLDER, file(stored.metadata), file(stored.archive))
    cli.serves(stored.path(stored.metadata), json.dumps(backups.agent_backup(size=1234)).encode())

    [backup] = (await listing(hass_ws_client))["backups"]

    assert backup["backup_id"] == BACKUP_ID
    assert backup["agents"] == {AGENT_ID: {"protected": False, "size": 1234}}


@pytest.mark.xfail(strict=True, reason="legacy archive name is looked up with a stray '$' prefix")
async def test_backups_stored_by_an_older_version_are_downloaded(
    hass_client: ClientSessionGenerator, stored: Files, cli: CLI
) -> None:
    content = backups.archive()
    cli.lists(BACKUP_FOLDER, file(stored.metadata), file(stored.archive), times=2)
    cli.serves(stored.path(stored.metadata), json.dumps(backups.agent_backup(size=len(content))).encode())
    cli.serves(stored.path(stored.archive), content)

    response = await (await hass_client()).get(f"/api/backup/download/{BACKUP_ID}?agent_id={AGENT_ID}")

    assert response.status == HTTPStatus.OK
    assert await response.read() == content


@pytest.mark.usefixtures("stored")
async def test_a_backup_that_is_not_on_proton_drive_cannot_be_downloaded(
    hass_client: ClientSessionGenerator, cli: CLI
) -> None:
    cli.lists(BACKUP_FOLDER, file("holiday-photos.zip"))

    response = await (await hass_client()).get(f"/api/backup/download/{BACKUP_ID}?agent_id={AGENT_ID}")

    assert response.status == HTTPStatus.NOT_FOUND


async def test_deleting_a_backup_moves_its_archive_and_metadata_to_the_trash(
    hass_ws_client: WebSocketGenerator, stored: Files, cli: CLI
) -> None:
    cli.lists(BACKUP_FOLDER, file(stored.metadata), file(stored.archive), file("holiday-photos.zip"))
    cli.serves(stored.path(stored.metadata), stored.stored_metadata(1234))
    cli.has(stored.path(stored.metadata))
    cli.has(stored.path(stored.archive))
    cli.trashes(stored.path(stored.metadata), stored.path(stored.archive))

    result = await delete(hass_ws_client, BACKUP_ID)

    assert result["agent_errors"] == {}


async def test_deleting_a_backup_whose_metadata_is_gone_still_trashes_the_archive(
    hass_ws_client: WebSocketGenerator, stored: Files, cli: CLI
) -> None:
    cli.lists(BACKUP_FOLDER, file(stored.archive))
    cli.has(stored.path(stored.archive))
    cli.trashes(stored.path(stored.archive))

    result = await delete(hass_ws_client, BACKUP_ID)

    assert result["agent_errors"] == {}


async def test_a_failed_upload_trashes_and_deletes_what_was_already_uploaded(
    hass_client: ClientSessionGenerator, stored: Files, cli: CLI
) -> None:
    cli.receives(stored.metadata, BACKUP_FOLDER)
    cli.upload_fails(stored.archive, BACKUP_FOLDER, "quota exceeded")
    cli.has(stored.path(stored.metadata))
    cli.lacks(stored.path(stored.archive))
    cli.trashes(stored.path(stored.metadata))
    cli.deletes(f"/trash/{stored.metadata}")

    await upload(await hass_client(), backups.archive())


async def test_calls_run_in_parallel_while_the_session_is_fresh(
    hass_ws_client: WebSocketGenerator, stored: Files, cli: CLI
) -> None:
    await self_listing_of_three_backups(stored, cli)

    await listing(hass_ws_client)

    assert cli.max_in_flight == 3


async def test_calls_run_one_at_a_time_while_the_session_looks_stale(
    hass_ws_client: WebSocketGenerator, stored: Files, cli: CLI
) -> None:
    cli.signed_in(age_s=STALE_AGE_S)
    await self_listing_of_three_backups(stored, cli)

    await listing(hass_ws_client)

    assert cli.max_in_flight == 1


async def self_listing_of_three_backups(stored: Files, cli: CLI) -> None:
    cli.latency_s = 0.05
    ids = ["first111", "second22", "third333"]
    named = [
        Files(stored.instance, backup_id=i, name=n) for i, n in zip(ids, ["First", "Second", "Third"], strict=True)
    ]
    cli.lists(BACKUP_FOLDER, *(file(f.metadata) for f in named))
    for f in named:
        cli.serves(f.path(f.metadata), f.stored_metadata(1))

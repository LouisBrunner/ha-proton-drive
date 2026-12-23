"""The Home Assistant UI driving a config flow: it keeps asking for the current step until it gets what it wants."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import probatio
from homeassistant import config_entries
from homeassistant.helpers import config_validation as cv

from custom_components.proton_drive.const import DOMAIN

if TYPE_CHECKING:
    from collections.abc import Callable

    from homeassistant.core import HomeAssistant

type Step = dict[str, Any]

TIMEOUT_S = 30
POLL_INTERVAL_S = 0.05


def progress(action: str) -> Callable[[Step], bool]:
    return lambda step: step["type"] == "progress" and step["progress_action"] == action


def form(step_id: str) -> Callable[[Step], bool]:
    return lambda step: step["type"] == "form" and step["step_id"] == step_id


def aborted(reason: str) -> Callable[[Step], bool]:
    return lambda step: step["type"] == "abort" and step["reason"] == reason


def created(step: Step) -> bool:
    return step["type"] == "create_entry"


def fields(step: Step) -> list[dict[str, Any]]:
    return probatio.to_field_list(step["data_schema"], custom_serializer=cv.custom_serializer)


@dataclass
class Frontend:
    hass: HomeAssistant

    async def start(self, source: str = config_entries.SOURCE_USER, **context: str) -> Step:
        return await self.hass.config_entries.flow.async_init(DOMAIN, context={"source": source, **context})

    async def refresh(self, step: Step) -> Step:
        return await self.hass.config_entries.flow.async_configure(step["flow_id"])

    async def attach(self, flow_id: str) -> Step:
        return await self.hass.config_entries.flow.async_configure(flow_id)

    async def submit(self, step: Step, data: dict[str, Any]) -> Step:
        return await self.hass.config_entries.flow.async_configure(step["flow_id"], data)

    async def waits_for(self, step: Step, done: Callable[[Step], bool]) -> Step:
        async with asyncio.timeout(TIMEOUT_S):
            while not done(step):
                await asyncio.sleep(POLL_INTERVAL_S)
                await self.hass.async_block_till_done()
                step = await self.refresh(step)
        return step

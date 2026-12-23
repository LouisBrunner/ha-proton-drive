import json
import re
from dataclasses import dataclass, field
from http import HTTPStatus
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Self, cast

import aiohttp

from custom_components.proton_drive import cli as integration_cli
from custom_components.proton_drive.const import CLI_VERSION

from .double import Double

if TYPE_CHECKING:
    import pytest

CLI_URL = f"https://proton.me/download/drive/cli/{CLI_VERSION}/linux-PLATFORM/proton-drive"
CLI_DOWNLOAD = re.compile(
    rf"https://proton\.me/download/drive/cli/{re.escape(CLI_VERSION)}/linux-(arm64|x64)(-musl)?/proton-drive"
)
USERS = "https://mail.proton.me/api/core/v4/users"
USERS_HEADERS = {
    "Authorization": "Bearer fake-token",
    "Content-Type": "application/json",
    "x-pm-uid": "fake-uid",
    "x-pm-appversion": "external-drive-ha_proton_drive@0.1.0-beta+rc08",
}


class Content:
    def __init__(self, body: bytes) -> None:
        self._body = body

    async def iter_chunked(self, size: int) -> Any:
        for start in range(0, len(self._body), size):
            yield self._body[start : start + size]


@dataclass
class Response:
    body: bytes = b""
    status: int = HTTPStatus.OK
    headers: dict[str, str] = field(default_factory=dict)
    url: str = ""

    @property
    def content(self) -> Content:
        return Content(self.body)

    async def text(self) -> str:
        return self.body.decode()

    def raise_for_status(self) -> None:
        if self.status >= HTTPStatus.BAD_REQUEST:
            raise aiohttp.ClientResponseError(
                request_info=cast("Any", SimpleNamespace(real_url=self.url)), history=(), status=self.status
            )

    def __await__(self) -> Any:
        async def _self() -> Response:
            return self

        return _self().__await__()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None


class Session:
    def __init__(self, api: API) -> None:
        self._api = api

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    def get(self, url: str) -> Response:
        return self._api.call("get", CLI_URL if CLI_DOWNLOAD.fullmatch(url) else url)

    def request(self, method: str, url: str, **kwargs: Any) -> Response:
        return self._api.call("request", method, url, **kwargs)


class API:
    def __init__(self) -> None:
        self.session = Double(aiohttp.ClientSession)
        self.unexpected: list[str] = []

    @classmethod
    def install(cls, monkeypatch: pytest.MonkeyPatch) -> API:
        api = cls()
        namespace = SimpleNamespace(
            ClientSession=lambda *_args, **_kwargs: Session(api),
            **{name: getattr(aiohttp, name) for name in dir(aiohttp) if name != "ClientSession"},
        )
        monkeypatch.setattr(integration_cli, "aiohttp", namespace)
        return api

    def call(self, method: str, *args: Any, **kwargs: Any) -> Response:
        try:
            return getattr(self.session._, method)(*args, **kwargs)
        except AssertionError:
            self.unexpected.append(f"{method}{args}{kwargs}")
            raise

    def serves_cli(self, binary: bytes) -> None:
        self.session.expect(self.session._.get, CLI_URL).returns(Response(body=binary, url=CLI_URL))

    def cli_download_fails(self, error: Exception) -> None:
        self.session.expect(self.session._.get, CLI_URL).raises(error)

    def knows_user(self, email: str, *, times: int = 1) -> None:
        for _ in range(times):
            self._users().returns(Response(body=json.dumps({"User": {"Email": email}}).encode(), url=USERS))

    def rejects_user_lookup(self, status: int) -> None:
        self._users().returns(Response(body=b"{}", status=status, url=USERS))

    def user_lookup_fails(self, error: Exception) -> None:
        self._users().raises(error)

    def _users(self) -> Double.Returning[Response]:
        return self.session.expect(self.session._.request, "GET", USERS, headers=USERS_HEADERS)

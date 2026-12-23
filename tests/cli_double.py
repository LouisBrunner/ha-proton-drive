import asyncio
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, Any, cast

from .double import Double

if TYPE_CHECKING:
    import pytest

SESSION = {"session": {"uid": "fake-uid", "accessToken": "fake-token"}}
STALE_AGE_S = 25 * 3600


def folder(name: str) -> dict[str, Any]:
    return {"name": {"value": name}, "type": "folder"}


def file(name: str) -> dict[str, Any]:
    return {"name": {"value": name}, "type": "file"}


@dataclass(frozen=True)
class Output:
    stdout: str = ""
    stderr: str = ""
    code: int = 0
    content: bytes | None = None


@dataclass(frozen=True)
class Interactive:
    first_line: str


class Commands:
    def version(self) -> Output: ...

    def auth_login(self) -> Output | Interactive: ...

    def filesystem_list(self, path: str) -> Output: ...

    def filesystem_info(self, path: str) -> Output: ...

    def filesystem_create_folder(self, parent: str, name: str) -> Output: ...

    def filesystem_upload(self, name: str, folder: str) -> Output: ...

    def filesystem_download(self, path: str) -> Output: ...

    def filesystem_trash(self, *paths: str) -> Output: ...

    def filesystem_delete(self, *paths: str) -> Output: ...


class Process:
    def __init__(self, cli: CLI, output: Output | Interactive, download: tuple[Path, str] | None) -> None:
        self.returncode: int | None = None
        self.stdout = asyncio.StreamReader()
        self.stderr = asyncio.StreamReader()
        self._cli = cli
        self._output = output
        self._download = download
        self._done = asyncio.Event()
        if isinstance(output, Interactive):
            self.stdout.feed_data(f"{output.first_line}\n".encode())

    def finish(self, *, stdout: bytes = b"", stderr: bytes = b"", returncode: int = 0) -> None:
        if stdout:
            self.stdout.feed_data(stdout)
        if stderr:
            self.stderr.feed_data(stderr)
        self.stdout.feed_eof()
        self.stderr.feed_eof()
        self.returncode = returncode
        self._cli.in_flight -= 1
        self._done.set()

    async def communicate(self) -> tuple[bytes, bytes]:
        if isinstance(self._output, Output):
            await asyncio.sleep(self._cli.latency_s)
            if self._output.content is not None and self._download is not None:
                target, name = self._download
                target.mkdir(parents=True, exist_ok=True)
                (target / name).write_bytes(self._output.content)
            self.finish(
                stdout=self._output.stdout.encode(), stderr=self._output.stderr.encode(), returncode=self._output.code
            )
        await self._done.wait()
        return await self.stdout.read(), await self.stderr.read()

    async def wait(self) -> int | None:
        await self._done.wait()
        return self.returncode

    def kill(self) -> None:
        return None


@dataclass
class Login:
    process: Process
    session_path: Path

    def approved(self) -> None:
        self.session_path.parent.mkdir(parents=True, exist_ok=True)
        self.session_path.write_text(json.dumps(SESSION))
        self.process.finish()

    def rejected(self, reason: str) -> None:
        self.process.finish(stderr=reason.encode(), returncode=1)


class Upload:
    def __init__(self, cli: CLI, name: str) -> None:
        self._cli = cli
        self._name = name

    @property
    def content(self) -> bytes:
        return self._cli.uploaded[self._name]


@dataclass
class CLI:
    binary: Path
    xdg: Path
    monkeypatch: pytest.MonkeyPatch
    latency_s: float = 0
    environments: list[dict[str, str]] = field(default_factory=list)
    unexpected: list[str] = field(default_factory=list)
    uploaded: dict[str, bytes] = field(default_factory=dict)
    logins: list[Login] = field(default_factory=list)
    in_flight: int = 0
    max_in_flight: int = 0

    def __post_init__(self) -> None:
        self.commands = Double(Commands)
        self.monkeypatch.setattr(asyncio, "create_subprocess_exec", self._spawn)

    @property
    def session_path(self) -> Path:
        return self.xdg / "proton-drive-cli" / "auth-session.json"

    def signed_in(self, *, age_s: float = 0) -> None:
        self.session_path.parent.mkdir(parents=True, exist_ok=True)
        self.session_path.write_text(json.dumps(SESSION))
        written = time.time() - age_s
        os.utime(self.session_path, (written, written))

    def refresh_session(self) -> None:
        self.signed_in()

    def installed(self, content: bytes) -> None:
        self.binary.parent.mkdir(parents=True, exist_ok=True)
        self.binary.write_bytes(content)
        self.binary.chmod(0o755)

    def starts(self) -> None:
        self.commands.expect(self.commands._.version).returns(Output(stdout="0.5.0"))

    def fails_to_start(self, stderr: str) -> None:
        self.commands.expect(self.commands._.version).returns(Output(stderr=stderr, code=1))

    def opens_login(self, url: str) -> None:
        self.commands.expect(self.commands._.auth_login).returns(Interactive(json.dumps({"signInUrl": url})))

    def next_login(self) -> Login:
        return self.logins.pop(0)

    def lists(self, path: str, *entries: dict[str, Any], times: int = 1) -> None:
        for _ in range(times):
            self.commands.expect(self.commands._.filesystem_list, path).returns(
                Output(stdout=json.dumps(list(entries)))
            )

    def listing_fails(self, path: str, stderr: str) -> None:
        self.commands.expect(self.commands._.filesystem_list, path).returns(Output(stderr=stderr, code=1))

    def has(self, path: str, *, times: int = 1) -> None:
        for _ in range(times):
            self.commands.expect(self.commands._.filesystem_info, path).returns(
                Output(stdout=json.dumps({"path": path}))
            )

    def lacks(self, path: str) -> None:
        self.commands.expect(self.commands._.filesystem_info, path).returns(Output(stderr="Node not found", code=1))

    def rejects_session(self, path: str) -> None:
        self.commands.expect(self.commands._.filesystem_info, path).returns(
            Output(stderr="You need to login first", code=1)
        )

    def creates_folder(self, parent: str, name: str) -> None:
        self.commands.expect(self.commands._.filesystem_create_folder, parent, name).returns(Output())

    def serves(self, path: str, content: bytes, *, times: int = 1) -> None:
        for _ in range(times):
            self.commands.expect(self.commands._.filesystem_download, path).returns(Output(content=content))

    def receives(self, name: str, into: str) -> Upload:
        self.commands.expect(self.commands._.filesystem_upload, name, into).returns(Output())
        return Upload(self, name)

    def upload_fails(self, name: str, into: str, stderr: str) -> None:
        self.commands.expect(self.commands._.filesystem_upload, name, into).returns(Output(stderr=stderr, code=1))

    def trashes(self, *paths: str) -> None:
        self.commands.expect(self.commands._.filesystem_trash, *sorted(paths)).returns(Output())

    def deletes(self, *paths: str) -> None:
        self.commands.expect(self.commands._.filesystem_delete, *sorted(paths)).returns(Output())

    async def _spawn(self, path: str, *argv: str, env: dict[str, str], **_kwargs: Any) -> Process:
        assert path == str(self.binary)
        assert argv[-1] == "--json"
        self.environments.append(env)
        download = None
        match argv[:-1]:
            case ("version",):
                method, args = "version", ()
            case ("auth", "login"):
                method, args = "auth_login", ()
            case ("filesystem", "upload", local, into):
                self.uploaded[PurePath(local).name] = await asyncio.to_thread(Path(local).read_bytes)
                method, args = "filesystem_upload", (PurePath(local).name, into)
            case ("filesystem", "download", remote, into):
                download = (Path(into), PurePath(remote).name)
                method, args = "filesystem_download", (remote,)
            case ("filesystem", "trash" | "delete" as sub, *paths):
                method, args = f"filesystem_{sub}", tuple(sorted(paths))
            case ("filesystem", sub, *rest):
                method, args = f"filesystem_{sub.replace('-', '_')}", tuple(rest)
            case _:
                self.unexpected.append(" ".join(argv))
                msg = f"unknown CLI command: {argv}"
                raise AssertionError(msg)
        try:
            output = getattr(self.commands._, method)(*args)
        except AssertionError:
            self.unexpected.append(f"{method}{args}")
            raise
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        process = Process(self, cast("Output | Interactive", output), download)
        if isinstance(output, Interactive):
            self.logins.append(Login(process, self.session_path))
        return process

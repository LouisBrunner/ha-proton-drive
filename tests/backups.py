"""Home Assistant backups, and how the integration lays them out on Proton Drive."""

from __future__ import annotations

import io
import json
import tarfile
from dataclasses import dataclass

from .conftest import BACKUP_FOLDER

BACKUP_ID = "abc12345"
NAME = "Automatic backup"
DATE = "2026-10-18T03:00:00.000000+00:00"
HA_VERSION = "2026.10.2"


def archive(backup_id: str = BACKUP_ID, name: str = NAME, payload: bytes = b"x" * 300_000) -> bytes:
    manifest = json.dumps(
        {
            "date": DATE,
            "homeassistant": {"exclude_database": False, "version": HA_VERSION},
            "name": name,
            "protected": False,
            "slug": backup_id,
            "type": "partial",
            "version": 2,
        }
    ).encode()
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for filename, content in (("./backup.json", manifest), ("./payload.bin", payload)):
            info = tarfile.TarInfo(filename)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


def agent_backup(backup_id: str = BACKUP_ID, name: str = NAME, size: int = 0) -> dict:
    return {
        "addons": [],
        "backup_id": backup_id,
        "date": DATE,
        "database_included": True,
        "extra_metadata": {},
        "folders": [],
        "homeassistant_included": True,
        "homeassistant_version": HA_VERSION,
        "name": name,
        "protected": False,
        "size": size,
    }


@dataclass(frozen=True)
class Files:
    instance: str
    backup_id: str = BACKUP_ID
    name: str = NAME

    @property
    def base(self) -> str:
        return f"{self.name.replace(' ', '_')}_2026-10-18_03.00_00000000"

    @property
    def metadata(self) -> str:
        return f"{self.base}{self.backup_id}-{self.instance}.metadata.json"

    @property
    def archive(self) -> str:
        return f"{self.base}{self.backup_id}-{self.instance}.tar"

    def chunk(self, index: int) -> str:
        return f"{self.base}{self.backup_id}-{self.instance}.{index:02d}.tar.part"

    def path(self, name: str) -> str:
        return f"{BACKUP_FOLDER}/{name}"

    def stored_metadata(self, size: int, *, chunks: int = 1) -> bytes:
        return json.dumps(
            {
                "proton_drive_version": "1.0.0",
                "instance_id": self.instance,
                "backup_id": self.backup_id,
                "base_name": self.base,
                "metadata": agent_backup(self.backup_id, self.name, size),
                "chunks": chunks,
            }
        ).encode()

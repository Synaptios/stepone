"""Persistent local adventure saves shared across browser sessions."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from uuid import uuid4

import yaml

from inner_self_store import is_story_id
from turn_visibility import valid_gm_public


LOGGER = logging.getLogger(__name__)


class SaveNotFound(Exception):
    """The requested save does not exist."""


class SaveConflict(Exception):
    """The save was changed after the caller read it."""


class SaveUnavailable(Exception):
    """The save could not be read or written."""


def _timestamp() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def _has_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _valid_save(save: object, story_id: str) -> bool:
    if not isinstance(save, dict) or save.get("id") != story_id:
        return False
    revision = save.get("revision")
    character = save.get("character")
    messages = save.get("messages")
    contexts = save.get("contexts")
    if not (
        type(revision) is int and revision >= 1
        and isinstance(character, dict)
        and _has_text(character.get("name"))
        and _has_text(character.get("school_level"))
        and _has_text(save.get("school_name"))
        and isinstance(messages, list) and len(messages) % 2 == 0
        and isinstance(contexts, list) and len(contexts) == len(messages) // 2
        and all(context is None or isinstance(context, dict) for context in contexts)
    ):
        return False
    if any(
        not isinstance(message, dict)
        or message.get("role") != ("assistant" if index % 2 else "user")
        or not _has_text(message.get("content"))
        or ("gm_public" in message and not valid_gm_public(message))
        for index, message in enumerate(messages)
    ):
        return False
    try:
        for field in ("created_at", "updated_at"):
            if datetime.fromisoformat(save[field]).utcoffset() is None:
                return False
        json.dumps(save, allow_nan=False)
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
        return False
    return True


class WorldSaveStore:
    def __init__(self, directory: Path):
        self._directory = directory
        self._lock = Lock()

    async def create(self, character: dict, school_name: str) -> dict:
        return await asyncio.to_thread(self._create, character, school_name)

    async def list(self) -> list[dict]:
        return await asyncio.to_thread(self._list)

    async def load(self, story_id: str) -> dict:
        return await asyncio.to_thread(self._load, story_id)

    async def update(self, story_id: str, revision: int, messages: list[dict], contexts: list[dict | None]) -> dict:
        return await asyncio.to_thread(self._update, story_id, revision, messages, contexts)

    def _path(self, story_id: str) -> Path:
        if not is_story_id(story_id):
            raise SaveNotFound("Adventure save not found.")
        return self._directory / f"{story_id}.yaml"

    def _create(self, character: dict, school_name: str) -> dict:
        with self._lock:
            story_id = str(uuid4())
            now = _timestamp()
            save = {
                "id": story_id,
                "revision": 1,
                "character": character,
                "school_name": school_name,
                "messages": [],
                "contexts": [],
                "created_at": now,
                "updated_at": now,
            }
            self._write(self._path(story_id), save)
            return save

    def _list(self) -> list[dict]:
        with self._lock:
            try:
                files = list(self._directory.iterdir())
            except FileNotFoundError:
                return []
            except OSError:
                raise SaveUnavailable("Could not list adventure saves.") from None
            summaries = []
            for path in files:
                if path.suffix != ".yaml" or not is_story_id(path.stem):
                    continue
                try:
                    save = self._read(path)
                except SaveNotFound:
                    continue
                except SaveUnavailable:
                    LOGGER.warning("An unreadable adventure save was skipped.")
                    continue
                summaries.append({
                    "id": save["id"],
                    "character_name": save["character"]["name"],
                    "school_name": save["school_name"],
                    "school_level": save["character"]["school_level"],
                    "turn_count": len(save["messages"]) // 2,
                    "updated_at": save["updated_at"],
                })
        return sorted(summaries, key=lambda row: (datetime.fromisoformat(row["updated_at"]), row["id"]), reverse=True)

    def _load(self, story_id: str) -> dict:
        with self._lock:
            return self._read(self._path(story_id))

    def _update(self, story_id: str, revision: int, messages: list[dict], contexts: list[dict | None]) -> dict:
        with self._lock:
            path = self._path(story_id)
            save = self._read(path)
            if type(revision) is not int or revision != save["revision"]:
                raise SaveConflict("This adventure was saved in another tab. Resume it to load the latest version.")
            save.update(
                revision=revision + 1,
                messages=messages,
                contexts=contexts,
                updated_at=_timestamp(),
            )
            self._write(path, save)
            return save

    def _read(self, path: Path) -> dict:
        try:
            if path.is_symlink():
                raise SaveUnavailable("Could not read the adventure save.")
            with path.open(encoding="utf-8") as source:
                save = yaml.safe_load(source)
        except FileNotFoundError:
            raise SaveNotFound("Adventure save not found.") from None
        except (OSError, yaml.YAMLError, UnicodeError, ValueError, RecursionError):
            raise SaveUnavailable("Could not read the adventure save.") from None
        if not _valid_save(save, path.stem):
            raise SaveUnavailable("Could not read the adventure save.")
        return save

    def _write(self, path: Path, save: dict) -> None:
        if not _valid_save(save, path.stem):
            raise SaveUnavailable("Could not write the adventure save.")
        temporary_path = None
        try:
            self._directory.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(
                mode="w", dir=self._directory, encoding="utf-8", newline="\n", delete=False
            ) as destination:
                temporary_path = Path(destination.name)
                yaml.safe_dump(save, destination, allow_unicode=True, sort_keys=False)
                destination.flush()
                os.fsync(destination.fileno())
            temporary_path.replace(path)
        except (OSError, yaml.YAMLError, UnicodeError, ValueError, RecursionError):
            raise SaveUnavailable("Could not write the adventure save.") from None
        finally:
            if temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError:
                    LOGGER.warning("Could not remove an unused temporary adventure save.")

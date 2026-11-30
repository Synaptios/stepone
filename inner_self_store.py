import asyncio
import hashlib
import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from uuid import UUID

import yaml


TURN_KEY = re.compile(r"[a-f0-9]{64}")
CHARACTER_ID = re.compile(r"[a-zA-Z0-9_.-]{1,128}")
TURN_STATUSES = {"ready", "partial", "unavailable"}
SCENE_MEMORY_INTERVAL = 5


@dataclass(frozen=True)
class Brain:
    name: str
    thoughts: dict[str, str]
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class MemoryTurn:
    present: tuple[str, ...]
    updates: dict[str, Brain]
    status: str = "ready"
    scene_summary: str | None = None


@dataclass(frozen=True)
class SceneMemory:
    start_turn: int
    end_turn: int
    summary: str


@dataclass(frozen=True)
class ThoughtEntry:
    label: str
    text: str


@dataclass(frozen=True)
class ThoughtHistoryTurn:
    turn: int
    thoughts: tuple[ThoughtEntry, ...]


@dataclass(frozen=True)
class MemoryState:
    brains: dict[str, Brain]
    present: tuple[str, ...]
    status: str
    recorded: bool
    scene_memories: tuple[SceneMemory, ...] = ()
    turn_updates: dict[str, Brain] = field(default_factory=dict)
    thought_character_ids: tuple[str, ...] = ()
    thought_history: tuple[ThoughtHistoryTurn, ...] = ()


def is_story_id(value: object) -> bool:
    if not isinstance(value, str) or len(value) != 36:
        return False
    try:
        identifier = UUID(value)
    except ValueError:
        return False
    return identifier.version == 4 and str(identifier) == value


def turn_keys(messages: list[dict]) -> list[str]:
    digest = hashlib.sha256(b"stepone-inner-self-v1\x00")
    keys = []
    for index in range(0, len(messages) - 1, 2):
        for message in messages[index : index + 2]:
            content = message["content"].encode("utf-8", errors="surrogatepass")
            digest.update(len(content).to_bytes(8, byteorder="big"))
            digest.update(content)
            if "gm_public" in message:
                data = json.dumps(message["gm_public"], sort_keys=True).encode("ascii")
                digest.update(b"stepone-gm-public\x00")
                digest.update(len(data).to_bytes(8, byteorder="big"))
                digest.update(data)
            if "resolution" in message:
                data = json.dumps(message["resolution"], sort_keys=True).encode("ascii")
                digest.update(b"stepone-resolution\x00")
                digest.update(len(data).to_bytes(8, byteorder="big"))
                digest.update(data)
        keys.append(digest.hexdigest())
    return keys


def is_character_id(value: object) -> bool:
    return isinstance(value, str) and CHARACTER_ID.fullmatch(value) is not None


def _is_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _read_brain(record: object) -> Brain:
    if not isinstance(record, dict):
        raise ValueError("Invalid Inner Self brain.")
    name = record.get("name")
    aliases = record.get("aliases", [])
    thoughts = record.get("thoughts")
    if not (
        _is_text(name)
        and isinstance(aliases, list)
        and all(_is_text(alias) for alias in aliases)
        and isinstance(thoughts, dict)
        and all(_is_text(key) and _is_text(value) for key, value in thoughts.items())
    ):
        raise ValueError("Invalid Inner Self brain.")
    return Brain(name, thoughts, tuple(aliases))


def _read_turn(record: object) -> MemoryTurn:
    if not isinstance(record, dict):
        raise ValueError("Invalid Inner Self turn.")
    present = record.get("present")
    updates = record.get("updates")
    status = record.get("status")
    scene_summary = record.get("scene_summary")
    if not (
        isinstance(present, list)
        and all(is_character_id(character_id) for character_id in present)
        and len(set(present)) == len(present)
        and isinstance(updates, dict)
        and updates.keys() <= set(present)
        and isinstance(status, str)
        and status in TURN_STATUSES
        and (scene_summary is None or _is_text(scene_summary))
    ):
        raise ValueError("Invalid Inner Self turn.")
    return MemoryTurn(
        present=tuple(present),
        updates={character_id: _read_brain(brain) for character_id, brain in updates.items()},
        status=status,
        scene_summary=scene_summary,
    )


def _write_turn(turn: MemoryTurn) -> dict:
    record = {
        "present": list(turn.present),
        "updates": {
            character_id: {"name": brain.name, "aliases": list(brain.aliases), "thoughts": brain.thoughts}
            for character_id, brain in turn.updates.items()
        },
        "status": turn.status,
    }
    if turn.scene_summary is not None:
        record["scene_summary"] = turn.scene_summary
    return record


def _project(
    turns: dict[str, MemoryTurn], keys: list[str], character_id: str | None = None,
    *, resolve_profile_id: Callable[[str, set[str]], str] | None = None,
) -> MemoryState:
    active_turns = [(number, turns[key]) for number, key in enumerate(keys, start=1) if key in turns]
    profile_ids = {}
    if resolve_profile_id is not None:
        labels: dict[str, set[str]] = {}
        for _, turn in active_turns:
            for npc_id, brain in turn.updates.items():
                labels.setdefault(npc_id, set()).update((brain.name, *brain.aliases))
        profile_ids = {npc_id: resolve_profile_id(npc_id, names) for npc_id, names in labels.items()}

    selected_profile = profile_ids.get(character_id, character_id)
    brains: dict[str, Brain] = {}
    scene_memories = []
    thought_character_ids = set()
    thought_history = []
    previous: set[tuple[str, str]] = set()
    for number, turn in active_turns:
        snapshot: dict[tuple[str, str], None] | None = None
        for npc_id, brain in turn.updates.items():
            profile_id = profile_ids.get(npc_id, npc_id)
            if brain.thoughts:
                thought_character_ids.add(profile_id)
            if profile_id == selected_profile:
                if snapshot is None:
                    snapshot = {}
                snapshot.update(dict.fromkeys(brain.thoughts.items()))
        if snapshot is not None:
            changes = tuple(ThoughtEntry(label, text) for label, text in snapshot if (label, text) not in previous)
            if changes:
                thought_history.append(ThoughtHistoryTurn(number, changes))
            previous = set(snapshot)
        brains.update(turn.updates)
        if turn.scene_summary is not None and number % SCENE_MEMORY_INTERVAL == 0:
            scene_memories.append(SceneMemory(number - SCENE_MEMORY_INTERVAL + 1, number, turn.scene_summary))
    latest = turns.get(keys[-1]) if keys else None
    return MemoryState(
        brains=brains, present=latest.present if latest else (), status=latest.status if latest else "ready",
        recorded=latest is not None, scene_memories=tuple(scene_memories), turn_updates=latest.updates if latest else {},
        thought_character_ids=tuple(sorted(thought_character_ids)), thought_history=tuple(thought_history),
    )


class InnerSelfStore:
    def __init__(self, directory: Path, *, resolve_profile_id: Callable[[str, set[str]], str] | None = None):
        self._directory = directory
        self._resolve_profile_id = resolve_profile_id
        self._lock = Lock()

    async def load(
        self, story_id: str, messages: list[dict[str, str]], *, character_id: str | None = None,
    ) -> MemoryState:
        return await asyncio.to_thread(self._load, self._path(story_id), turn_keys(messages), character_id)

    async def save_turn(
        self, story_id: str, messages: list[dict[str, str]], turn: MemoryTurn
    ) -> MemoryState:
        if not messages or len(messages) % 2:
            raise ValueError("Save Inner Self only after a complete turn.")
        if turn.scene_summary is not None and (len(messages) // 2) % SCENE_MEMORY_INTERVAL:
            raise ValueError("Save a scene memory only after a complete block of turns.")
        return await asyncio.to_thread(self._save_turn, self._path(story_id), turn_keys(messages), turn)

    def _path(self, story_id: str) -> Path:
        if not is_story_id(story_id):
            raise ValueError("Invalid Inner Self story ID.")
        return self._directory / f"{story_id}.yaml"

    def _load(self, path: Path, keys: list[str], character_id: str | None) -> MemoryState:
        if not keys:
            return _project({}, keys)
        with self._lock:
            _, turns = self._read_file(path)
            return _project(turns, keys, character_id, resolve_profile_id=self._resolve_profile_id)

    def _save_turn(self, path: Path, keys: list[str], turn: MemoryTurn) -> MemoryState:
        _read_turn(_write_turn(turn))
        with self._lock:
            document, turns = self._read_file(path)
            key = keys[-1]
            previous = turns.get(key)
            if previous is not None:
                scene_summary = previous.scene_summary or turn.scene_summary
                if previous.status == "ready" or turn.status == "unavailable":
                    turn = replace(previous, scene_summary=scene_summary)
                elif document["version"] == 2:
                    # An observation-aware writer may have saved these thoughts with a separate basis.
                    turn = replace(
                        turn, present=tuple(dict.fromkeys((*previous.present, *turn.present))),
                        updates=turn.updates | previous.updates, scene_summary=scene_summary,
                    )
                else:
                    retained = {
                        character_id: previous.updates[character_id]
                        for character_id in turn.present
                        if character_id in previous.updates
                    }
                    turn = replace(turn, updates=retained | turn.updates, scene_summary=scene_summary)
                if previous == turn:
                    return _project(turns, keys, resolve_profile_id=self._resolve_profile_id)
            turns[key] = turn
            if document["version"] == 1:
                document = {"version": 1, "turns": {anchor: _write_turn(value) for anchor, value in turns.items()}}
            else:
                # Main only owns the shared fields. Pass through observation captures, scoped
                # thought bases, and any other extension data without interpreting them.
                previous_record = document["turns"].get(key, {})
                record = _write_turn(turn)
                record["updates"].update(previous_record.get("updates", {}))
                document["turns"][key] = {**previous_record, **record}
            self._write_file(path, document)
            return _project(turns, keys, resolve_profile_id=self._resolve_profile_id)

    def _read_file(self, path: Path) -> tuple[dict, dict[str, MemoryTurn]]:
        try:
            with path.open(encoding="utf-8") as source:
                document = yaml.safe_load(source)
        except FileNotFoundError:
            return {"version": 1, "turns": {}}, {}
        except (yaml.YAMLError, UnicodeError, RecursionError):
            raise ValueError("Invalid Inner Self YAML.") from None

        if not isinstance(document, dict) or type(document.get("version")) is not int or document["version"] not in (1, 2):
            raise ValueError("Invalid Inner Self file version.")
        turns = document.get("turns")
        if not isinstance(turns, dict) or any(
            not isinstance(key, str) or not TURN_KEY.fullmatch(key) for key in turns
        ):
            raise ValueError("Invalid Inner Self turn history.")
        return document, {key: _read_turn(record) for key, record in turns.items()}

    def _write_file(self, path: Path, document: dict) -> None:
        self._directory.mkdir(parents=True, exist_ok=True)
        temporary_path = None
        try:
            with NamedTemporaryFile(
                mode="w", dir=self._directory, encoding="utf-8", newline="\n", delete=False
            ) as destination:
                temporary_path = Path(destination.name)
                yaml.safe_dump(document, destination, allow_unicode=True, sort_keys=False)
                destination.flush()
                os.fsync(destination.fileno())
            temporary_path.replace(path)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

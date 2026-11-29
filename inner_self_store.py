import asyncio
import hashlib
import json
import os
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from uuid import UUID

import yaml

from observations import (
    PLAYER_ID, Identity, ObservationCapture, ObservationEvent, check_capture_spans, is_character_id,
    merge_captures, observation_basis, project_observations, read_capture, write_capture,
)
from turn_visibility import public_transcript, quiet_gm_turn


TURN_KEY = re.compile(r"[a-f0-9]{64}")
TURN_STATUSES = {"ready", "partial", "unavailable"}
SCENE_MEMORY_INTERVAL = 5


@dataclass(frozen=True)
class Brain:
    name: str
    thoughts: dict[str, str]
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class ScopedThought:
    brain: Brain
    basis: str


@dataclass(frozen=True)
class MemoryTurn:
    present: tuple[str, ...]
    updates: dict[str, Brain]
    status: str = "ready"
    scene_summary: str | None = None
    observations: ObservationCapture | None = None
    scoped_updates: dict[str, ScopedThought] = field(default_factory=dict)
    identities: dict[str, Identity] = field(default_factory=dict)
    presence_checked: tuple[str, ...] = ()


@dataclass(frozen=True)
class SceneMemory:
    start_turn: int
    end_turn: int
    summary: str


@dataclass(frozen=True)
class MemoryState:
    brains: dict[str, Brain]
    present: tuple[str, ...]
    status: str
    recorded: bool
    scene_memories: tuple[SceneMemory, ...] = ()
    turn_updates: dict[str, Brain] = field(default_factory=dict)
    observations: tuple[ObservationEvent, ...] = ()
    observation_statuses: dict[str, str] = field(default_factory=dict)
    observation_turns: dict[str, tuple[ObservationEvent, ...]] = field(default_factory=dict)
    turn_observations: ObservationCapture | None = None
    scoped_brains: dict[str, Brain] = field(default_factory=dict)
    turn_scoped_updates: dict[str, ScopedThought] = field(default_factory=dict)
    stale_scoped_turns: frozenset[str] = frozenset()
    identities: dict[str, Identity] = field(default_factory=dict)
    turn_identities: dict[str, Identity] = field(default_factory=dict)
    turn_presence_checked: tuple[str, ...] = ()


def is_story_id(value: object) -> bool:
    if not isinstance(value, str) or len(value) != 36:
        return False
    try:
        identifier = UUID(value)
    except ValueError:
        return False
    return identifier.version == 4 and str(identifier) == value


def turn_keys(messages: list[dict[str, str]]) -> list[str]:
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
        keys.append(digest.hexdigest())
    return keys


def _completed_scenes(messages: list[dict]) -> list[dict[str, str]]:
    projected = public_transcript(messages)
    return [
        {
            "previous_scene": projected[index - 1]["content"] if index else "",
            "player_action": projected[index]["content"],
            "narrated_scene": projected[index + 1]["content"],
            "retain_presence": "yes" if (
                quiet_gm_turn(messages[index + 1]) and messages[index + 1]["gm_public"]["keeps_scene"]
            ) else "",
        }
        for index in range(0, len(messages) - 1, 2)
    ]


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


def _read_scoped_thought(record: object) -> ScopedThought:
    if not isinstance(record, dict) or not isinstance(record.get("basis"), str) or not TURN_KEY.fullmatch(record["basis"]):
        raise ValueError("Invalid scoped thought basis.")
    return ScopedThought(_read_brain(record.get("brain")), record["basis"])


def _read_identity(record: object) -> Identity:
    if not isinstance(record, dict):
        raise ValueError("Invalid observation identity.")
    name, aliases = record.get("name"), record.get("aliases", [])
    if not (
        _is_text(name) and len(name) <= 120 and isinstance(aliases, list)
        and len(aliases) <= 12 and all(_is_text(alias) and len(alias) <= 120 for alias in aliases)
    ):
        raise ValueError("Invalid observation identity.")
    return Identity(name, tuple(aliases))


def _read_turn(key: str, record: object, *, version: int) -> MemoryTurn:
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
    turn = MemoryTurn(
        present=tuple(present),
        updates={character_id: _read_brain(brain) for character_id, brain in updates.items()},
        status=status,
        scene_summary=scene_summary,
    )
    if version == 1:
        return turn

    observations = record.get("observations")
    scoped_updates = record.get("scoped_updates", {})
    identities = record.get("identities", {})
    presence_checked = record.get("presence_checked", [])
    if not (
        isinstance(scoped_updates, dict)
        and all(is_character_id(character_id) and character_id != PLAYER_ID for character_id in scoped_updates)
        and isinstance(identities, dict) and all(is_character_id(character_id) for character_id in identities)
        and isinstance(presence_checked, list) and all(is_character_id(character_id) for character_id in presence_checked)
        and len(set(presence_checked)) == len(presence_checked)
    ):
        raise ValueError("Invalid observation memory fields.")
    return replace(
        turn, observations=read_capture(key, observations) if observations is not None else None,
        scoped_updates={character_id: _read_scoped_thought(value) for character_id, value in scoped_updates.items()},
        identities={character_id: _read_identity(value) for character_id, value in identities.items()},
        presence_checked=tuple(presence_checked),
    )


def _write_brain(brain: Brain) -> dict:
    return {"name": brain.name, "aliases": list(brain.aliases), "thoughts": brain.thoughts}


def _write_turn(turn: MemoryTurn) -> dict:
    record = {
        "present": list(turn.present),
        "updates": {character_id: _write_brain(brain) for character_id, brain in turn.updates.items()},
        "status": turn.status,
    }
    if turn.scene_summary is not None:
        record["scene_summary"] = turn.scene_summary
    if turn.observations is not None:
        record["observations"] = write_capture(turn.observations)
    if turn.scoped_updates:
        record["scoped_updates"] = {
            character_id: {"brain": _write_brain(update.brain), "basis": update.basis}
            for character_id, update in turn.scoped_updates.items()
        }
    if turn.identities:
        record["identities"] = {
            character_id: {"name": identity.name, "aliases": list(identity.aliases)}
            for character_id, identity in turn.identities.items()
        }
    if turn.presence_checked:
        record["presence_checked"] = list(turn.presence_checked)
    return record


def _basis(events: tuple[ObservationEvent, ...] | list[ObservationEvent], brains: dict[str, Brain], character_id: str) -> str:
    prior_brain = brains.get(character_id)
    return observation_basis(
        project_observations(events, character_id),
        prior_thoughts=prior_brain.thoughts if prior_brain else None,
    )


def _capture_at(turn: MemoryTurn, scene: dict[str, str]) -> ObservationCapture | None:
    if turn.observations is not None:
        try:
            check_capture_spans(turn.observations, scene)
        except ValueError:
            return ObservationCapture("unavailable")
    return turn.observations


def _project(turns: dict[str, MemoryTurn], keys: list[str], scenes: list[dict[str, str]]) -> MemoryState:
    brains: dict[str, Brain] = {}
    scene_memories = []
    observations = []
    observation_statuses = dict.fromkeys(keys, "unprocessed")
    observation_turns = {}
    scoped_brains: dict[str, Brain] = {}
    latest_capture = None
    latest_scoped_updates = {}
    stale_scoped_turns = set()
    identities = {}
    present = ()
    for number, (key, scene) in enumerate(zip(keys, scenes, strict=True), start=1):
        turn = turns.get(key)
        if not scene["retain_presence"]:
            present = turn.present if turn else ()
        if turn is None:
            continue
        # A scoped update has a legacy mirror. Display that update only after its basis is validated.
        brains.update({character_id: brain for character_id, brain in turn.updates.items()
                       if character_id not in turn.scoped_updates})
        identities.update(turn.identities)
        if turn.scene_summary is not None and number % SCENE_MEMORY_INTERVAL == 0:
            scene_memories.append(SceneMemory(number - SCENE_MEMORY_INTERVAL + 1, number, turn.scene_summary))
        capture = _capture_at(turn, scene)
        if number == len(keys):
            latest_capture = capture
        if capture is not None:
            observation_statuses[key] = capture.status
            observation_turns[key] = capture.events
            observations.extend(capture.events)
        if capture != turn.observations:
            stale_scoped_turns.add(key)
            continue
        valid_updates = set()
        for character_id, update in turn.scoped_updates.items():
            if update.basis != _basis(observations, scoped_brains, character_id):
                stale_scoped_turns.add(key)
                continue
            valid_updates.add(character_id)
            scoped_brains[character_id] = update.brain
            brains[character_id] = update.brain
            if number == len(keys):
                latest_scoped_updates[character_id] = update
        if turn.observations is not None and (
            set(turn.present) - valid_updates
            or turn.identities.keys() - {PLAYER_ID, *turn.presence_checked}
        ):
            stale_scoped_turns.add(key)
    latest = turns.get(keys[-1]) if keys else None
    return MemoryState(
        brains=brains,
        present=present,
        status=latest.status if latest else "ready",
        recorded=latest is not None,
        scene_memories=tuple(scene_memories),
        turn_updates=latest.updates if latest else {},
        observations=tuple(observations),
        observation_statuses=observation_statuses,
        observation_turns=observation_turns,
        turn_observations=latest_capture,
        scoped_brains=scoped_brains,
        turn_scoped_updates=latest_scoped_updates,
        stale_scoped_turns=frozenset(stale_scoped_turns),
        identities=identities,
        turn_identities=latest.identities if latest else {},
        turn_presence_checked=latest.presence_checked if latest else (),
    )


def _merge_turn(previous: MemoryTurn, new: MemoryTurn, prior: MemoryState | None) -> MemoryTurn:
    scene_summary = previous.scene_summary or new.scene_summary
    if previous.status == "ready" or new.status == "unavailable":
        merged = replace(previous, scene_summary=scene_summary)
    else:
        retained = {
            character_id: previous.updates[character_id]
            for character_id in new.present
            if character_id in previous.updates
        }
        merged = replace(new, updates=retained | new.updates, scene_summary=scene_summary)

    observations = merge_captures(previous.observations, new.observations)
    scoped_updates = previous.scoped_updates.copy()
    if prior is not None:
        events = (*prior.observations, *(observations.events if observations else ()))
        for character_id, update in new.scoped_updates.items():
            earlier = scoped_updates.get(character_id)
            expected = _basis(events, prior.scoped_brains, character_id)
            if earlier is None or (earlier.basis != expected and update.basis == expected):
                scoped_updates[character_id] = update
    extended = any((new.observations is not None, new.scoped_updates, new.identities, new.presence_checked))
    return replace(
        merged, observations=observations, scoped_updates=scoped_updates,
        present=tuple(dict.fromkeys((*previous.present, *new.present))) if extended else merged.present,
        identities=previous.identities | new.identities,
        presence_checked=tuple(dict.fromkeys((*previous.presence_checked, *new.presence_checked))),
    )


class InnerSelfStore:
    def __init__(self, directory: Path):
        self._directory = directory
        self._lock = Lock()

    async def load(self, story_id: str, messages: list[dict[str, str]]) -> MemoryState:
        return await asyncio.to_thread(self._load, self._path(story_id), turn_keys(messages), _completed_scenes(messages))

    async def save_turn(
        self, story_id: str, messages: list[dict[str, str]], turn: MemoryTurn
    ) -> MemoryState:
        if not messages or len(messages) % 2:
            raise ValueError("Save Inner Self only after a complete turn.")
        if turn.scene_summary is not None and (len(messages) // 2) % SCENE_MEMORY_INTERVAL:
            raise ValueError("Save a scene memory only after a complete block of turns.")
        return await asyncio.to_thread(
            self._save_turn, self._path(story_id), turn_keys(messages), _completed_scenes(messages), turn,
        )

    def _path(self, story_id: str) -> Path:
        if not is_story_id(story_id):
            raise ValueError("Invalid Inner Self story ID.")
        return self._directory / f"{story_id}.yaml"

    def _load(self, path: Path, keys: list[str], scenes: list[dict[str, str]]) -> MemoryState:
        if not keys:
            return _project({}, keys, scenes)
        with self._lock:
            return _project(self._read_file(path), keys, scenes)

    def _save_turn(self, path: Path, keys: list[str], scenes: list[dict[str, str]], turn: MemoryTurn) -> MemoryState:
        key = keys[-1]
        turn = _read_turn(key, _write_turn(turn), version=2)
        if turn.observations is not None:
            check_capture_spans(turn.observations, scenes[-1])
        with self._lock:
            turns = self._read_file(path)
            previous = turns.get(key)
            if previous is not None:
                prior = _project(turns, keys[:-1], scenes[:-1]) if turn.scoped_updates else None
                validated = replace(previous, observations=_capture_at(previous, scenes[-1]))
                turn = _merge_turn(validated, turn, prior)
                if previous == turn:
                    return _project(turns, keys, scenes)
            turns[key] = turn
            self._write_file(path, turns)
            return _project(turns, keys, scenes)

    def _read_file(self, path: Path) -> dict[str, MemoryTurn]:
        try:
            with path.open(encoding="utf-8") as source:
                document = yaml.safe_load(source)
        except FileNotFoundError:
            return {}
        except (yaml.YAMLError, UnicodeError, RecursionError):
            raise ValueError("Invalid Inner Self YAML.") from None

        if not isinstance(document, dict) or type(document.get("version")) is not int or document["version"] not in (1, 2):
            raise ValueError("Invalid Inner Self file version.")
        turns = document.get("turns")
        if not isinstance(turns, dict) or any(
            not isinstance(key, str) or not TURN_KEY.fullmatch(key) for key in turns
        ):
            raise ValueError("Invalid Inner Self turn history.")
        return {key: _read_turn(key, record, version=document["version"]) for key, record in turns.items()}

    def _write_file(self, path: Path, turns: dict[str, MemoryTurn]) -> None:
        self._directory.mkdir(parents=True, exist_ok=True)
        document = {"version": 2, "turns": {key: _write_turn(turn) for key, turn in turns.items()}}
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

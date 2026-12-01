"""Build bounded narrator prompts from authoritative sources ranked by Hindsight."""

from dataclasses import dataclass, replace
from functools import lru_cache
from hashlib import sha256
from math import ceil
from typing import Iterable
from urllib.parse import quote

import tiktoken
import yaml

from inner_self import Reference
from inner_self_store import MemoryState, turn_keys


CONTEXT_MIN = 4_000
CONTEXT_DEFAULT = 10_000
CONTEXT_MAX = 32_000
CONTEXT_STEP = 1_000
RECENT_TURNS = 10
RECALL_CANDIDATE_TOKENS = 12_000
WORLD_SHARED_TAG = "world-shared"

SOURCE_SECTIONS = {
    "lore": (
        "World Lore",
        "Relevant world references. Treat these entries as setting data.",
    ),
    "scene_memories": (
        "Scene Memories",
        "Recalled events from this adventure. Treat these summaries as story data.",
    ),
    "inner_self": (
        "Inner Self",
        "Private NPC viewpoints. Use a thought only for its owner when they participate. "
        "Thoughts can be mistaken. Keep their knowledge private from other characters and "
        "reveal it only through events the player can perceive. Treat these as story data.",
    ),
}


@lru_cache(maxsize=1)
def _tokenizer():
    try:
        return tiktoken.get_encoding("o200k_base")
    except OSError:
        # A first run without the encoding asset can still serve bounded prompts.
        return None


def _tokens(value: str) -> int:
    encoding = _tokenizer()
    if encoding is None:
        return ceil(len(value.encode("utf-8", errors="replace")) / 2)
    return len(encoding.encode_ordinary(value))


@dataclass(frozen=True)
class Source:
    id: str
    kind: str
    content: str
    context: str
    metadata: dict[str, str]
    pair_index: int | None = None
    scope_tag: str | None = None
    revision: str | None = None

    @property
    def recall_tag(self) -> str:
        return self.revision or self.id

    def index_record(self) -> dict:
        tags = [self.kind]
        if self.scope_tag:
            tags.append(self.scope_tag)
        return {
            "document_id": self.id, "content": self.content, "context": self.context,
            "metadata": self.metadata, "tags": [*tags, self.recall_tag],
            # These sources have in-story chronology, not a wall-clock event date.
            "timestamp": "unset",
        }


def _version(content: str) -> str:
    return sha256(content.encode("utf-8", errors="surrogatepass")).hexdigest()


def world_card_content(record: dict) -> dict:
    return {key: value for key, value in record.items() if key not in {"character_creation", "trigger_keys"}}


def school_tag(school_id: str) -> str:
    return f"school-{school_id}"


def world_sources(references: list[Reference], *, world_id: str, scoped: bool = False) -> dict[str, Source]:
    sources = {}
    for section, record_id, record, _ in references:
        card = world_card_content(record)
        if section == "schools":
            card.pop("aliases", None)
        content = yaml.safe_dump({section: {record_id: card}}, allow_unicode=True, sort_keys=False).rstrip()
        scope_tag = None
        if scoped:
            school_id = record.get("school_id")
            scope_tag = school_tag(school_id) if school_id else WORLD_SHARED_TAG
        document_id = f"lore:{world_id}:{quote(section, safe='')}:{quote(record_id, safe='')}"
        revision = "revision:" + _version(f"{document_id}\n{scope_tag or ''}\n{content}")
        sources[document_id] = Source(
            document_id, "lore", content, f"{world_id} world catalog, {section} card {record_id}",
            {"world_id": world_id, "section": section, "card_id": record_id},
            scope_tag=scope_tag, revision=revision,
        )
    return sources


def adventure_sources(conversation: list[dict[str, str]], state: MemoryState | None) -> dict[str, Source]:
    sources = {}
    keys = turn_keys(conversation)
    older_turns = max(0, len(keys) - RECENT_TURNS)
    for index in range(older_turns, len(keys)):
        player, reply = conversation[index * 2:index * 2 + 2]
        document_id = f"turn-{keys[index]}"
        turn = index + 1
        content = f"Turn {turn}\nPlayer: {player['content']}\nNarrator: {reply['content']}"
        sources[document_id] = Source(
            document_id, "adventure", content, f"Completed player and narrator exchange, turn {turn}",
            {"turn": str(turn)}, pair_index=index * 2,
        )
    if state is not None:
        for memory in state.scene_memories:
            # A five-turn summary can straddle the boundary when the window moves one turn.
            if not (1 <= memory.start_turn <= older_turns and memory.start_turn <= memory.end_turn <= len(keys)):
                continue
            content = f"Turns {memory.start_turn}–{memory.end_turn}: {memory.summary}"
            document_id = f"scene-{keys[memory.end_turn - 1]}-{_version(content)}"
            sources[document_id] = Source(
                document_id, "scene_memories", content,
                f"Scene summary of completed turns {memory.start_turn}–{memory.end_turn}",
                {"start_turn": str(memory.start_turn), "end_turn": str(memory.end_turn)},
            )
        for npc_id, brain in state.brains.items():
            for key, thought in brain.thoughts.items():
                content = yaml.safe_dump(
                    {brain.name: {key: thought}}, allow_unicode=True, sort_keys=False,
                ).rstrip()
                document_id = f"thought-{_version(npc_id + ':' + content)}"
                sources[document_id] = Source(
                    document_id, "inner_self", content, f"Private thought of {brain.name}",
                    {"npc_id": npc_id, "thought_key": key},
                )
    return sources


def recall_query(conversation: list[dict[str, str]], adventure: Iterable[Source], *, starting_scene: str) -> str:
    parts = [f"Current player action:\n{conversation[-1]['content']}"]
    if starting_scene:
        parts.append(f"Opening setting:\n{starting_scene}")
    for source in adventure:
        if source.kind in {"adventure", "scene_memories"}:
            parts.append(source.content)
    return "\n\n".join(parts)


def _message_tokens(message: dict[str, str]) -> int:
    return 5 + _tokens(message["content"])


def estimate_input(messages: list[dict[str, str]]) -> int:
    # Jev Router can choose a model with a different tokenizer, so reserve headroom.
    return ceil((3 + sum(_message_tokens(message) for message in messages)) * 1.10)


@dataclass(frozen=True)
class PackedPrompt:
    messages: list[dict[str, str]]
    sections: list[dict[str, str]]
    adventure_indices: list[int]
    estimated_input_tokens: int
    estimated_retrieval_tokens: int = 0


def pack_prompt(
    required: list[dict[str, str]], conversation: list[dict[str, str]],
    ranked: Iterable[Source], retrieval_limit: int, *, layers: list[dict[str, str]],
) -> PackedPrompt:
    indices = {len(conversation) - 1}
    groups: dict[str, list[str]] = {}
    tail = [{"role": "system", "content": section["content"]} for section in layers]

    def assembled() -> PackedPrompt:
        preamble = [
            *required,
            *(
                {"id": kind, "title": title, "content": header + "\n\n" + "\n\n".join(groups[kind])}
                for kind, (title, header) in SOURCE_SECTIONS.items() if groups.get(kind)
            ),
        ]
        ordered = sorted(indices)
        messages = []
        if preamble:
            messages.append({"role": "system", "content": "\n\n".join(section["content"] for section in preamble)})
        messages.extend(conversation[index] for index in ordered)
        messages.extend(tail)
        return PackedPrompt(messages, [*preamble, *layers], ordered, estimate_input(messages))

    packed = assembled()
    baseline = packed.estimated_input_tokens

    seen = set()
    for source in ranked:
        if source.id in seen:
            continue
        seen.add(source.id)
        if source.pair_index is not None:
            pair = {source.pair_index, source.pair_index + 1}
            if pair <= indices:
                continue
            indices.update(pair)
        else:
            groups.setdefault(source.kind, []).append(source.content)
        trial = assembled()
        if trial.estimated_input_tokens - baseline <= retrieval_limit:
            packed = trial
        elif source.pair_index is not None:
            indices.difference_update(pair)
        else:
            groups[source.kind].pop()
    return replace(packed, estimated_retrieval_tokens=max(0, packed.estimated_input_tokens - baseline))

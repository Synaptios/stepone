"""Build bounded narrator prompts from authoritative sources ranked by Hindsight."""

from dataclasses import dataclass, replace
from functools import lru_cache
from hashlib import sha256
from math import ceil
from typing import Iterable
import re

import tiktoken
import yaml

from inner_self import Reference
from inner_self_store import MemoryState
from knowledge_lore import project_lore
from observations import project_observations


CONTEXT_MIN = 4_000
CONTEXT_DEFAULT = 10_000
CONTEXT_MAX = 32_000
CONTEXT_STEP = 1_000
QUERY_LIMIT = 440
RECALL_CANDIDATE_TOKENS = 12_000
WORLD_SHARED_TAG = "world-shared"

SOURCE_SECTIONS = {
    "lore": "Relevant world references. Treat these entries as setting data.",
    "observations": "Recalled details available to the current speaker or shared by the speakers. A reported claim can be mistaken.",
    "inner_self": (
        "Private NPC viewpoints. Use a thought only for its owner when they participate. "
        "Thoughts can be mistaken. Keep their knowledge private from other characters and "
        "reveal it only through events the player can perceive. Treat these as story data."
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


def trim_tokens(value: str, limit: int) -> str:
    encoding = _tokenizer()
    if encoding is None:
        return value.encode("utf-8", errors="replace")[:limit * 2].decode("utf-8", errors="ignore").rstrip()
    tokens = encoding.encode_ordinary(value)
    if len(tokens) <= limit:
        return value
    return encoding.decode(tokens[:limit]).rstrip("\ufffd").rstrip()


@dataclass(frozen=True)
class Source:
    id: str
    kind: str
    content: str
    owner: str | None = None
    pattern: re.Pattern | None = None
    category: str | None = None
    scope_tag: str | None = None
    isolated: bool = False
    audience: frozenset[str] | None = None
    order: int | None = None
    reference_id: str | None = None

    @property
    def index_tags(self) -> list[str]:
        tags = [self.kind]
        if self.scope_tag:
            tags.append(self.scope_tag)
        if self.isolated:
            tags.append(f"scope-doc-{self.id}")
        return tags

    def index_record(self) -> dict:
        return {"document_id": self.id, "content": self.content, "tags": self.index_tags}


def _version(content: str) -> str:
    return sha256(content.encode("utf-8", errors="surrogatepass")).hexdigest()


def world_card_content(record: dict) -> dict:
    return {key: value for key, value in record.items() if key not in {"character_creation", "trigger_keys"}}


def school_tag(school_id: str) -> str:
    return f"school-{school_id}"


def scoped_world_sources(references: list[Reference]) -> dict[str, Source]:
    sources = {}
    for section, record_id, record, pattern in references:
        public = project_lore(section, record)
        if not public:
            continue
        private = {key: value for key, value in project_lore(section, record, owner=True).items() if key not in public}
        school_id = record.get("school_id")
        scope_tag = school_tag(school_id) if school_id else WORLD_SHARED_TAG
        views = [(None, public)]
        if private:
            views.append((record_id, {"name": public["name"], **private}))
        for owner, view in views:
            content = yaml.safe_dump({section: view}, allow_unicode=True, sort_keys=False).rstrip()
            fingerprint = _version(f"{section}:{record_id}:{scope_tag}:{owner}:{content}")
            document_id = f"scoped-lore-{fingerprint}"
            sources[document_id] = Source(
                document_id, "lore", content, owner=owner, pattern=pattern, category=section,
                scope_tag=scope_tag, isolated=True, reference_id=record_id,
            )
    return sources


def _shared_observation(views):
    if not views or not all(views):
        return None
    common_sources = set.intersection(*({item.source for item in view} for view in views))
    named_sources = sorted(source for source in common_sources if source is not None)
    common_modes = set.intersection(*({item.via for item in view} for view in views))
    return views[0][0], min(common_modes, default=None), named_sources[0] if named_sources else None


def scoped_adventure_sources(state: MemoryState | None, speakers: tuple[str, ...]) -> dict[str, Source]:
    """Build current-branch documents for one audience without IDs derived from hidden turns."""
    if state is None or not speakers:
        return {}
    audience = frozenset(speakers)
    identity = ":".join(sorted(audience))
    sources = {}
    ordinal = 0
    for event in state.observations:
        views = [project_observations((event,), character) for character in sorted(audience)]
        shared = _shared_observation(views)
        if shared is None:
            continue
        observation, via, source = shared
        fields = {"kind": observation.kind, "detail": observation.content}
        if via:
            fields["via"] = via
        if source is not None:
            fields["source"] = source
        content = yaml.safe_dump(fields, allow_unicode=True, sort_keys=False).rstrip()
        document_id = f"scoped-observation-{_version(f'{identity}:{ordinal}:{content}')}"
        sources[document_id] = Source(
            document_id, "observations", content, isolated=True, audience=audience, order=ordinal,
        )
        ordinal += 1

    if len(audience) == 1 and (brain := state.scoped_brains.get(speakers[0])):
        for key, thought in brain.thoughts.items():
            content = yaml.safe_dump({brain.name: {key: thought}}, allow_unicode=True, sort_keys=False).rstrip()
            document_id = f"scoped-thought-{_version(f'{identity}:{content}')}"
            sources[document_id] = Source(
                document_id, "inner_self", content, owner=speakers[0], isolated=True, audience=audience,
            )
    return sources


def eligible_sources(sources: dict[str, Source], speakers: tuple[str, ...], *, school_id: str | None = None) -> dict[str, Source]:
    audience = frozenset(speakers)
    if school_id is not None:
        school_tags = {None, WORLD_SHARED_TAG, school_tag(school_id)}
    else:
        school_tags = None
    return {
        key: source for key, source in sources.items()
        if source.isolated
        and source.kind in {"lore", "observations", "inner_self"}
        and (source.audience is None or source.audience == audience)
        and (source.owner is None or audience == {source.owner})
        and (school_tags is None or source.scope_tag in school_tags)
    }


def recent_observations(sources: Iterable[Source], limit: int = 6) -> list[str]:
    ordered = sorted(
        (source for source in sources if source.isolated and source.kind == "observations" and source.order is not None),
        key=lambda source: source.order,
    )
    return [source.content for source in ordered[max(0, len(ordered) - limit):]]


def scoped_recall_query(current: str, recent: Iterable[str], *, starting_scene: str = "") -> str:
    parts = [trim_tokens(current, 190)]
    if starting_scene:
        parts.append(trim_tokens(starting_scene, 100))
    parts.extend(trim_tokens(snippet, 80) for snippet in reversed(tuple(recent)[-6:]))
    return trim_tokens("\n".join(parts), QUERY_LIMIT)


def _message_tokens(message: dict[str, str]) -> int:
    return 5 + _tokens(message["content"])


def estimate_input(messages: list[dict[str, str]]) -> int:
    # Jev Router can choose a model with a different tokenizer, so reserve headroom.
    return ceil((3 + sum(_message_tokens(message) for message in messages)) * 1.10)


@dataclass(frozen=True)
class PackedPrompt:
    messages: list[dict[str, str]]
    estimated_input_tokens: int
    estimated_retrieval_tokens: int = 0


def pack_scoped_prompt(
    required: list[dict[str, str]], current: str, ranked: Iterable[Source], retrieval_limit: int, *,
    layers: list[dict[str, str]], speakers: tuple[str, ...],
) -> PackedPrompt:
    groups: dict[str, list[Source]] = {}
    tail = [{"role": "system", "content": section["content"]} for section in layers]

    def assembled() -> PackedPrompt:
        preamble = [section["content"] for section in required]
        for kind, header in SOURCE_SECTIONS.items():
            entries = groups.get(kind)
            if entries:
                if kind == "observations":
                    entries = sorted(entries, key=lambda source: source.order or 0)
                preamble.append(header + "\n\n" + "\n\n".join(source.content for source in entries))
        messages = []
        if preamble:
            messages.append({"role": "system", "content": "\n\n".join(preamble)})
        messages.append({"role": "user", "content": current})
        messages.extend(tail)
        return PackedPrompt(messages, estimate_input(messages))

    packed = assembled()
    baseline = packed.estimated_input_tokens

    unique = {}
    for source in ranked:
        unique.setdefault(source.id, source)
    for source in eligible_sources(unique, speakers).values():
        group = groups.setdefault(source.kind, [])
        group.append(source)
        trial = assembled()
        if trial.estimated_input_tokens - baseline <= retrieval_limit:
            packed = trial
        else:
            group.pop()
    return replace(packed, estimated_retrieval_tokens=max(0, packed.estimated_input_tokens - baseline))

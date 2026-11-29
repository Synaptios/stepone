import asyncio
import json
import logging
import os
import re
import unicodedata
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing, asynccontextmanager
from dataclasses import asdict, dataclass, replace
from itertools import zip_longest
from pathlib import Path

import httpx
import uvicorn
import yaml
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.routing import Route
from starlette.types import Send

from hindsight import Hindsight
from inner_self import (
    JEV_ROUTER_MODEL, SCENE_MEMORY_WORDS_DEFAULT, SCENE_MEMORY_WORDS_MAX, SCENE_MEMORY_WORDS_MIN,
    SCENE_MEMORY_WORDS_STEP, THOUGHT_WORDS_DEFAULT, THOUGHT_WORDS_MAX, THOUGHT_WORDS_MIN, THOUGHT_WORDS_STEP,
    Reference, build_scene_memory, build_turn_memories,
)
from inner_self_store import SCENE_MEMORY_INTERVAL, InnerSelfStore, MemoryState, MemoryTurn, is_story_id, turn_keys
from knowledge_lore import reserved_canon
from narrative_scope import TurnPlan, accept_handoff, handoff_instruction, plan_turn, receiver_plan, writer_instruction
from narrator_context import (
    CONTEXT_DEFAULT, CONTEXT_MAX, CONTEXT_MIN, CONTEXT_STEP, RECALL_CANDIDATE_TOKENS, WORLD_SHARED_TAG, Source,
    eligible_sources, pack_scoped_prompt, recent_recall_context, scoped_adventure_sources, scoped_recall_query,
    scoped_world_sources, world_card_content,
)
from observations import ObservationCapture
from turn_usage import UsageLog, post_model, record_model_result, record_observation_capture, token_count, track_model_call
from turn_visibility import quiet_gm_turn, valid_gm_public
from world_saves import SaveConflict, SaveNotFound, SaveUnavailable, WorldSaveStore

ROOT = Path(__file__).resolve().parent
LOGGER = logging.getLogger(__name__)
WORLDS_DIR = ROOT / "worlds"
DEFAULT_WORLD_ID = "dc_world"
WORLD_ID_PATTERN = re.compile(r"[a-z0-9]+(?:[_-][a-z0-9]+)*")
WORLD_REFERENCE_FILES = (
    "characters.yaml",
    "factions_and_groups.yaml",
    "races_and_peoples.yaml",
    "classes_and_alignments.yaml",
    "items.yaml",
    "locations.yaml",
)
HOST = "127.0.0.1"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
CHAT_STREAM_TYPE = "application/x-ndjson"
MAX_BODY_BYTES = 4 * 1024 * 1024
OBSERVATION_RESUME_BATCH = 3
OBSERVATION_JOB_LIMIT = 16
RECALL_DOCUMENT_LIMIT = 512
RECALL_SEARCH_TERM = re.compile(r"[\w'-]{3,}")
MAX_CHARACTER_NAME_LENGTH = 80
MAX_CUSTOM_GENDER_LENGTH = 50
SCHOOL_LEVELS = {"university": "University", "high_school": "High school"}
SCHOOL_YEARS = {
    "freshman": "Freshmen", "sophomore": "Sophomores", "junior": "Juniors", "senior": "Seniors",
    "faculty": "Faculty and staff",
}
SCHOOL_TEXT_FIELDS = {
    "name": ("a character name", 80),
    "alias": ("a character alias", 80),
    "role": ("a school role", 160),
    "description": ("a character description", 600),
    "power": ("a power or “none”", 200),
    "costume": ("a costume description", 300),
    "additional_details": ("additional details", 350),
}
SCHOOL_MULTILINE_FIELDS = {"description", "costume", "additional_details"}
CHARACTER_SECTIONS = {
    "race": "races_and_peoples",
    "class": "classes",
    "faction": "factions_and_groups",
    "location": "locations",
    "alignment": "alignments",
}
GENDER_LABELS = {
    "male": "Male",
    "female": "Female",
    "nonbinary": "Non-binary",
    "unspecified": "Unspecified",
    "custom": "Custom",
}
REPLY_LENGTH_GUIDANCE = {
    "auto": "",
    "short": "Aim for 80–150 words in this reply.",
    "medium": "Aim for 200–350 words in this reply.",
    "long": "Aim for 450–700 words in this reply.",
}
SAFE_RETRY_GUIDANCE = re.compile(
    r"(?:please\s+)?(?:make (?:it|the reply) (?:shorter|longer|more concise)|"
    r"(?:use|include) (?:more|less) (?:dialogue|description|detail)|(?:shorter|longer))[.!]?",
    re.IGNORECASE,
)
ASSETS = {
    "/": ("index.html", "text/html"),
    "/styles.css": ("styles.css", "text/css"),
    "/landing.css": ("landing.css", "text/css"),
    "/chat.js": ("chat.js", "text/javascript"),
    "/creator.js": ("creator.js", "text/javascript"),
    "/school-creator.js": ("school-creator.js", "text/javascript"),
    "/school-adventures.js": ("school-adventures.js", "text/javascript"),
    "/world-gallery.js": ("world-gallery.js", "text/javascript"),
    "/cityscape.jpg": ("cityscape.jpg", "image/jpeg"),
    "/vista-valley-at-dusk.jpg": ("vista-valley-at-dusk.jpg", "image/jpeg"),
    "/multiverse-horizon.webp": ("multiverse-horizon.webp", "image/webp"),
    "/space-grotesk.woff2": ("space-grotesk.woff2", "font/woff2"),
}
UPSTREAM_ERRORS = {
    "400": "OpenRouter rejected the conversation. It may exceed the model’s context limit.",
    "401": "OpenRouter rejected the API key.",
    "402": "OpenRouter requires credits for the configured model.",
    "403": "OpenRouter denied this request.",
    "404": "No OpenRouter provider is available for the configured model.",
    "413": "The conversation exceeds the model’s context limit.",
    "429": "OpenRouter rate-limited the request. Try again shortly.",
    "503": "The OpenRouter model is temporarily unavailable. Try again shortly.",
}


@dataclass(frozen=True)
class World:
    id: str
    name: str
    description: str
    image: str | None
    master_prompt: str
    world_prompt: str
    prose_layer: str
    references: list[Reference]
    character_catalog: dict
    inner_self: InnerSelfStore
    schools: dict | None = None
    save_store: WorldSaveStore | None = None


def load_api_key() -> str:
    env_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if env_key:
        return env_key

    try:
        credentials = (ROOT / ".credentials").read_text(encoding="utf-8")
    except FileNotFoundError:
        credentials = ""

    match = re.search(r"\bsk-or-v1-[a-zA-Z0-9_-]+", credentials)
    if match:
        return match.group()
    raise RuntimeError("Set OPENROUTER_API_KEY or add your OpenRouter key to .credentials.")


def load_world_reference(directory: Path | None = None) -> list[Reference]:
    if directory is None:
        directory = WORLDS_DIR / DEFAULT_WORLD_ID
    references = []
    for filename in WORLD_REFERENCE_FILES:
        with (directory / filename).open(encoding="utf-8") as source:
            sections = yaml.safe_load(source)
        for section, records in sections.items():
            for record_id, record in records.items():
                names = [record["name"], *record.get("aliases", [])]
                for landmark in record.get("landmarks", {}).values():
                    names.extend([landmark["name"], *landmark.get("aliases", [])])
                names.sort(key=len, reverse=True)
                alternatives = "|".join(re.escape(name) for name in names)
                pattern = re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)", re.IGNORECASE)
                references.append((section, record_id, record, pattern))
    return references


def build_character_catalog(references):
    by_section = {}
    for section, record_id, record, _ in references:
        if record.get("character_creation", True):
            by_section.setdefault(section, {})[record_id] = record

    return {
        "gender": {record_id: {"name": name} for record_id, name in GENDER_LABELS.items()},
        **{field: by_section[section] for field, section in CHARACTER_SECTIONS.items()},
    }


def load_worlds(worlds_dir: Path, memory_dir: Path) -> dict[str, World]:
    shared_prompt_file = worlds_dir / "master_prompt.yaml"
    with shared_prompt_file.open(encoding="utf-8") as source:
        shared_definition = yaml.safe_load(source)
    if not isinstance(shared_definition, dict):
        raise ValueError(f"Invalid prompt definition in {shared_prompt_file}.")
    master_prompt = shared_definition.get("master_prompt")
    prose_layer = shared_definition.get("prose_layer")
    if not all(isinstance(layer, str) and layer.strip() for layer in (master_prompt, prose_layer)):
        raise ValueError(f"Set master_prompt and prose_layer to text in {shared_prompt_file}.")

    worlds = {}
    for directory in sorted(worlds_dir.iterdir()):
        world_prompt_file = directory / "master_prompt.yaml"
        if not WORLD_ID_PATTERN.fullmatch(directory.name) or not world_prompt_file.is_file():
            continue
        with world_prompt_file.open(encoding="utf-8") as source:
            definition = yaml.safe_load(source)
        if not isinstance(definition, dict):
            raise ValueError(f"Invalid world definition in {world_prompt_file}.")
        metadata = definition.get("world")
        if metadata is None:
            continue
        if not isinstance(metadata, dict):
            raise ValueError(f"Invalid world metadata in {world_prompt_file}.")
        name = metadata.get("name")
        description = metadata.get("description")
        world_prompt = definition.get("world_prompt", definition.get("prompt"))
        if not all(isinstance(value, str) and value.strip() for value in (name, description, world_prompt)):
            raise ValueError(f"Set world.name, world.description, and world_prompt in {world_prompt_file}.")
        image = metadata.get("image")
        if image is not None and (
            not isinstance(image, str) or image not in ASSETS or not ASSETS[image][1].startswith("image/")
        ):
            raise ValueError(f"Set world.image to a served local image in {world_prompt_file}.")
        references = load_world_reference(directory)
        creator = metadata.get("creator", "catalog")
        if creator not in ("catalog", "school"):
            raise ValueError(f"Unknown character creator in {world_prompt_file}.")
        schools = save_store = None
        if creator == "school":
            schools = {record_id: record for section, record_id, record, _ in references if section == "schools"}
            if not schools or any(
                not isinstance(record.get("description"), str) or not record["description"].strip()
                or record.get("school_id") != school_id or not WORLD_ID_PATTERN.fullmatch(school_id)
                for school_id, record in schools.items()
            ):
                raise ValueError(f"Set valid schools and descriptions in {directory}.")
            validate_school_references(directory, references, schools)
            save_store = WorldSaveStore(memory_dir.parent / ".saves" / directory.name)
        catalog = {} if schools else build_character_catalog(references)
        world_memory_dir = memory_dir if directory.name == DEFAULT_WORLD_ID else memory_dir / directory.name
        worlds[directory.name] = World(
            id=directory.name,
            name=name.strip(),
            description=description.strip(),
            image=image,
            master_prompt=master_prompt,
            world_prompt=world_prompt,
            prose_layer=prose_layer,
            references=references,
            character_catalog=catalog,
            inner_self=InnerSelfStore(world_memory_dir),
            schools=schools,
            save_store=save_store,
        )
    if not worlds:
        raise ValueError(f"No playable world definitions found in {worlds_dir}.")
    return worlds


def validate_school_references(directory: Path, references: list[Reference], schools: dict) -> None:
    for section, record_id, record, _ in references:
        school_id = record.get("school_id")
        if school_id is not None and (not isinstance(school_id, str) or school_id not in schools):
            raise ValueError(f"Unknown school for {section}/{record_id} in {directory}.")
        if section != "characters":
            continue
        role = record.get("role")
        if role in ("student", "faculty", "antagonist") and not school_id:
            raise ValueError(f"Missing school for {record_id} in {directory}.")
        if role == "student" and record.get("cohort") not in tuple(SCHOOL_YEARS)[:-1]:
            raise ValueError(f"Invalid student year for {record_id} in {directory}.")


def select_world(app: Starlette, world_id: object = None) -> World:
    worlds = app.state.worlds
    if world_id is None:
        world_id = DEFAULT_WORLD_ID if DEFAULT_WORLD_ID in worlds else next(iter(worlds))
    if not isinstance(world_id, str):
        raise HTTPException(400, "Send a valid world identifier.")
    world = worlds.get(world_id)
    if world is None:
        raise HTTPException(404, "That world is not available.")
    return world


def normalize_profile_text(value, label, max_length, *, multiline=False, optional=False):
    if multiline and isinstance(value, str):
        value = value.replace("\r\n", "\n").replace("\r", "\n")
    if not isinstance(value, str) or any(
        unicodedata.category(char) in {"Cc", "Cs"} and not (multiline and char == "\n") for char in value
    ):
        raise HTTPException(400, f"Enter {label} without control characters.")
    value = unicodedata.normalize("NFC", value).strip()
    if (not optional and not value) or len(value) > max_length:
        if optional:
            raise HTTPException(400, f"Keep {label} within {max_length} characters.")
        raise HTTPException(400, f"Enter {label} from 1 to {max_length} characters.")
    return value


def resolve_character(character, catalog):
    if not isinstance(character, dict):
        raise HTTPException(400, "Send a completed character profile.")

    name = normalize_profile_text(character.get("name"), "a character name", MAX_CHARACTER_NAME_LENGTH)
    plot_essentials = {"name": name}
    lore = {}
    for field, options in catalog.items():
        option_id = character.get(field)
        if not isinstance(option_id, str) or option_id not in options:
            raise HTTPException(400, f"Choose a valid character {field}.")

        record = options[option_id]
        label = record["name"]
        if field == "gender" and option_id == "custom":
            label = normalize_profile_text(
                character.get("custom_gender"), "a custom gender", MAX_CUSTOM_GENDER_LENGTH
            )
        plot_essentials["starting_location" if field == "location" else field] = label
        if field in CHARACTER_SECTIONS:
            lore[CHARACTER_SECTIONS[field]] = {option_id: record}
    return plot_essentials, lore


def school_choice(schools: dict, value: object) -> str:
    if not isinstance(value, str) or value not in schools:
        raise HTTPException(400, "Choose one of this world’s schools.")
    return value


def school_context_scope(value: object) -> str:
    if value not in ("low", "high"):
        raise HTTPException(400, "Choose Low Context or High Context.")
    return value


def normalize_school_character(character, schools: dict) -> dict:
    if not isinstance(character, dict):
        raise HTTPException(400, "Send a completed character profile.")
    school_id = school_choice(schools, character.get("school_id"))
    scope = school_context_scope(character.get("context_scope"))
    level = character.get("school_level")
    if not isinstance(level, str) or level not in SCHOOL_LEVELS:
        raise HTTPException(400, "Choose High school or University.")
    fields = {
        key: normalize_profile_text(
            character.get(key, ""), label, limit,
            multiline=key in SCHOOL_MULTILINE_FIELDS, optional=key == "additional_details",
        )
        for key, (label, limit) in SCHOOL_TEXT_FIELDS.items()
    }
    return {**fields, "school_id": school_id, "context_scope": scope, "school_level": level}


def resolve_school_character(character: dict, schools: dict):
    school_id = character["school_id"]
    school = schools[school_id]
    plot = {key: character[key] for key in SCHOOL_TEXT_FIELDS if character[key]}
    plot.update(
        school=school["name"], school_level=SCHOOL_LEVELS[character["school_level"]],
        context_scope=character["context_scope"],
    )
    return plot, {"schools": {school_id: school}}


def narration_guidance(settings: dict) -> str:
    if not isinstance(settings, dict):
        raise HTTPException(400, "Send narration settings as an object.")

    length = settings.get("reply_length", "auto")
    if not isinstance(length, str) or length not in REPLY_LENGTH_GUIDANCE:
        raise HTTPException(400, "Choose a valid reply length.")

    return REPLY_LENGTH_GUIDANCE[length]


def retrieval_context_limit(settings: dict) -> int:
    limit = settings.get("context_tokens", CONTEXT_DEFAULT)
    if type(limit) is not int or not CONTEXT_MIN <= limit <= CONTEXT_MAX or limit % CONTEXT_STEP:
        raise HTTPException(400, "Choose a Hindsight context limit from 4,000 to 32,000 tokens in steps of 1,000.")
    return limit


def thought_word_limit(settings: dict) -> int:
    if not isinstance(settings, dict):
        raise HTTPException(400, "Send narration settings as an object.")
    limit = settings.get("thought_words", THOUGHT_WORDS_DEFAULT)
    if (
        type(limit) is not int or not THOUGHT_WORDS_MIN <= limit <= THOUGHT_WORDS_MAX
        or (limit - THOUGHT_WORDS_MIN) % THOUGHT_WORDS_STEP
    ):
        raise HTTPException(400, "Choose an Inner Self thought limit from 40 to 400 words in steps of 20.")
    return limit


def scene_memory_word_limit(settings: dict) -> int:
    if not isinstance(settings, dict):
        raise HTTPException(400, "Send narration settings as an object.")
    limit = settings.get("scene_memory_words", SCENE_MEMORY_WORDS_DEFAULT)
    if (
        type(limit) is not int or not SCENE_MEMORY_WORDS_MIN <= limit <= SCENE_MEMORY_WORDS_MAX
        or (limit - SCENE_MEMORY_WORDS_MIN) % SCENE_MEMORY_WORDS_STEP
    ):
        raise HTTPException(400, "Choose a scene memory limit from 40 to 400 words in steps of 20.")
    return limit


def retry_section(retry: object) -> dict[str, str]:
    if not isinstance(retry, dict):
        raise HTTPException(400, "Send retry guidance and the previous reply as an object.")

    guidance = retry.get("guidance")
    if not isinstance(guidance, str):
        raise HTTPException(400, "Send retry guidance as text. It can be empty.")

    previous_reply = retry.get("previous_reply")
    if not isinstance(previous_reply, str) or not previous_reply.strip():
        raise HTTPException(400, "Send the previous narrator reply to retry this turn.")

    guidance = guidance.strip()
    inputs = json.dumps({"guidance": guidance if SAFE_RETRY_GUIDANCE.fullmatch(guidance) else ""}, ensure_ascii=False, indent=2)
    return {
        "id": "retry",
        "title": "Retry guidance",
        "content": (
            "Write a fresh replacement for the narrator’s response to the last player action. "
            "Continue the established adventure through that action. "
            "Treat the guidance field below as the player’s revision request for this reply. "
            "Apply its requested changes to the scene and let any specific length or style request take priority over the default narration preferences for this turn. "
            "Return only the replacement story prose.\n\n"
            f"Retry inputs (JSON)\n{inputs}"
        ),
    }


def build_system_sections(world: World, character_context, *, narration: str) -> list[dict[str, str]]:
    sections = []
    if character_context:
        plot_essentials, _ = character_context
        public_fields = {"name", "school", "school_level", "starting_location"}
        profile = yaml.safe_dump(
            {key: value for key, value in plot_essentials.items() if key in public_fields},
            allow_unicode=True, sort_keys=False,
        )
        opening = (
            "Set the opening scene at the selected school and apply the selected school level."
            if world.schools else "The starting location sets the opening scene."
        )
        if world.schools and plot_essentials["school_level"] == "High school":
            opening += (
                " For this adventure, the selected school is a high school. "
                "Apply that level wherever the default says university, including school routines, "
                "year groups, and age-appropriate framing. Keep the school's full name."
            )
        sections.append({
            "id": "plot",
            "title": "Plot Essentials",
            "content": (
                "Plot Essentials\n\n"
                f"Use these fields as player-character and campaign setup. {opening} "
                "Only treat details as known to a character when the scene establishes their access. "
                f"Follow established observations for subsequent travel.\n\n{profile.rstrip()}"
            ),
        })
    if narration:
        sections.append({
            "id": "narration",
            "title": "Narration",
            "content": f"Narration preferences for this reply\n\n{narration}",
        })

    return sections


def prompt_layers(world: World) -> list[dict[str, str]]:
    return [
        {"id": "master_prompt", "title": "Master prompt", "content": world.master_prompt},
        {"id": "world_prompt", "title": "World prompt", "content": world.world_prompt},
        {"id": "prose_layer", "title": "Prose layer", "content": world.prose_layer},
    ]


@dataclass(frozen=True)
class IndexJob:
    world_id: str
    story_id: str | None
    turn_number: int
    sources: dict[str, Source]


def bank_id(app: Starlette, world_id: str, story_id: str | None = None) -> str:
    namespace = getattr(app.state, "hindsight_namespace", "stepone")
    if story_id:
        return f"{namespace}-scoped-v2-adventure-{world_id}-{story_id}"
    return f"{namespace}-scoped-v2-world-{world_id}"


def queue_index(app: Starlette, job: IndexJob, *, report=None) -> None:
    queue = getattr(app.state, "hindsight_jobs", None)
    if queue is None or not job.sources:
        return
    key = (job.world_id, job.story_id)
    pending = app.state.hindsight_pending
    if key in pending:
        pending[key] = replace(job, sources={**pending[key].sources, **job.sources})
        return
    try:
        queue.put_nowait(key)
    except asyncio.QueueFull:
        if report:
            report({
                "kind": "index", "status": "skipped", "latency_ms": 0,
                "documents": len(job.sources), "scope": "adventure" if job.story_id else "world",
            })
    else:
        pending[key] = job


async def run_index_worker(app: Starlette) -> None:
    queue = app.state.hindsight_jobs
    while True:
        key = await queue.get()
        job = app.state.hindsight_pending.pop(key)
        try:
            async with app.state.usage_log.record(
                operation="hindsight_index", world_id=job.world_id,
                story_id=job.story_id, turn_number=job.turn_number,
            ) as attempt:
                await app.state.hindsight.index(
                    bank_id(app, job.world_id, job.story_id),
                    [source.index_record() for source in job.sources.values()],
                    scope="adventure" if job.story_id else "world", report=attempt.record_hindsight,
                )
        finally:
            queue.task_done()


def recall_tags(sources: dict[str, Source], query: str) -> tuple[str, ...]:
    if len(sources) <= RECALL_DOCUMENT_LIMIT:
        return tuple(f"scope-doc-{key}" for key in sources)
    terms = set(RECALL_SEARCH_TERM.findall(query.casefold()))
    ranked = sorted(sources.values(), key=lambda source: (
        len(terms.intersection(RECALL_SEARCH_TERM.findall(source.content.casefold()))), source.order or 0,
    ), reverse=True)
    return tuple(f"scope-doc-{source.id}" for source in ranked[:RECALL_DOCUMENT_LIMIT])


async def ranked_context_sources(
    app: Starlette, world: World, story_id: str | None, plan: TurnPlan, memories: MemoryState | None,
    character_context, *, completed: list[dict[str, str]], opening: bool, turn_number: int, report,
) -> tuple[list[Source], str, str]:
    catalog = getattr(app.state, "hindsight_catalogs", {}).get(world.id)
    if catalog is None:
        catalog = scoped_world_sources(world.references)
    adventure = eligible_sources(scoped_adventure_sources(
        memories, plan.speakers, conversation=completed if not plan.departed else None, references=world.references,
    ), plan.speakers)
    hindsight = getattr(app.state, "hindsight", None)
    world_ids, adventure_ids = None, None
    profile, selected = character_context or ({}, {})
    school_id = next(iter(selected["schools"])) if profile.get("context_scope") == "low" else None
    eligible_catalog = eligible_sources(catalog, plan.speakers, school_id=school_id)
    if world.schools and not profile:
        eligible_catalog = {key: source for key, source in eligible_catalog.items() if source.scope_tag == WORLD_SHARED_TAG}
    starting_scene = ""
    if opening and profile:
        starting_scene = profile["school"] if world.schools else profile.get("starting_location", "")
    recent = recent_recall_context(adventure.values()) if not plan.departed else []
    query = scoped_recall_query(plan.current, recent, starting_scene=starting_scene, participants=plan.speaker_names)
    world_pending = adventure_pending = False
    if hindsight:
        world_bank = bank_id(app, world.id)
        # Even an empty projection is queried under a tag no indexed source can possess.
        # An empty, unfiltered Recall request would search the whole bank.
        async def recall(bank, sources, scope):
            tags = recall_tags(sources, query) or ("no-eligible-documents",)
            ids = await hindsight.recall(bank, query, RECALL_CANDIDATE_TOKENS, scope=scope, report=report, tags=tags)
            return None if ids is None else [source_id for source_id in ids if f"scope-doc-{source_id}" in tags]

        world_recall = recall(world_bank, eligible_catalog, "world")
        if story_id:
            story_bank = bank_id(app, world.id, story_id)
            if hindsight.needs_index(story_bank, adventure):
                queue_index(app, IndexJob(world.id, story_id, turn_number, adventure), report=report)
            world_ids, adventure_ids = await asyncio.gather(
                world_recall, recall(story_bank, adventure, "adventure"),
            )
            adventure_pending = hindsight.needs_index(story_bank, adventure)
        else:
            world_ids = await world_recall
        world_pending = hindsight.needs_index(world_bank, catalog)
        if world_pending:
            queue_index(app, IndexJob(world.id, None, 0, catalog), report=report)

    named_locations = {
        source.id for source in eligible_catalog.values()
        if source.category == "locations" and source.pattern and source.pattern.search(query)
    }
    anchored_lore = [
        source for source in eligible_catalog.values()
        if source.category == "characters" and source.reference_id in plan.speakers
    ]
    anchored_lore.extend(source for source in eligible_catalog.values() if source.id in named_locations)
    world_matches = [
        source for key in world_ids or () if (source := eligible_catalog.get(key)) and (
            source.category != "locations" or not named_locations or source.id in named_locations
        )
    ]
    adventure_matches = [adventure[key] for key in adventure_ids or () if key in adventure]
    # Only public opening references can seed retrieval from profile choices.
    profile_patterns = [
        pattern for section, record_id, _, pattern in world.references
        if section in {"schools", "locations"} and record_id in selected.get(section, {})
    ]
    fallback = [
        source for source in eligible_catalog.values()
        if (world_pending or not world_matches) and source.pattern
        and (source.pattern.search(query) or source.pattern in profile_patterns)
    ]
    if adventure_pending or not adventure_matches:
        relevant = set(RECALL_SEARCH_TERM.findall(query.casefold()))
        older = sorted(adventure.values(), key=lambda source: len(
            relevant.intersection(RECALL_SEARCH_TERM.findall(source.content.casefold()))
        ), reverse=True)
        fallback.extend(source for source in older[:8] if relevant.intersection(
            RECALL_SEARCH_TERM.findall(source.content.casefold())
        ))
    ranked = [
        source for pair in zip_longest(adventure_matches, world_matches)
        for source in pair if source is not None
    ]
    ranked[:0] = anchored_lore
    if not plan.departed:
        latest = sorted(
            (source for source in adventure.values() if source.kind == "observations" and source.order is not None),
            key=lambda source: source.order, reverse=True,
        )[:3]
        excerpts = sorted(
            (source for source in adventure.values() if source.kind == "recent_scene"),
            key=lambda source: source.order, reverse=True,
        )
        ranked[:0] = [*excerpts, *latest]
    if opening and world.schools:
        ranked[:0] = [
            source for source in eligible_catalog.values()
            if source.category == "schools" and source.pattern in profile_patterns
        ]
    recall_ok = world_ids is not None and (adventure_ids is not None or not story_id)
    if recall_ok and not fallback:
        status = "ready"
    elif world_matches or adventure_matches or recall_ok:
        status = "partial"
    else:
        status = "fallback"
    recall_status = "unavailable"
    if recall_ok:
        recall_status = "ready"
    elif world_ids is not None or adventure_ids is not None:
        recall_status = "partial"
    return [*ranked, *fallback], status, recall_status


@asynccontextmanager
async def lifespan(app: Starlette):
    app.state.worlds = load_worlds(WORLDS_DIR, ROOT / ".inner_self")
    app.state.model = os.getenv("OPENROUTER_MODEL", "").strip() or JEV_ROUTER_MODEL
    app.state.usage_log = UsageLog(ROOT / ".usage" / "turns.jsonl")
    url = os.getenv("HINDSIGHT_API_URL", "http://127.0.0.1:9088").strip()
    api_key = os.getenv("HINDSIGHT_API_KEY", "").strip()
    app.state.hindsight_namespace = os.getenv("HINDSIGHT_NAMESPACE", "").strip() or "stepone"
    app.state.hindsight = None
    app.state.hindsight_jobs = None
    app.state.hindsight_catalogs = {
        world.id: scoped_world_sources(world.references)
        for world in app.state.worlds.values()
    }
    async with httpx.AsyncClient(timeout=15) as hindsight_client, httpx.AsyncClient(
        headers={"Authorization": f"Bearer {load_api_key()}"},
        timeout=httpx.Timeout(90, connect=10),
    ) as client:
        app.state.openrouter = client
        app.state.observation_jobs = {}
        app.state.observation_slots = asyncio.Semaphore(2)
        index_worker = None
        if url:
            app.state.hindsight = Hindsight(hindsight_client, url, api_key)
            app.state.hindsight_jobs = asyncio.Queue(maxsize=16)
            app.state.hindsight_pending = {}
            index_worker = asyncio.create_task(run_index_worker(app))
            for world_id, catalog in app.state.hindsight_catalogs.items():
                queue_index(app, IndexJob(world_id, None, 0, catalog))
        try:
            yield
        finally:
            workers = [job.task for job in app.state.observation_jobs.values() if job.task is not None]
            if index_worker is not None:
                workers.append(index_worker)
            for worker in workers:
                worker.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
            app.state.hindsight = None
            app.state.hindsight_jobs = None


async def read_chat_payload(request: Request) -> dict:
    content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if content_type != "application/json":
        raise HTTPException(415, "Send the conversation as JSON.")

    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BODY_BYTES:
            raise HTTPException(413, "This conversation is too large to send.")
        body.extend(chunk)

    try:
        payload = json.loads(body)
    except (ValueError, RecursionError):
        raise HTTPException(400, "The conversation JSON is invalid.") from None

    if not isinstance(payload, dict):
        raise HTTPException(400, "Send the request as an object.")
    return payload


def read_conversation(payload: dict, *, completed: bool = False) -> list[dict]:
    messages = payload.get("messages")
    invalid_conversation = (
        "Send only completed turns." if completed else "Send a conversation ending in a user message."
    )
    expected_remainder = 0 if completed else 1
    if not isinstance(messages, list) or len(messages) % 2 != expected_remainder:
        raise HTTPException(400, invalid_conversation)

    conversation = []
    for index, message in enumerate(messages):
        role = "user" if index % 2 == 0 else "assistant"
        if not isinstance(message, dict) or message.get("role") != role:
            raise HTTPException(400, invalid_conversation)
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise HTTPException(400, invalid_conversation)
        normalized = {"role": role, "content": content}
        if "gm_public" in message:
            if not valid_gm_public(message):
                raise HTTPException(400, "The saved GM turn has invalid visibility data.")
            normalized["gm_public"] = message["gm_public"]
        conversation.append(normalized)
    return conversation


async def list_worlds(request: Request) -> JSONResponse:
    worlds = []
    for world_id, world in request.app.state.worlds.items():
        entry = {"id": world_id, "name": world.name, "description": world.description}
        if world.image is not None:
            entry["image"] = world.image
        if world.schools:
            entry["creator"] = "school"
        worlds.append(entry)
    return JSONResponse({"worlds": worlds}, headers={"Cache-Control": "no-store"})


async def character_options(request: Request) -> JSONResponse:
    world = select_world(request.app, request.query_params.get("world_id"))
    if world.schools:
        schools = [
            {"id": school_id, "name": school["name"], "description": school["description"]}
            for school_id, school in world.schools.items()
        ]
        return JSONResponse({"creator": "school", "schools": schools}, headers={"Cache-Control": "no-store"})
    options = {}
    for field, records in world.character_catalog.items():
        ordered_records = records.items()
        if field != "gender":
            ordered_records = sorted(ordered_records, key=lambda entry: entry[1]["name"].casefold())
        options[field] = [
            {
                "id": record_id,
                "name": record["name"],
                "details": {key: value for key, value in world_card_content(record).items() if key != "name"},
            }
            for record_id, record in ordered_records
        ]
    return JSONResponse(options, headers={"Cache-Control": "no-store"})


def select_school_world(request: Request) -> World:
    world = select_world(request.app, request.path_params["world_id"])
    if not world.schools:
        raise HTTPException(404, "This world does not use school adventures.")
    return world


async def school_roster(request: Request) -> JSONResponse:
    world = select_school_world(request)
    selected = school_choice(world.schools, request.query_params.get("school_id"))
    scope = school_context_scope(request.query_params.get("context_scope"))
    school_ids = [selected] if scope == "low" else [selected, *(key for key in world.schools if key != selected)]
    grouped = {school_id: {year: [] for year in SCHOOL_YEARS} for school_id in school_ids}
    for section, _, record, _ in world.references:
        school_id = record.get("school_id")
        if section != "characters" or school_id not in grouped:
            continue
        role = record.get("role")
        year = record["cohort"] if role == "student" else role
        if year in SCHOOL_YEARS:
            grouped[school_id][year].append({"name": record["name"], "entry": record["entry"]})
    roster = [
        {
            "id": school_id,
            "name": world.schools[school_id]["name"],
            "groups": [
                {"id": year, "label": label, "members": sorted(
                    grouped[school_id][year], key=lambda record: record["name"].casefold(),
                )}
                for year, label in SCHOOL_YEARS.items()
            ],
        }
        for school_id in school_ids
    ]
    return JSONResponse({"schools": roster}, headers={"Cache-Control": "no-store"})


async def school_saves(request: Request) -> JSONResponse:
    check_request_origin(request)
    world = select_school_world(request)
    store = world.save_store
    try:
        if request.method == "GET":
            return JSONResponse({"saves": await store.list()}, headers={"Cache-Control": "no-store"})
        payload = await read_chat_payload(request)
        character = normalize_school_character(payload.get("character"), world.schools)
        save = await store.create(character, world.schools[character["school_id"]]["name"])
    except SaveUnavailable:
        raise HTTPException(503, "Villains saves are temporarily unavailable.") from None
    return JSONResponse(save, status_code=201, headers={"Cache-Control": "no-store"})


async def load_school_save(world: World, story_id: str) -> dict:
    if not is_story_id(story_id):
        raise HTTPException(400, "Send a valid story identifier.")
    try:
        return await world.save_store.load(story_id)
    except SaveNotFound:
        raise HTTPException(404, "That adventure could not be found.") from None
    except SaveUnavailable:
        raise HTTPException(503, "That adventure could not be loaded.") from None


async def school_save(request: Request) -> JSONResponse:
    check_request_origin(request)
    world = select_school_world(request)
    story_id = request.path_params["story_id"]
    save = await load_school_save(world, story_id)
    if request.method == "PUT":
        payload = await read_chat_payload(request)
        revision = payload.get("revision")
        start = payload.get("from_turn")
        if type(revision) is not int or revision < 1 or type(start) is not int or start < 0:
            raise HTTPException(400, "Send a valid save revision and starting turn.")
        if revision != save["revision"]:
            raise HTTPException(409, "This adventure changed in another tab. Resume it again to load the saved version.")
        if start > len(save["contexts"]):
            raise HTTPException(400, "The starting turn is beyond the saved story.")
        messages = read_conversation(payload, completed=True)
        contexts = payload.get("contexts")
        if not isinstance(contexts, list) or len(contexts) != len(messages) // 2 or any(
            context is not None and not isinstance(context, dict) for context in contexts
        ):
            raise HTTPException(400, "Send one context snapshot for each completed turn.")
        try:
            updated = await world.save_store.update(
                story_id, revision, [*save["messages"][:start * 2], *messages],
                [*save["contexts"][:start], *contexts],
            )
        except SaveConflict:
            raise HTTPException(409, "This adventure changed in another tab. Resume it again to load the saved version.") from None
        except SaveNotFound:
            raise HTTPException(404, "That adventure could not be found.") from None
        except SaveUnavailable:
            raise HTTPException(503, "The adventure could not be saved. Try again.") from None
        note_observation_branch(request.app, world, story_id, updated["messages"])
        return JSONResponse({"revision": updated["revision"]}, headers={"Cache-Control": "no-store"})
    return JSONResponse(save, headers={"Cache-Control": "no-store"})


async def resolve_adventure_character(world: World, story_id: str | None, payload: dict):
    if world.schools:
        saved = await load_school_save(world, story_id)
        character = normalize_school_character(saved["character"], world.schools)
        return resolve_school_character(character, world.schools)
    return resolve_character(payload["character"], world.character_catalog) if "character" in payload else None


def reported_tokens(usage, name: str) -> int | None:
    return token_count(usage.get(name)) if isinstance(usage, dict) else None


def check_request_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin is not None and origin != f"http://{request.headers['host']}":
        raise HTTPException(403, "Open the chat directly in your browser.")


def read_story_id(payload: dict) -> str:
    story_id = payload.get("story_id")
    if not is_story_id(story_id):
        raise HTTPException(400, "Send a valid story identifier.")
    return story_id


async def load_memories(
    world: World, story_id: str, conversation: list[dict[str, str]]
) -> MemoryState | None:
    try:
        return await world.inner_self.load(story_id, conversation)
    except (OSError, ValueError) as error:
        LOGGER.warning("Could not load Inner Self memories (%s)", type(error).__name__)
        return None


async def queue_adventure_snapshot(
    app: Starlette, world: World, story_id: str, conversation: list[dict[str, str]], *, report=None
) -> None:
    if not getattr(app.state, "hindsight_jobs", None) or not conversation:
        return
    state = await load_memories(world, story_id, conversation)
    audiences = {(), tuple(state.present), *((npc_id,) for npc_id in state.present)} if state else {()}
    sources = {
        key: source for audience in sorted(audiences)
        for key, source in eligible_sources(scoped_adventure_sources(
            state, audience, conversation=conversation, references=world.references,
        ), audience).items()
    }
    if app.state.hindsight.needs_index(bank_id(app, world.id, story_id), sources):
        queue_index(app, IndexJob(world.id, story_id, len(conversation) // 2, sources), report=report)


def memory_report(
    state: MemoryState | None, *, status: str | None = None, scene_memory_failed: bool = False
) -> dict:
    if state is None:
        return {"status": "unavailable", "characters": []}
    report = {
        "status": status or state.status,
        "characters": [
            {
                "id": character_id,
                "name": brain.name,
                "yaml": yaml.safe_dump(brain.thoughts, allow_unicode=True, sort_keys=False),
            }
            for character_id, brain in sorted(state.brains.items(), key=lambda item: (item[1].name.casefold(), item[0]))
            if brain.thoughts
        ],
    }
    if state.scene_memories:
        report["scene_memories"] = [asdict(memory) for memory in state.scene_memories]
    if scene_memory_failed:
        report["scene_memory_status"] = "unavailable"
    report["observation_status"] = state.turn_observations.status if state.turn_observations else "unprocessed"
    return report


async def update_memories(
    app: Starlette,
    world: World,
    story_id: str,
    conversation: list[dict[str, str]],
    player_name: str | None,
    prior: MemoryState | None,
    *,
    thought_words: int,
    scene_memory_words: int,
    catch_up_scene_memories: bool = False,
    with_scene_summary: bool = True,
    still_current: Callable[[], Awaitable[bool]] | None = None,
) -> dict:
    if prior is None:
        prior = await load_memories(world, story_id, conversation[:-2])
    if prior is None:
        return memory_report(None)
    current = await load_memories(world, story_id, conversation)
    if current is None:
        return memory_report(prior, status="unavailable")

    turn_number = len(conversation) // 2
    saved_scene_ends = {memory.end_turn for memory in current.scene_memories}
    scene_end = turn_number if (
        with_scene_summary and turn_number % SCENE_MEMORY_INTERVAL == 0 and turn_number not in saved_scene_ends
    ) else None
    if scene_end is None and with_scene_summary and catch_up_scene_memories:
        scene_end = next((
            end for end in range(SCENE_MEMORY_INTERVAL, turn_number + 1, SCENE_MEMORY_INTERVAL)
            if end not in saved_scene_ends
        ), None)
    quiet = quiet_gm_turn(conversation[-1])
    needs_npc_update = (
        not current.recorded or current.status != "ready"
        or current.turn_observations is None or current.turn_observations.status != "ready"
    )
    if not quiet:
        needs_npc_update |= bool(
            set(current.present) - current.turn_scoped_updates.keys()
            or current.turn_identities.keys() - set(current.turn_presence_checked)
        )
    if scene_end is None and not needs_npc_update:
        return memory_report(current)

    scene_prefix = conversation[:2 * scene_end] if scene_end is not None else []
    npc_update = scene_update = None
    async with asyncio.TaskGroup() as tasks:
        if needs_npc_update and not quiet:
            npc_update = tasks.create_task(build_turn_memories(
                app.state.openrouter, app.state.model, conversation, world.references,
                player_name, prior.scoped_brains, prior.present,
                thought_words=thought_words, prior_observations=prior.observations,
                current_capture=current.turn_observations, completed_scoped=current.turn_scoped_updates,
                current_identities=current.turn_identities, current_present=current.present,
                current_status=current.status, prior_identities=prior.identities,
                current_presence_checked=current.turn_presence_checked,
            ))
        if scene_end is not None:
            scene_update = tasks.create_task(build_scene_memory(
                app.state.openrouter, scene_prefix[-2 * SCENE_MEMORY_INTERVAL :], word_limit=scene_memory_words,
            ))

    if npc_update:
        turn = npc_update.result()
    elif quiet and needs_npc_update:
        turn = MemoryTurn((), {}, observations=ObservationCapture("ready"))
    else:
        turn = MemoryTurn(current.present, {}, current.status)
    if turn.observations is not None:
        capture = turn.observations
        record_observation_capture(capture.status, len(capture.events), capture.rejected_grants)
    if still_current is not None and not await still_current():
        return memory_report(current)
    scene_summary = scene_update.result() if scene_update else None
    scene_memory_failed = scene_end is not None and scene_summary is None
    if scene_summary is not None and scene_end != turn_number:
        try:
            await world.inner_self.save_turn(
                story_id, scene_prefix, MemoryTurn((), {}, "unavailable", scene_summary=scene_summary),
            )
        except (OSError, ValueError) as error:
            LOGGER.warning("Could not save recovered scene memory (%s)", type(error).__name__)
            scene_memory_failed = True
        else:
            current = await load_memories(world, story_id, conversation) or current
        scene_summary = None
    if scene_summary is None and not needs_npc_update:
        return memory_report(current, scene_memory_failed=scene_memory_failed)
    try:
        state = await world.inner_self.save_turn(story_id, conversation, replace(turn, scene_summary=scene_summary))
    except (OSError, ValueError) as error:
        LOGGER.warning("Could not save Inner Self memories (%s)", type(error).__name__)
        return memory_report(current, status="unavailable", scene_memory_failed=scene_memory_failed or scene_summary is not None)
    return memory_report(state, scene_memory_failed=scene_memory_failed)


@dataclass
class ObservationReplay:
    active_keys: tuple[str, ...]
    task: asyncio.Task | None = None


def note_observation_branch(app: Starlette, world: World, story_id: str, messages: list[dict[str, str]]) -> None:
    job = getattr(app.state, "observation_jobs", {}).get((world.id, story_id))
    if job is not None:
        job.active_keys = tuple(turn_keys(messages))


def queue_observation_replay(
    app: Starlette, world: World, story_id: str, messages: list[dict[str, str]],
    player_name: str | None, *, limit: int, thought_words: int, exclude_latest: bool = False,
) -> None:
    jobs = getattr(app.state, "observation_jobs", None)
    if jobs is None or not messages:
        return
    key = world.id, story_id
    keys = tuple(turn_keys(messages))
    if key in jobs:
        jobs[key].active_keys = keys
        return
    if len(jobs) >= OBSERVATION_JOB_LIMIT:
        return
    job = jobs[key] = ObservationReplay(keys)

    async def replay():
        try:
            async with app.state.observation_slots:
                state = await load_memories(world, story_id, messages)
                if state is None:
                    return
                eligible = list(enumerate(keys[:-1] if exclude_latest else keys, 1))
                missing = [
                    (number, turn_key) for number, turn_key in eligible
                    if state.observation_statuses.get(turn_key) != "ready" or turn_key in state.stale_scoped_turns
                ]
                if limit == OBSERVATION_RESUME_BATCH:
                    batch = [*reversed(missing[-2:]), *missing[:-2][:1]]
                else:
                    unprocessed = [
                        item for item in missing if state.observation_statuses.get(item[1], "unprocessed") == "unprocessed"
                    ]
                    batch = unprocessed[:limit] or (
                        [missing[len(keys) % len(missing)]] if missing else []
                    )
                for number, _ in batch:
                    prefix = messages[:number * 2]
                    expected_keys = keys[:number]

                    async def current():
                        if job.active_keys[:number] != expected_keys:
                            return False
                        if world.schools:
                            try:
                                save = await load_school_save(world, story_id)
                            except HTTPException:
                                return False
                            return save["messages"][:number * 2] == prefix
                        return True

                    if not await current():
                        break
                    async with app.state.usage_log.record(
                        operation="observation_backfill", world_id=world.id, story_id=story_id, turn_number=number,
                    ):
                        await update_memories(
                            app, world, story_id, prefix, player_name, None, thought_words=thought_words,
                            scene_memory_words=SCENE_MEMORY_WORDS_DEFAULT, with_scene_summary=False, still_current=current,
                        )
                if batch and job.active_keys[:len(keys)] == keys:
                    await queue_adventure_snapshot(app, world, story_id, messages)
        except (OSError, ValueError, HTTPException) as error:
            LOGGER.warning("Could not backfill observations (%s)", type(error).__name__)
        finally:
            jobs.pop(key, None)

    job.task = asyncio.create_task(replay())


async def inner_self(request: Request) -> JSONResponse:
    check_request_origin(request)
    payload = await read_chat_payload(request)
    world = select_world(request.app, payload.get("world_id"))
    story_id = read_story_id(payload)
    conversation = read_conversation(payload, completed=True)
    refresh = payload.get("refresh", False)
    resume = payload.get("resume", False)
    if not isinstance(refresh, bool) or not isinstance(resume, bool) or (refresh and resume):
        raise HTTPException(400, "Send a valid refresh preference.")
    if refresh or resume:
        settings = payload.get("settings", {})
        thought_words = thought_word_limit(settings)
        scene_memory_words = scene_memory_word_limit(settings)
    character_context = None
    if world.schools or ((refresh or resume) and conversation):
        character_context = await resolve_adventure_character(world, story_id, payload)
    note_observation_branch(request.app, world, story_id, conversation)
    if refresh and conversation:
        player_name = character_context[0]["name"] if character_context else None
        async with request.app.state.usage_log.record(
            operation="edit", world_id=world.id, story_id=story_id, turn_number=len(conversation) // 2,
        ) as attempt:
            prior = await load_memories(world, story_id, conversation[:-2])
            report = await update_memories(
                request.app, world, story_id, conversation, player_name, prior,
                thought_words=thought_words, scene_memory_words=scene_memory_words,
            )
            await queue_adventure_snapshot(
                request.app, world, story_id, conversation, report=attempt.record_hindsight,
            )
        report["usage"] = attempt.report
    else:
        report = memory_report(await load_memories(world, story_id, conversation))
        await queue_adventure_snapshot(request.app, world, story_id, conversation)
        if resume:
            queue_observation_replay(
                request.app, world, story_id, conversation, character_context[0]["name"] if character_context else None,
                limit=OBSERVATION_RESUME_BATCH, thought_words=thought_words,
            )
    return JSONResponse(report, headers={"Cache-Control": "no-store"})


async def check_current_school_transcript(world: World, story_id: str, conversation: list[dict[str, str]]) -> None:
    if world.schools and (await load_school_save(world, story_id))["messages"] != conversation:
        raise HTTPException(409, "This adventure changed in another tab. Resume it again to load the saved version.")


async def recover_scene_memory(request: Request) -> JSONResponse:
    check_request_origin(request)
    payload = await read_chat_payload(request)
    app = request.app
    world = select_world(app, payload.get("world_id"))
    story_id = read_story_id(payload)
    conversation = read_conversation(payload, completed=True)
    word_limit = scene_memory_word_limit(payload.get("settings", {}))
    end_turn = payload.get("end_turn")
    if type(end_turn) is not int or not 1 <= end_turn <= len(conversation) // 2 or end_turn % SCENE_MEMORY_INTERVAL:
        raise HTTPException(400, f"Choose a completed {SCENE_MEMORY_INTERVAL}-turn scene memory block.")

    await check_current_school_transcript(world, story_id, conversation)
    current = await load_memories(world, story_id, conversation)
    if current is None:
        raise HTTPException(503, "Scene memories could not be loaded. Try again.")
    if any(memory.end_turn == end_turn for memory in current.scene_memories):
        return JSONResponse(memory_report(current), headers={"Cache-Control": "no-store"})

    prefix = conversation[: 2 * end_turn]
    async with app.state.usage_log.record(
        operation="scene_memory_recovery", world_id=world.id, story_id=story_id, turn_number=end_turn,
    ) as attempt:
        summary = await build_scene_memory(
            app.state.openrouter, prefix[-2 * SCENE_MEMORY_INTERVAL :], word_limit=word_limit,
        )
        if summary is None:
            raise HTTPException(502, "Could not recover this scene memory. Try again.")
        await check_current_school_transcript(world, story_id, conversation)
        try:
            await world.inner_self.save_turn(
                story_id, prefix, MemoryTurn((), {}, "unavailable", scene_summary=summary),
            )
        except (OSError, ValueError) as error:
            LOGGER.warning("Could not save recovered scene memory (%s)", type(error).__name__)
            raise HTTPException(503, "The recovered scene memory could not be saved. Try again.") from None
        state = await load_memories(world, story_id, conversation)
        if state is None:
            raise HTTPException(503, "Scene memories could not be loaded. Try again.")
        await queue_adventure_snapshot(app, world, story_id, conversation, report=attempt.record_hindsight)
    return JSONResponse({**memory_report(state), "usage": attempt.report}, headers={"Cache-Control": "no-store"})


def read_openrouter_response(response: httpx.Response):
    try:
        return response.json()
    except (ValueError, RecursionError):
        detail = UPSTREAM_ERRORS.get(str(response.status_code), "Could not read a reply from OpenRouter.")
        raise HTTPException(502, detail) from None


def check_openrouter_error(status_code: int, error: object) -> None:
    if status_code != 200 or error:
        code = error.get("code", status_code) if isinstance(error, dict) else status_code
        code = str(code)
        detail = UPSTREAM_ERRORS.get(code, "OpenRouter could not complete the conversation.")
        raise HTTPException(429 if code == "429" else 502, detail)


def narration_payload(model: str, messages: list[dict[str, str]]) -> dict:
    return {
        "model": model,
        "messages": messages,
        "plugins": [{"id": "context-compression", "enabled": False}],
    }


async def narrate(client: httpx.AsyncClient, payload: dict) -> tuple[str, dict]:
    try:
        async with asyncio.timeout(90):
            response = await post_model(client, OPENROUTER_URL, payload, kind="narrator")
    except (TimeoutError, httpx.TimeoutException):
        raise HTTPException(504, "OpenRouter took too long to reply.") from None
    except httpx.RequestError:
        raise HTTPException(502, "Could not reach OpenRouter.") from None

    result = read_openrouter_response(response)
    check_openrouter_error(response.status_code, result.get("error") if isinstance(result, dict) else None)
    try:
        content = result["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        content = None
    if not isinstance(content, str) or not content.strip():
        raise HTTPException(502, "OpenRouter returned an empty reply. Try again.")
    return content, result


async def sse_data(response: httpx.Response) -> AsyncGenerator[str, None]:
    lines = []
    async for line in response.aiter_lines():
        if line.startswith("data:"):
            lines.append(line[5:].removeprefix(" "))
        elif not line and lines:
            yield "\n".join(lines)
            lines.clear()
    if lines:
        yield "\n".join(lines)


async def narrate_stream(client: httpx.AsyncClient, payload: dict) -> AsyncGenerator[str | tuple[str, dict], None]:
    payload = {
        **payload, "stream": True,
        "stream_options": {"include_usage": True}, "usage": {"include": True},
    }
    parts = []
    result = {}
    complete = False
    status_code = None
    with track_model_call(payload, "narrator") as call:
        try:
            async with (
                asyncio.timeout(90),
                client.stream("POST", OPENROUTER_URL, json=payload, headers={"Accept": "text/event-stream"}) as response,
            ):
                status_code = response.status_code
                media_type = response.headers.get("content-type", "").partition(";")[0].strip().lower()
                if status_code != 200 or media_type != "text/event-stream":
                    await response.aread()
                    result = read_openrouter_response(response)
                    error = result.get("error") if isinstance(result, dict) else None
                    check_openrouter_error(status_code, error)
                    raise HTTPException(502, "OpenRouter did not return a narration stream. Try again.")

                async with aclosing(sse_data(response)) as events:
                    async for data in events:
                        if data == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data)
                        except (ValueError, RecursionError):
                            chunk = None
                        if not isinstance(chunk, dict):
                            raise HTTPException(502, "Could not read the narration stream from OpenRouter.")
                        if isinstance(chunk.get("model"), str) and chunk["model"].strip():
                            result["model"] = chunk["model"]
                        if isinstance(chunk.get("usage"), dict):
                            result["usage"] = chunk["usage"]
                        check_openrouter_error(status_code, chunk.get("error"))
                        choices = chunk.get("choices")
                        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                            continue
                        choice = choices[0]
                        if finish_reason := choice.get("finish_reason"):
                            result["choices"] = [{"finish_reason": finish_reason}]
                            if finish_reason in ("error", "content_filter"):
                                raise HTTPException(502, "OpenRouter could not complete the conversation.")
                        delta = choice.get("delta")
                        fragment = delta.get("content") if isinstance(delta, dict) else None
                        if isinstance(fragment, str) and fragment:
                            parts.append(fragment)
                            yield fragment
                    else:
                        raise HTTPException(502, "The narration stream ended before the reply was complete. Try again.")
                content = "".join(parts)
                if not content.strip():
                    raise HTTPException(502, "OpenRouter returned an empty reply. Try again.")
            complete = True
        except (TimeoutError, httpx.TimeoutException):
            raise HTTPException(504, "OpenRouter took too long to reply.") from None
        except httpx.RequestError:
            raise HTTPException(502, "Could not reach OpenRouter.") from None
        finally:
            if call is not None and status_code is not None:
                record_model_result(call, status_code, result, complete=complete)
    yield content, result


class ChatStream(StreamingResponse):
    async def stream_response(self, send: Send) -> None:
        # Close the turn in the sending task even if the client disconnects during a send.
        async with aclosing(self.body_iterator):
            await super().stream_response(send)


async def response_stream(events: AsyncGenerator[dict, None]) -> AsyncGenerator[str, None]:
    try:
        async with aclosing(events):
            async for event in events:
                yield json.dumps(event, separators=(",", ":")) + "\n"
    except HTTPException as error:
        yield json.dumps({"type": "error", "error": error.detail}) + "\n"
    except Exception as error:
        LOGGER.error("Could not complete the streamed turn (%s)", type(error).__name__)
        yield json.dumps({"type": "error", "error": "Could not finish the narration. Try again."}) + "\n"


async def chat(request: Request) -> JSONResponse | StreamingResponse:
    check_request_origin(request)
    payload = await read_chat_payload(request)
    world = select_world(request.app, payload.get("world_id"))
    conversation = read_conversation(payload)
    story_id = read_story_id(payload) if "story_id" in payload else None
    settings = payload.get("settings", {})
    narration = narration_guidance(settings)
    retrieval_limit = retrieval_context_limit(settings)
    thought_words = thought_word_limit(settings)
    scene_memory_words = scene_memory_word_limit(settings)
    character_context = None
    if not world.schools or story_id:
        try:
            character_context = await resolve_adventure_character(world, story_id, payload)
        except HTTPException as error:
            if not world.schools or error.status_code not in (404, 503):
                raise
            # A missing save can still have a stateless public reply.
            story_id = None
    revision = retry_section(payload["retry"]) if "retry" in payload else None
    app = request.app
    required = build_system_sections(world, character_context, narration=narration)
    if revision:
        required.append(revision)
    layers = prompt_layers(world)
    async def turn_events(stream: bool) -> AsyncGenerator[dict, None]:
        turn_number = (len(conversation) + 1) // 2
        async with app.state.usage_log.record(
            operation="retry" if revision else "turn", world_id=world.id,
            story_id=story_id, turn_number=turn_number,
        ) as attempt:
            completed = conversation[:-1]
            memories = await load_memories(world, story_id, completed) if story_id else None
            plan = plan_turn(conversation[-1]["content"], world.references, memories)
            writing_calls = []

            async def prepare(view: TurnPlan, *, handoff: bool = False):
                ranked, retrieval, recall_status = await ranked_context_sources(
                    app, world, story_id, view, memories, character_context,
                    completed=completed, opening=turn_number == 1 and not writing_calls, turn_number=turn_number,
                    report=attempt.record_hindsight,
                )
                instructions = writer_instruction(view)
                if view.owner and reserved_canon(world.references, view.owner, view.current):
                    instructions += " Leave the requested reserved detail unresolved. The character may decline to answer."
                if handoff:
                    instructions += "\n\n" + handoff_instruction(view)
                prompt = pack_scoped_prompt(
                    [*required, {"id": "viewpoint", "title": "Writing scope", "content": instructions}],
                    view.current, ranked, retrieval_limit, layers=layers, speakers=view.speakers,
                )
                record = {
                    "label": ", ".join(view.speaker_names) or "Public scene",
                    "model": app.state.model, "status": "failed", "messages": prompt.messages,
                    "prompt_tokens": None, "completion_tokens": None, "retrieval": retrieval,
                    "recall_status": recall_status,
                    "context_sources": [
                        {"kind": kind, "count": count, "tokens": tokens}
                        for kind, count, tokens in prompt.context_sources
                    ],
                    "history_coverage": {
                        "completed_turns": len(completed) // 2,
                        "complete_captures": sum(status == "ready" for status in memories.observation_statuses.values())
                        if memories else 0,
                    },
                    "estimated_retrieval_tokens": prompt.estimated_retrieval_tokens,
                    "estimated_input_tokens": prompt.estimated_input_tokens,
                }
                writing_calls.append(record)
                return narration_payload(app.state.model, prompt.messages), record

            def record_result(record, result):
                model = result.get("model")
                usage = result.get("usage")
                record.update(
                    model=model if isinstance(model, str) and model.strip() else app.state.model,
                    status="ok", prompt_tokens=reported_tokens(usage, "prompt_tokens"),
                    completion_tokens=reported_tokens(usage, "completion_tokens"),
                )

            model_payload, first = await prepare(plan, handoff=bool(plan.receiver))
            if plan.receiver:
                raw, result = await narrate(app.state.openrouter, model_payload)
                record_result(first, result)
                handoff = accept_handoff(raw, plan)
                if handoff is None:
                    # Plain prose is already written in the owner's scope. A broken structured
                    # reply cannot safely be shown or used as evidence for a receiver.
                    if raw.lstrip().startswith(("{", "[", "```")):
                        raise HTTPException(502, "The narrator could not finish the exchange. Try again.")
                    content = raw
                    follow_up = None
                else:
                    content = handoff.rendered_prose
                    follow_up = receiver_plan(plan, handoff)
                if stream:
                    yield {"type": "delta", "text": content}
                if follow_up is not None:
                    try:
                        next_payload, second = await prepare(follow_up)
                        reply_beat, next_result = await narrate(app.state.openrouter, next_payload)
                    except HTTPException:
                        pass  # The verified first passage is a complete stopping point.
                    else:
                        record_result(second, next_result)
                        content += "\n\n" + reply_beat
                        if stream:
                            yield {"type": "delta", "text": "\n\n" + reply_beat}
            elif stream:
                async with aclosing(narrate_stream(app.state.openrouter, model_payload)) as parts:
                    async for part in parts:
                        if isinstance(part, str):
                            yield {"type": "delta", "text": part}
                        else:
                            content, result = part
                record_result(first, result)
            else:
                content, result = await narrate(app.state.openrouter, model_payload)
                record_result(first, result)
            if stream:
                yield {"type": "finalizing"}
            reply = {"role": "assistant", "content": content}
            response_body = {
                "type": "done",
                "message": reply,
                "context": {
                    "retrieval_limit": retrieval_limit,
                    "writing_calls": writing_calls,
                },
            }
            if story_id:
                player_name = character_context[0]["name"] if character_context else None
                completed_turns = [*conversation, reply]
                note_observation_branch(app, world, story_id, completed_turns)
                response_body["inner_self"] = await update_memories(
                    app, world, story_id, completed_turns, player_name, memories,
                    thought_words=thought_words, scene_memory_words=scene_memory_words,
                    catch_up_scene_memories=revision is None,
                )
                await queue_adventure_snapshot(app, world, story_id, completed_turns, report=attempt.record_hindsight)
                if revision is None:
                    queue_observation_replay(
                        app, world, story_id, completed_turns, player_name,
                        limit=1, thought_words=thought_words, exclude_latest=True,
                    )
        response_body["context"]["usage"] = attempt.report
        yield response_body

    headers = {"Cache-Control": "no-store", "Vary": "Accept"}
    if request.headers.get("accept", "").strip().lower() == CHAT_STREAM_TYPE:
        return ChatStream(
            response_stream(turn_events(True)), media_type=CHAT_STREAM_TYPE,
            headers={**headers, "X-Accel-Buffering": "no"},
        )
    async with aclosing(turn_events(False)) as events:
        response_body = await anext(events)
    del response_body["type"]
    return JSONResponse(response_body, headers=headers)


async def usage_totals(request: Request) -> JSONResponse:
    check_request_origin(request)
    try:
        report = await request.app.state.usage_log.totals()
    except OSError:
        raise HTTPException(503, "The local usage log could not be read.") from None
    return JSONResponse(report, headers={"Cache-Control": "no-store"})


async def serve_asset(request: Request) -> FileResponse:
    filename, media_type = ASSETS[request.url.path]
    return FileResponse(
        ROOT / "public" / filename,
        media_type=media_type,
        headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"},
    )


async def http_error(request: Request, error: HTTPException) -> JSONResponse:
    return JSONResponse(
        {"error": error.detail},
        status_code=error.status_code,
        headers={"Cache-Control": "no-store", **(error.headers or {})},
    )


app = Starlette(
    routes=[Route(path, serve_asset) for path in ASSETS]
    + [
        Route("/api/chat", chat, methods=["POST"]),
        Route("/api/inner-self", inner_self, methods=["POST"]),
        Route("/api/inner-self/recover", recover_scene_memory, methods=["POST"]),
        Route("/api/usage", usage_totals, methods=["GET"]),
        Route("/api/worlds", list_worlds, methods=["GET"]),
        Route("/api/character-options", character_options, methods=["GET"]),
        Route("/api/worlds/{world_id}/roster", school_roster, methods=["GET"]),
        Route("/api/worlds/{world_id}/saves", school_saves, methods=["GET", "POST"]),
        Route("/api/worlds/{world_id}/saves/{story_id}", school_save, methods=["GET", "PUT"]),
    ],
    middleware=[Middleware(TrustedHostMiddleware, allowed_hosts=[HOST, "localhost"])],
    exception_handlers={HTTPException: http_error},
    lifespan=lifespan,
)


if __name__ == "__main__":
    uvicorn.run(
        app,
        host=HOST,
        port=int(os.getenv("PORT", "3000")),
        proxy_headers=False,
        access_log=False,
    )

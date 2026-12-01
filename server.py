import asyncio
import json
import logging
import os
import re
import unicodedata
from collections.abc import AsyncGenerator, Callable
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
    Reference, build_scene_memory, build_turn_memories, chat_plugins, name_key,
)
from inner_self_store import SCENE_MEMORY_INTERVAL, InnerSelfStore, MemoryState, MemoryTurn, is_character_id, is_story_id
from narrator_context import (
    CONTEXT_DEFAULT, CONTEXT_MAX, CONTEXT_MIN, CONTEXT_STEP, RECALL_CANDIDATE_TOKENS, WORLD_SHARED_TAG, Source,
    adventure_sources, pack_prompt, recall_query, school_tag, world_card_content, world_sources,
)
from turn_usage import UsageLog, post_model, record_model_result, token_count, track_model_call
from world_saves import SaveConflict, SaveNotFound, SaveUnavailable, WorldSaveStore

ROOT = Path(__file__).resolve().parent
LOGGER = logging.getLogger(__name__)
WORLDS_DIR = ROOT / "worlds"
WORLD_ID_PATTERN = re.compile(r"[a-z0-9]+(?:[_-][a-z0-9]+)*")
HOST = "127.0.0.1"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
CHAT_STREAM_TYPE = "application/x-ndjson"
MAX_BODY_BYTES = 4 * 1024 * 1024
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
ASSETS = {
    "/": ("index.html", "text/html"),
    "/styles.css": ("styles.css", "text/css"),
    "/landing.css": ("landing.css", "text/css"),
    "/chat.js": ("chat.js", "text/javascript"),
    "/creator.js": ("creator.js", "text/javascript"),
    "/school-creator.js": ("school-creator.js", "text/javascript"),
    "/school-adventures.js": ("school-adventures.js", "text/javascript"),
    "/world-gallery.js": ("world-gallery.js", "text/javascript"),
    "/multiverse-horizon.webp": ("multiverse-horizon.webp", "image/webp"),
    "/space-grotesk.woff2": ("space-grotesk.woff2", "font/woff2"),
}
PUBLIC_DIR = ROOT / "public"
ARTWORK_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".webp": "image/webp", ".gif": "image/gif", ".avif": "image/avif",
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
    image_path: Path | None = None
    is_default: bool = False
    legacy_unscoped_storage: bool = False
    quickstart: dict[str, str] | None = None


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


def load_world_reference(directory: Path) -> list[Reference]:
    references = []
    seen = set()
    for path in sorted(directory.iterdir()):
        if path.name == "master_prompt.yaml" or path.suffix.lower() not in {".yaml", ".yml"} or not path.is_file():
            continue
        with path.open(encoding="utf-8") as source:
            sections = yaml.safe_load(source)
        if not isinstance(sections, dict):
            raise ValueError(f"Expected a mapping of lore sections in {path}.")
        for section, records in sections.items():
            if not isinstance(section, str) or not isinstance(records, dict):
                raise ValueError(f"Invalid lore section {section!r} in {path}.")
            for record_id, record in records.items():
                if not isinstance(record_id, str) or not isinstance(record, dict) or not isinstance(record.get("name"), str):
                    raise ValueError(f"Expected a named card in {path}, section {section!r}, key {record_id!r}.")
                if (section, record_id) in seen:
                    raise ValueError(f"Duplicate lore card {section}/{record_id} in {path}.")
                seen.add((section, record_id))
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
        **{field: by_section.get(section, {}) for field, section in CHARACTER_SECTIONS.items()},
    }


def catalog_quickstart(preset: object, catalog: dict, path: Path) -> dict[str, str]:
    if not isinstance(preset, dict) or preset.keys() - (catalog.keys() | {"name", "custom_gender"}):
        raise ValueError(f"Set world.quickstart to a mapping of character fields in {path}.")
    character = {"name": "Avery Vale", "gender": "unspecified", **preset}
    for field, options in catalog.items():
        if not options:
            raise ValueError(f"Quickstart needs at least one selectable {field} in {path.parent}.")
        if field not in character:
            character[field] = min(options, key=lambda key: options[key]["name"].casefold())
    try:
        resolve_character(character, catalog)
    except HTTPException as error:
        raise ValueError(f"Invalid world.quickstart in {path}: {error.detail}") from error
    return character


def thought_profile_resolver(references: list[Reference]) -> Callable[[str, set[str]], str]:
    names: dict[str, set[str]] = {}
    catalog_ids = set()
    for section, record_id, card, _ in references:
        if section != "characters":
            continue
        catalog_ids.add(record_id)
        for label in (card["name"], *card.get("aliases", ())):
            names.setdefault(name_key(label), set()).add(record_id)

    def resolve(npc_id: str, labels: set[str]) -> str:
        if npc_id in catalog_ids:
            return npc_id
        matches = {candidate for label in labels for candidate in names.get(name_key(label), ())}
        return next(iter(matches)) if len(matches) == 1 else npc_id

    return resolve


def world_artwork(directory: Path, image: object) -> tuple[str | None, Path | None]:
    if image is None:
        return None, None
    error = f"Set world.image to an existing local raster image in {directory / 'master_prompt.yaml'}."
    if not isinstance(image, str) or any(char in '\\:?#%' or ord(char) < 32 for char in image):
        raise ValueError(error)
    public = image.startswith("/")
    parts = image.removeprefix("/").split("/")
    if any(part in {"", ".", ".."} for part in parts) or (public and len(parts) != 1):
        raise ValueError(error)
    base = (PUBLIC_DIR if public else directory).resolve()
    path = base.joinpath(*parts).resolve()
    if (Path(parts[-1]).suffix.lower() not in ARTWORK_TYPES or path.suffix.lower() not in ARTWORK_TYPES
            or not path.is_relative_to(base) or not path.is_file()):
        raise ValueError(error)
    return (image if public else f"/api/worlds/{directory.name}/artwork"), path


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
        is_default = metadata.get("default", False)
        legacy_storage = metadata.get("legacy_unscoped_storage", False)
        if not isinstance(is_default, bool) or not isinstance(legacy_storage, bool):
            raise ValueError(f"Set world.default and world.legacy_unscoped_storage to booleans in {world_prompt_file}.")
        if is_default and any(world.is_default for world in worlds.values()):
            raise ValueError(f"Only one world can declare world.default: true ({world_prompt_file}).")
        if legacy_storage and any(world.legacy_unscoped_storage for world in worlds.values()):
            raise ValueError(f"Only one world can declare world.legacy_unscoped_storage: true ({world_prompt_file}).")
        name = metadata.get("name")
        description = metadata.get("description")
        world_prompt = definition.get("world_prompt", definition.get("prompt"))
        if not all(isinstance(value, str) and value.strip() for value in (name, description, world_prompt)):
            raise ValueError(f"Set world.name, world.description, and world_prompt in {world_prompt_file}.")
        image, image_path = world_artwork(directory, metadata.get("image"))
        references = load_world_reference(directory)
        creator = metadata.get("creator", "catalog")
        if creator not in ("catalog", "school"):
            raise ValueError(f"Unknown character creator in {world_prompt_file}.")
        schools = save_store = None
        if creator == "school":
            if "quickstart" in metadata:
                raise ValueError(f"world.quickstart applies to the catalog creator in {world_prompt_file}.")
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
        world_memory_dir = memory_dir if legacy_storage else memory_dir / directory.name
        worlds[directory.name] = World(
            id=directory.name,
            name=name.strip(),
            description=description.strip(),
            image=image,
            image_path=image_path,
            master_prompt=master_prompt,
            world_prompt=world_prompt,
            prose_layer=prose_layer,
            references=references,
            character_catalog=catalog,
            inner_self=InnerSelfStore(world_memory_dir, resolve_profile_id=thought_profile_resolver(references)),
            schools=schools,
            save_store=save_store,
            is_default=is_default,
            legacy_unscoped_storage=legacy_storage,
            quickstart=catalog_quickstart(metadata.get("quickstart", {}), catalog, world_prompt_file) if catalog else None,
        )
    if not worlds:
        raise ValueError(f"No playable world definitions found in {worlds_dir}.")
    # The first world is used by clients without a prior selection.
    return dict(sorted(worlds.items(), key=lambda entry: not entry[1].is_default))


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
        world_id = next(iter(worlds))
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


def jev_cost_tier(settings: dict, *, npc: bool = False) -> str:
    key, label = ("npc_jev_cost_tier", "NPC") if npc else ("jev_cost_tier", "narration")
    tier = settings.get(key, "default")
    if tier not in ("default", "low", "medium", "high"):
        raise HTTPException(400, f"Choose Default, Low, Medium, or High for the {label} cost tier.")
    return tier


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

    inputs = json.dumps({"guidance": guidance}, ensure_ascii=False, indent=2)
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
        profile = yaml.safe_dump(
            {key: value for key, value in plot_essentials.items() if key != "context_scope"},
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
                f"Use these fields as player-character data. {opening} "
                f"Follow the conversation for subsequent travel.\n\n{profile.rstrip()}"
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
        # Rebuild role-labelled exchanges and their source metadata from the existing save.
        return f"{namespace}-adventure-v3-{world_id}-{story_id}"
    return f"{namespace}-world-{world_id}"


def queue_index(app: Starlette, job: IndexJob, *, report=None) -> None:
    queue = getattr(app.state, "hindsight_jobs", None)
    if queue is None or not job.sources:
        return
    key = (job.world_id, job.story_id)
    pending = app.state.hindsight_pending
    if key in pending:
        pending[key] = job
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
                    job.sources.values(),
                    scope="adventure" if job.story_id else "world", report=attempt.record_hindsight,
                )
        finally:
            queue.task_done()


async def ranked_context_sources(
    app: Starlette, world: World, story_id: str | None, conversation: list[dict[str, str]],
    memories: MemoryState | None, character_context, *, report,
) -> tuple[list[Source], str]:
    hindsight = getattr(app.state, "hindsight", None)
    if hindsight is None:
        raise HTTPException(503, "Hindsight is unavailable. Connect the Hindsight service and retry this turn.")
    catalog = getattr(app.state, "hindsight_catalogs", {}).get(world.id)
    if catalog is None:
        catalog = world_sources(world.references, world_id=world.id, scoped=bool(world.schools))
    adventure = adventure_sources(conversation, memories)
    profile, selected = character_context or ({}, {})
    scope_tags = ()
    if profile.get("context_scope") == "low":
        selected_school = next(iter(selected["schools"]))
        scope_tags = (WORLD_SHARED_TAG, school_tag(selected_school))
    eligible_catalog = (
        {key: source for key, source in catalog.items() if source.scope_tag in scope_tags}
        if scope_tags else catalog
    )
    opening = len(conversation) == 1 and bool(profile)
    starting_scene = ""
    if opening:
        starting_scene = profile["school"] if world.schools else ", ".join(
            profile[key] for key in ("starting_location", "faction", "race", "class")
        )
    query = recall_query(conversation, adventure.values(), starting_scene=starting_scene)
    world_bank = bank_id(app, world.id)
    if hindsight.needs_index(world_bank, catalog.values()):
        queue_index(app, IndexJob(world.id, None, 0, catalog), report=report)
    world_recall = hindsight.recall(
        world_bank, query, RECALL_CANDIDATE_TOKENS, scope="world", report=report,
        tags=tuple(source.recall_tag for source in eligible_catalog.values()),
    )
    adventure_ids = []
    if story_id:
        story_bank = bank_id(app, world.id, story_id)
        if hindsight.needs_index(story_bank, adventure.values()):
            queue_index(app, IndexJob(world.id, story_id, len(conversation) // 2, adventure), report=report)
        world_ids, adventure_ids = await asyncio.gather(
            world_recall,
            hindsight.recall(
                story_bank, query, RECALL_CANDIDATE_TOKENS, scope="adventure", report=report, tags=tuple(adventure),
            ),
        )
    else:
        world_ids = await world_recall
    if world_ids is None or adventure_ids is None:
        raise HTTPException(503, "Hindsight could not finish retrieving context. Retry this turn.")

    world_matches = (eligible_catalog[key] for key in world_ids if key in eligible_catalog)
    adventure_matches = (adventure[key] for key in adventure_ids if key in adventure)
    ranked = [
        source for pair in zip_longest(adventure_matches, world_matches)
        for source in pair if source is not None
    ]
    return ranked, "ready" if ranked else "empty"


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
        world.id: world_sources(world.references, world_id=world.id, scoped=bool(world.schools))
        for world in app.state.worlds.values()
    }
    async with httpx.AsyncClient(timeout=15) as hindsight_client, httpx.AsyncClient(
        headers={"Authorization": f"Bearer {load_api_key()}"},
        timeout=httpx.Timeout(90, connect=10),
    ) as client:
        app.state.openrouter = client
        if not url:
            yield
            return
        app.state.hindsight = Hindsight(hindsight_client, url, api_key)
        app.state.hindsight_jobs = asyncio.Queue(maxsize=16)
        app.state.hindsight_pending = {}
        index_worker = asyncio.create_task(run_index_worker(app))
        for world_id, catalog in app.state.hindsight_catalogs.items():
            queue_index(app, IndexJob(world_id, None, 0, catalog))
        try:
            yield
        finally:
            index_worker.cancel()
            await asyncio.gather(index_worker, return_exceptions=True)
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


def read_conversation(payload: dict, *, completed: bool = False) -> list[dict[str, str]]:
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
        conversation.append({"role": role, "content": content})
    return conversation


def restore_saved_history(conversation: list[dict], saved: list[dict]) -> list[dict]:
    """Keep server-owned turn metadata on the unchanged transcript prefix."""
    matching = 0
    for message, accepted in zip(conversation, saved):
        if (message["role"], message["content"]) != (accepted["role"], accepted["content"]):
            break
        matching += 1
    return [*saved[:matching], *conversation[matching:]]


async def list_worlds(request: Request) -> JSONResponse:
    worlds = []
    for world_id, world in request.app.state.worlds.items():
        entry = {"id": world_id, "name": world.name, "description": world.description}
        if world.image is not None:
            entry["image"] = world.image
        if world.schools:
            entry["creator"] = "school"
        if world.legacy_unscoped_storage:
            entry["legacy_unscoped_storage"] = True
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
    return JSONResponse({**options, "quickstart": world.quickstart}, headers={"Cache-Control": "no-store"})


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
    for section, record_id, record, _ in world.references:
        school_id = record.get("school_id")
        if section != "characters" or school_id not in grouped:
            continue
        role = record.get("role")
        year = record["cohort"] if role == "student" else role
        if year in SCHOOL_YEARS:
            grouped[school_id][year].append({**world_card_content(record), "id": record_id})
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
        raise HTTPException(503, f"{world.name} saves are temporarily unavailable.") from None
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
            history = restore_saved_history([*save["messages"][:start * 2], *messages], save["messages"])
            updated = await world.save_store.update(
                story_id, revision, history,
                [*save["contexts"][:start], *contexts],
            )
        except SaveConflict:
            raise HTTPException(409, "This adventure changed in another tab. Resume it again to load the saved version.") from None
        except SaveNotFound:
            raise HTTPException(404, "That adventure could not be found.") from None
        except SaveUnavailable:
            raise HTTPException(503, "The adventure could not be saved. Try again.") from None
        return JSONResponse({"revision": updated["revision"]}, headers={"Cache-Control": "no-store"})
    return JSONResponse(save, headers={"Cache-Control": "no-store"})


def resolve_adventure_character(world: World, payload: dict, saved: dict | None):
    if saved is not None:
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
    world: World, story_id: str, conversation: list[dict[str, str]], *, character_id: str | None = None,
) -> MemoryState | None:
    try:
        return await world.inner_self.load(story_id, conversation, character_id=character_id)
    except (OSError, ValueError) as error:
        LOGGER.warning("Could not load Inner Self memories (%s)", type(error).__name__)
        return None


async def queue_adventure_snapshot(
    app: Starlette, world: World, story_id: str, conversation: list[dict[str, str]], *, report=None
) -> None:
    if not getattr(app.state, "hindsight_jobs", None) or not conversation:
        return
    state = await load_memories(world, story_id, conversation)
    sources = adventure_sources(conversation, state)
    if app.state.hindsight.needs_index(bank_id(app, world.id, story_id), sources.values()):
        queue_index(app, IndexJob(world.id, story_id, len(conversation) // 2, sources), report=report)


def memory_report(
    state: MemoryState | None, *, status: str | None = None, scene_memory_failed: bool = False,
) -> dict:
    if state is None:
        return {"status": "unavailable", "characters": [], "thought_character_ids": []}
    report = {
        "status": status or state.status,
        "thought_character_ids": list(state.thought_character_ids),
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
    npc_cost_tier: str,
    catch_up_scene_memories: bool = False,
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
    scene_end = turn_number if turn_number % SCENE_MEMORY_INTERVAL == 0 and turn_number not in saved_scene_ends else None
    if scene_end is None and catch_up_scene_memories:
        scene_end = next((
            end for end in range(SCENE_MEMORY_INTERVAL, turn_number + 1, SCENE_MEMORY_INTERVAL)
            if end not in saved_scene_ends
        ), None)
    needs_npc_update = not current.recorded or current.status != "ready"
    if scene_end is None and not needs_npc_update:
        return memory_report(current)

    scene_prefix = conversation[:2 * scene_end] if scene_end is not None else []
    npc_update = scene_update = None
    async with asyncio.TaskGroup() as tasks:
        if needs_npc_update:
            npc_update = tasks.create_task(build_turn_memories(
                app.state.openrouter, app.state.model, conversation, world.references,
                player_name, prior.brains, prior.present,
                thought_words=thought_words, cost_tier=npc_cost_tier, completed_updates=current.turn_updates,
            ))
        if scene_end is not None:
            scene_update = tasks.create_task(build_scene_memory(
                app.state.openrouter, scene_prefix[-2 * SCENE_MEMORY_INTERVAL :], word_limit=scene_memory_words,
            ))

    turn = npc_update.result() if npc_update else MemoryTurn(current.present, {}, current.status)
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
    if scene_summary is None and (not needs_npc_update or (turn.status == "unavailable" and current.recorded)):
        return memory_report(current, scene_memory_failed=scene_memory_failed)
    try:
        state = await world.inner_self.save_turn(story_id, conversation, replace(turn, scene_summary=scene_summary))
    except (OSError, ValueError) as error:
        LOGGER.warning("Could not save Inner Self memories (%s)", type(error).__name__)
        return memory_report(current, status="unavailable", scene_memory_failed=scene_memory_failed or scene_summary is not None)
    return memory_report(state, scene_memory_failed=scene_memory_failed)


async def inner_self(request: Request) -> JSONResponse:
    check_request_origin(request)
    payload = await read_chat_payload(request)
    world = select_world(request.app, payload.get("world_id"))
    story_id = read_story_id(payload)
    conversation = read_conversation(payload, completed=True)
    refresh = payload.get("refresh", False)
    if not isinstance(refresh, bool):
        raise HTTPException(400, "Send a valid refresh preference.")
    if "character_id" in payload:
        character_id = payload["character_id"]
        if not is_character_id(character_id):
            raise HTTPException(400, "Send a valid character identifier.")
        if refresh:
            raise HTTPException(400, "Read character thought history without refreshing memories.")
        conversation = await current_school_transcript(world, story_id, conversation)
        state = await load_memories(world, story_id, conversation, character_id=character_id)
        if state is None:
            raise HTTPException(503, "Character thoughts could not be loaded. Try again.")
        return JSONResponse({"thought_history": [asdict(turn) for turn in state.thought_history]},
                            headers={"Cache-Control": "no-store"})
    if refresh:
        settings = payload.get("settings", {})
        thought_words = thought_word_limit(settings)
        scene_memory_words = scene_memory_word_limit(settings)
        npc_cost_tier = jev_cost_tier(settings, npc=True)
    character_context = None
    saved = await load_school_save(world, story_id) if world.schools else None
    if saved is not None:
        conversation = restore_saved_history(conversation, saved["messages"])
    if saved is not None or (refresh and conversation):
        character_context = resolve_adventure_character(world, payload, saved)
    if refresh and conversation:
        player_name = character_context[0]["name"] if character_context else None
        async with request.app.state.usage_log.record(
            operation="edit", world_id=world.id, story_id=story_id, turn_number=len(conversation) // 2,
        ) as attempt:
            prior = await load_memories(world, story_id, conversation[:-2])
            report = await update_memories(
                request.app, world, story_id, conversation, player_name, prior,
                thought_words=thought_words, scene_memory_words=scene_memory_words, npc_cost_tier=npc_cost_tier,
            )
            await queue_adventure_snapshot(
                request.app, world, story_id, conversation, report=attempt.record_hindsight,
            )
        report["usage"] = attempt.report
    else:
        report = memory_report(await load_memories(world, story_id, conversation))
        await queue_adventure_snapshot(request.app, world, story_id, conversation)
    return JSONResponse(report, headers={"Cache-Control": "no-store"})


async def current_school_transcript(world: World, story_id: str, conversation: list[dict]) -> list[dict]:
    if not world.schools:
        return conversation
    saved = (await load_school_save(world, story_id))["messages"]
    if restore_saved_history(conversation, saved) != saved:
        raise HTTPException(409, "This adventure changed in another tab. Resume it again to load the saved version.")
    return saved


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

    conversation = await current_school_transcript(world, story_id, conversation)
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
        if await current_school_transcript(world, story_id, conversation) != conversation:
            raise HTTPException(409, "This adventure changed in another tab. Resume it again to load the saved version.")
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


def narration_payload(model: str, messages: list[dict[str, str]], *, cost_tier: str) -> dict:
    return {
        "model": model,
        "messages": messages,
        "plugins": chat_plugins(model, cost_tier),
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
    narration_cost_tier = jev_cost_tier(settings)
    npc_cost_tier = jev_cost_tier(settings, npc=True)
    retrieval_limit = retrieval_context_limit(settings)
    thought_words = thought_word_limit(settings)
    scene_memory_words = scene_memory_word_limit(settings)
    saved = await load_school_save(world, story_id) if world.schools else None
    character_context = resolve_adventure_character(world, payload, saved)
    memory_history = restore_saved_history(conversation, saved["messages"]) if saved is not None else conversation
    revision = retry_section(payload["retry"]) if "retry" in payload else None
    app = request.app
    required = build_system_sections(world, character_context, narration=narration)
    if revision:
        required.append(revision)
    layers = prompt_layers(world)
    async def turn_events(stream: bool) -> AsyncGenerator[dict, None]:
        async with app.state.usage_log.record(
            operation="retry" if revision else "turn", world_id=world.id,
            story_id=story_id, turn_number=(len(conversation) + 1) // 2,
        ) as attempt:
            memories = await load_memories(world, story_id, memory_history[:-1]) if story_id else None
            ranked, retrieval = await ranked_context_sources(
                app, world, story_id, memory_history, memories, character_context,
                report=attempt.record_hindsight,
            )
            prompt = pack_prompt(required, conversation, ranked, retrieval_limit, layers=layers)
            model_payload = narration_payload(app.state.model, prompt.messages, cost_tier=narration_cost_tier)
            if stream:
                async with aclosing(narrate_stream(app.state.openrouter, model_payload)) as parts:
                    async for part in parts:
                        if isinstance(part, str):
                            yield {"type": "delta", "text": part}
                        else:
                            content, result = part
                yield {"type": "finalizing"}
            else:
                content, result = await narrate(app.state.openrouter, model_payload)
            model = result.get("model")
            usage = result.get("usage")
            reply = {"role": "assistant", "content": content}
            response_body = {
                "type": "done",
                "message": reply,
                "context": {
                    "model": model if isinstance(model, str) and model.strip() else app.state.model,
                    "prompt_tokens": reported_tokens(usage, "prompt_tokens"),
                    "completion_tokens": reported_tokens(usage, "completion_tokens"),
                    "sections": prompt.sections,
                    "adventure_indices": prompt.adventure_indices,
                    "retrieval_limit": retrieval_limit,
                    "estimated_retrieval_tokens": prompt.estimated_retrieval_tokens,
                    "estimated_input_tokens": prompt.estimated_input_tokens,
                    "retrieval": retrieval,
                },
            }
            if story_id:
                player_name = character_context[0]["name"] if character_context else None
                completed = [*memory_history, reply]
                response_body["inner_self"] = await update_memories(
                    app, world, story_id, completed, player_name, memories,
                    thought_words=thought_words, scene_memory_words=scene_memory_words, npc_cost_tier=npc_cost_tier,
                    catch_up_scene_memories=revision is None,
                )
                await queue_adventure_snapshot(app, world, story_id, completed, report=attempt.record_hindsight)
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
        PUBLIC_DIR / filename,
        media_type=media_type,
        headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"},
    )


async def serve_world_artwork(request: Request) -> FileResponse:
    if "world_id" in request.path_params:
        world = select_world(request.app, request.path_params["world_id"])
    else:
        world = next((w for w in request.app.state.worlds.values() if w.image == request.url.path), None)
    if world is None or world.image_path is None:
        raise HTTPException(404, "That artwork is not available.")
    path = world.image_path
    if path.resolve() != path or not path.is_file():
        raise HTTPException(404, "That artwork is not available.")
    return FileResponse(
        path,
        media_type=ARTWORK_TYPES[path.suffix.lower()],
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
        Route("/api/worlds/{world_id}/artwork", serve_world_artwork, methods=["GET"]),
        Route("/api/character-options", character_options, methods=["GET"]),
        Route("/api/worlds/{world_id}/roster", school_roster, methods=["GET"]),
        Route("/api/worlds/{world_id}/saves", school_saves, methods=["GET", "POST"]),
        Route("/api/worlds/{world_id}/saves/{story_id}", school_save, methods=["GET", "PUT"]),
        Route("/{filename}", serve_world_artwork, methods=["GET"]),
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

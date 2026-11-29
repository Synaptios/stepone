"""Transcript-bound observations and their character-facing projections."""

import json
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from hashlib import sha256


PLAYER_ID = "player"
CHARACTER_ID = re.compile(r"[a-zA-Z0-9_.-]{1,128}")
OBSERVATION_STATUSES = {"ready", "partial", "unavailable"}
EVENT_KINDS = {"action", "outcome", "perception", "statement", "record"}
ACQUISITION_MODES = {
    "acted", "said", "saw", "heard", "read", "received", "used_ability", "felt", "remembered", "experienced",
}
MESSAGES = ("previous_scene", "player_action", "narrated_scene")
CURRENT_MESSAGES = MESSAGES[1:]
MAX_EVENTS = 64
MAX_GRANTS = 64
MAX_EVIDENCE_SPANS = 4
MAX_TEXT = 1600
MAX_NAME = 120


@dataclass(frozen=True)
class Identity:
    name: str
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class SourceSpan:
    message: str
    start: int
    end: int


@dataclass(frozen=True)
class ObservationGrant:
    character_id: str
    via: str
    evidence: tuple[SourceSpan, ...]
    perceived_source: str | None = None


@dataclass(frozen=True)
class ObservationEvent:
    id: str
    kind: str
    actor: str | None
    content: str
    source: SourceSpan
    grants: tuple[ObservationGrant, ...]


@dataclass(frozen=True)
class ObservationCapture:
    status: str
    events: tuple[ObservationEvent, ...] = ()
    rejected_grants: int = 0


@dataclass(frozen=True)
class ScopedObservation:
    kind: str
    via: str
    content: str
    source: str | None = None


def _text(value: object, limit: int, *, multiline: bool = False) -> bool:
    return (
        isinstance(value, str) and bool(value.strip()) and len(value) <= limit
        and all(
            (multiline and char in "\r\n\t") or unicodedata.category(char) not in {"Cc", "Cs"}
            for char in value
        )
    )


def is_character_id(value: object) -> bool:
    return isinstance(value, str) and CHARACTER_ID.fullmatch(value) is not None


def observation_event_id(turn_key: str, kind: str, source: SourceSpan) -> str:
    anchor = f"{turn_key}:{kind}:{source.message}:{source.start}:{source.end}".encode("ascii")
    return sha256(b"stepone-observation-v1\0" + anchor).hexdigest()


def observation_grant_id(event_id: str, character_id: str, via: str) -> str:
    anchor = f"{event_id}:{character_id}:{via}".encode("ascii")
    return sha256(b"stepone-observation-grant-v1\0" + anchor).hexdigest()


def _span_order(span: SourceSpan) -> tuple[int, int, int]:
    return MESSAGES.index(span.message), span.start, span.end


def _event_order(event: ObservationEvent) -> tuple[int, int, int, str]:
    return (*_span_order(event.source), event.kind)


def _find_span(
    source: object, scene: Mapping[str, str], messages: tuple[str, ...],
    numbered: Mapping[int, SourceSpan],
) -> SourceSpan | None:
    if type(source) is int or (isinstance(source, dict) and "span" in source):
        index = source if type(source) is int else source["span"]
        span = numbered.get(index) if type(index) is int else None
        if span is None or span.message not in messages:
            return None
        text = source_text(scene, span)
        if type(source) is int:
            return span if _text(text, MAX_TEXT, multiline=True) else None
        quote = source.get("quote")
        if source.keys() != {"span", "quote"} or not _text(quote, MAX_TEXT, multiline=True):
            return None
        start = text.find(quote)
        if start == -1 or text.find(quote, start + 1) != -1:
            return None
        return SourceSpan(span.message, span.start + start, span.start + start + len(quote))
    if isinstance(source, dict):
        message = source.get("message")
        if message not in messages:
            return None
        messages = (message,)
        quote = source.get("quote")
    else:
        quote = source
    if not _text(quote, MAX_TEXT, multiline=True):
        return None
    found = []
    for message in messages:
        text = scene.get(message, "")
        start = text.find(quote)
        if start != -1:
            if text.find(quote, start + 1) != -1:
                return None
            found.append(SourceSpan(message, start, start + len(quote)))
    return found[0] if len(found) == 1 else None


def source_text(scene: Mapping[str, str], span: SourceSpan) -> str:
    """Read an internal span for validation. Use projections in actor-facing callers."""
    return scene[span.message][span.start:span.end]


def _source_label_supported(
    label: str, evidence: Iterable[SourceSpan], scene: Mapping[str, str], actor: str | None,
) -> bool:
    if label == PLAYER_ID and actor == PLAYER_ID:
        # Player actions and second-person narration can identify the acting player without a name.
        if any(
            re.match(r"\s*I\b" if span.message == "player_action" else r"\s*you\b",
                     source_text(scene, span), re.IGNORECASE)
            for span in evidence if span.message in CURRENT_MESSAGES
        ):
            return True
    pattern = re.compile(rf"(?<!\w){re.escape(label.casefold())}(?!\w)")
    return any(pattern.search(source_text(scene, span).casefold()) for span in evidence)


def _validate_grant(
    raw: object, scene: Mapping[str, str], actor: str | None, resolve: Callable[[str], str | None],
    source: SourceSpan, numbered: Mapping[int, SourceSpan],
) -> tuple[ObservationGrant | None, bool]:
    if not isinstance(raw, dict) or not _text(raw.get("character"), MAX_NAME):
        return None, True
    character_id = resolve(raw["character"])
    via = raw.get("via")
    if not is_character_id(character_id) or not isinstance(via, str) or via not in ACQUISITION_MODES:
        return None, True
    if via in {"acted", "said", "remembered"} and character_id != actor:
        return None, True
    evidence = raw.get("evidence")
    evidence = evidence if isinstance(evidence, list) else [evidence]
    if not evidence or len(evidence) > MAX_EVIDENCE_SPANS:
        return None, True
    spans = [source if item == "source" else _find_span(item, scene, MESSAGES, numbered) for item in evidence]
    if any(span is None for span in spans) or all(span.message == "previous_scene" for span in spans):
        return None, True
    spans = tuple(sorted(set(spans), key=_span_order))
    perceived = raw.get("perceived_source")
    unsupported_attribution = perceived is not None and (
        not _text(perceived, MAX_NAME) or not _source_label_supported(perceived, spans, scene, actor)
    )
    return ObservationGrant(character_id, via, spans, None if unsupported_attribution else perceived), unsupported_attribution


def validate_capture(
    turn_key: str, scene: Mapping[str, str], events: object, resolve_character: Callable[[str], str | None],
    *, truncated: bool = False, numbered: Mapping[int, SourceSpan] | None = None,
) -> ObservationCapture:
    """Resolve identities and exact evidence spans before the caller adjudicates access."""
    if not isinstance(events, list):
        return ObservationCapture("unavailable")
    accepted = ObservationCapture("partial")
    rejected = max(0, len(events) - MAX_EVENTS)
    numbered = numbered or {}
    for raw in events[:MAX_EVENTS]:
        if not isinstance(raw, dict):
            rejected += 1
            continue
        kind, content = raw.get("kind"), raw.get("content")
        source = _find_span(raw.get("source"), scene, CURRENT_MESSAGES, numbered)
        if "content" not in raw and source is not None:
            content = source_text(scene, source)
        grants = raw.get("recipients")
        raw_actor = raw.get("actor")
        actor = resolve_character(raw_actor) if _text(raw_actor, MAX_NAME) else None
        if (
            not isinstance(kind, str) or kind not in EVENT_KINDS or not _text(content, MAX_TEXT, multiline=True)
            or source is None or not isinstance(grants, list) or not grants
            or (raw_actor is not None and not is_character_id(actor))
            or content not in source_text(scene, source)
        ):
            rejected += 1
            continue
        unique = {}
        rejected += max(0, len(grants) - MAX_GRANTS)
        for raw_grant in grants[:MAX_GRANTS]:
            grant, invalid = _validate_grant(raw_grant, scene, actor, resolve_character, source, numbered)
            rejected += invalid
            if grant is None:
                continue
            key = (grant.character_id, grant.via)
            previous = unique.get(key)
            if previous is not None and previous != grant:
                rejected += previous.perceived_source != grant.perceived_source
                grant = _merge_grant(previous, grant)
            unique[key] = grant
        if unique:
            event = ObservationEvent(
                observation_event_id(turn_key, kind, source), kind, actor, content, source,
                tuple(unique[key] for key in sorted(unique)),
            )
            accepted = merge_captures(accepted, ObservationCapture("partial", (event,)))
            rejected += accepted.rejected_grants
    return ObservationCapture("partial" if rejected or truncated else "ready", accepted.events, rejected)


def _merge_grant(previous: ObservationGrant, new: ObservationGrant) -> ObservationGrant:
    ordered = sorted(set(previous.evidence + new.evidence), key=lambda span: (
        span.message == "previous_scene", _span_order(span),
    ))
    evidence = tuple(sorted(ordered[:MAX_EVIDENCE_SPANS], key=_span_order))
    source = previous.perceived_source if previous.perceived_source == new.perceived_source else None
    return replace(previous, evidence=evidence, perceived_source=source)


def merge_captures(
    previous: ObservationCapture | None, new: ObservationCapture | None,
) -> ObservationCapture | None:
    if new is None or (previous is not None and previous.status == "ready"):
        return previous
    if previous is None:
        return new
    if new.status == "unavailable":
        return previous

    by_id = {event.id: event for event in previous.events}
    conflicts = 0
    for event in new.events:
        old = by_id.get(event.id)
        if old is None:
            if len(by_id) == MAX_EVENTS:
                conflicts += 1
            else:
                by_id[event.id] = event
            continue
        if (old.kind, old.actor, old.content, old.source) != (event.kind, event.actor, event.content, event.source):
            conflicts += 1
            continue
        grants = {(grant.character_id, grant.via): grant for grant in old.grants}
        for grant in event.grants:
            key = (grant.character_id, grant.via)
            prior_grant = grants.get(key)
            if prior_grant is not None:
                conflicts += prior_grant.perceived_source != grant.perceived_source
                grant = _merge_grant(prior_grant, grant)
            elif len(grants) == MAX_GRANTS:
                conflicts += 1
                continue
            grants[key] = grant
        by_id[event.id] = replace(old, grants=tuple(grants[key] for key in sorted(grants)))

    events = tuple(sorted(by_id.values(), key=_event_order))
    rejected = new.rejected_grants + conflicts
    return ObservationCapture("partial" if conflicts else new.status, events, rejected)


def project_observations(
    events: Iterable[ObservationEvent], character_id: str,
) -> tuple[ScopedObservation, ...]:
    return tuple(
        ScopedObservation(event.kind, grant.via, event.content, grant.perceived_source)
        for event in events
        for grant in event.grants
        if grant.character_id == character_id
    )


def observation_basis(
    projected: Iterable[ScopedObservation], *, prior_thoughts: Mapping[str, str] | None = None,
) -> str:
    encoded = json.dumps(
        {"observations": [asdict(row) for row in projected], "prior_thoughts": prior_thoughts or {}},
        ensure_ascii=True, sort_keys=True, separators=(",", ":"),
    ).encode("ascii")
    return sha256(b"stepone-scoped-thought-v1\0" + encoded).hexdigest()


def write_capture(capture: ObservationCapture) -> dict:
    return {
        "status": capture.status,
        "rejected_grants": capture.rejected_grants,
        "events": [
            {
                "id": event.id, "kind": event.kind, "actor": event.actor,
                "content": event.content, "source": asdict(event.source),
                "grants": [
                    {
                        "id": observation_grant_id(event.id, grant.character_id, grant.via),
                        "character_id": grant.character_id, "via": grant.via,
                        "evidence": [asdict(span) for span in grant.evidence],
                        "perceived_source": grant.perceived_source,
                    }
                    for grant in event.grants
                ],
            }
            for event in capture.events
        ],
    }


def _read_span(record: object, messages: tuple[str, ...]) -> SourceSpan:
    if not isinstance(record, dict):
        raise ValueError("Invalid observation span.")
    message, start, end = record.get("message"), record.get("start"), record.get("end")
    if message not in messages or type(start) is not int or type(end) is not int or not 0 <= start < end:
        raise ValueError("Invalid observation span.")
    return SourceSpan(message, start, end)


def _read_grant(record: object, actor: str | None, event_id: str) -> ObservationGrant:
    if not isinstance(record, dict):
        raise ValueError("Invalid observation grant.")
    character_id, via, evidence, source = (
        record.get(key) for key in ("character_id", "via", "evidence", "perceived_source")
    )
    if not (
        is_character_id(character_id) and isinstance(via, str) and via in ACQUISITION_MODES
        and isinstance(evidence, list) and 0 < len(evidence) <= MAX_EVIDENCE_SPANS
        and (source is None or _text(source, MAX_NAME))
        and (via not in {"acted", "said", "remembered"} or character_id == actor)
    ):
        raise ValueError("Invalid observation grant.")
    if "id" in record and record["id"] != observation_grant_id(event_id, character_id, via):
        raise ValueError("Invalid observation grant identifier.")
    spans = tuple(_read_span(span, MESSAGES) for span in evidence)
    if len(set(spans)) != len(spans) or all(span.message == "previous_scene" for span in spans):
        raise ValueError("Invalid observation evidence.")
    return ObservationGrant(character_id, via, tuple(sorted(spans, key=_span_order)), source)


def read_capture(turn_key: str, record: object) -> ObservationCapture:
    if not isinstance(record, dict):
        raise ValueError("Invalid observation capture.")
    status, rejected, events = record.get("status"), record.get("rejected_grants", 0), record.get("events")
    if not (
        isinstance(status, str) and status in OBSERVATION_STATUSES and type(rejected) is int and rejected >= 0
        and isinstance(events, list) and len(events) <= MAX_EVENTS
        and (status != "unavailable" or not events)
    ):
        raise ValueError("Invalid observation capture.")

    decoded = {}
    for event in events:
        if not isinstance(event, dict):
            raise ValueError("Invalid observation event.")
        event_id, kind, actor, content, grants = (
            event.get(key) for key in ("id", "kind", "actor", "content", "grants")
        )
        source = _read_span(event.get("source"), CURRENT_MESSAGES)
        if not (
            isinstance(kind, str) and kind in EVENT_KINDS and (actor is None or is_character_id(actor))
            and _text(content, MAX_TEXT, multiline=True) and isinstance(grants, list) and 0 < len(grants) <= MAX_GRANTS
            and event_id == observation_event_id(turn_key, kind, source) and event_id not in decoded
        ):
            raise ValueError("Invalid observation event.")
        recipients = tuple(_read_grant(grant, actor, event_id) for grant in grants)
        if len({(grant.character_id, grant.via) for grant in recipients}) != len(recipients):
            raise ValueError("Duplicate observation grant.")
        recipients = tuple(sorted(recipients, key=lambda grant: (grant.character_id, grant.via)))
        decoded[event_id] = ObservationEvent(event_id, kind, actor, content, source, recipients)
    return ObservationCapture(status, tuple(sorted(decoded.values(), key=_event_order)), rejected)


def check_capture_spans(capture: ObservationCapture, scene: Mapping[str, str]) -> None:
    for event in capture.events:
        for span in (event.source, *(span for grant in event.grants for span in grant.evidence)):
            if span.end > len(scene.get(span.message, "")) or not source_text(scene, span).strip():
                raise ValueError("Observation span is outside its transcript.")
        if event.content not in source_text(scene, event.source):
            raise ValueError("Observation content is outside its source span.")
        if any(
            grant.perceived_source is not None
            and not _source_label_supported(grant.perceived_source, grant.evidence, scene, event.actor)
            for grant in event.grants
        ):
            raise ValueError("Observation attribution is outside its audience evidence.")

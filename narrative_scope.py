"""Project a player turn into the information its dialogue writers can use."""

from dataclasses import dataclass
from functools import lru_cache
import json
import re


_SPEECH = r"(?:ask|tell|say|reply|answer|call|shout|yell|whisper|murmur|speak|greet|thank|address)(?:s|ed)?"
_VISIBLE = (
    r"(?:stand|sit|step|walk|run|move|turn|look|glance|nod|shake|smile|frown|wave|point|raise|lower|"
    r"set|put|pick|take|hold|open|close|reach|lean|enter|leave|follow|approach|head|go|climb|"
    r"return|drive|hurry|jog|pace|knock|draw|drop|back|press)"
)
_OBJECT = r"(?:hand|offer|show)"
_CONTACT_MODE = (
    r"(?P<mind>telepathically|(?:via|through|by)\s+(?:telepathy|(?:a\s+)?mind[- ]link))|"
    r"(?P<radio>(?:over|on|by|via|through)\s+(?:(?:the|my|a)\s+)?(?:radio|comms|walkie[- ]talkie))|"
    r"(?P<private>privately|in private|under my breath)"
)
_PRIVATE = re.compile(
    r"\b(?:silent(?:ly)?|secret(?:ly)?|internally|privately|unspoken|unseen|unnoticed|alone|hidden|"
    r"think(?:ing)?|recall(?:ing)?|remember(?:ing)?|recollect(?:ing)?|wonder(?:ing)?|"
    r"decid(?:e|ing)|imagin(?:e|ing)|intend(?:ing)?|realiz(?:e|ing)|suspect(?:ing)?|"
    r"plan(?:ning)?|consider(?:ing)?|mind[- ]?(?:read|link|meld)|telepath\w*|"
    r"in my (?:mind|head)|to myself|under my breath|out of (?:sight|earshot)|behind closed doors|"
    r"without (?:being seen|speaking))\b",
    re.IGNORECASE,
)
_QUOTED = re.compile(r'"[^"\n]*"|“[^”\n]*”|‘[^’\n]*’')
_SENTENCE_SUBJECT = re.compile(r"\s+(?:I|we)\s+", re.IGNORECASE)
_SPLIT = re.compile(
    r"[\n;]+|(?<=[.!?])\s+|,\s+(?=(?:I|we)\s+)|,?\s+(?:and then|and|then|but|while|as)\s+"
    rf"(?=(?:(?:I|we)\s+)?(?:{_SPEECH}|{_VISIBLE}|{_OBJECT}|read|think|remember|recall|wonder|decide|imagine|"
    r"try|attempt|radio|message|text|dm|contact|send|silently|secretly|privately|telepathically)\b)",
    re.IGNORECASE,
)
_LEAD = r"^\s*(?:(?:I|we)\s+)?(?:(?:then|now|aloud|out loud)\s+)*"
_CONTACT = re.compile(
    _LEAD + r"(?:(?:try|attempt)\s+to\s+)?(?:(?P<mode>telepathically|privately)\s+|"
    r"use\s+(?P<tool>telepathy|(?:the|my|a)\s+radio)\s+to\s+)?"
    r"(?:(?P<send>send\s+a\s+(?:private\s+|direct\s+)?message\s+to)|"
    r"(?P<verb>reach out|reach|contact|connect|radio|message|text|dm|call|whisper|murmur|speak|talk|tell|say|ask|signal|send)"
    r"(?:\s+(?:to|with))?)\s+",
    re.IGNORECASE,
)
_CONTACT_SUFFIX = re.compile(rf"^\s+(?:{_CONTACT_MODE})\b", re.IGNORECASE)
_CONTACT_CHANNEL = re.compile(rf"\b(?:{_CONTACT_MODE})\b", re.IGNORECASE)
_TEXT_SUFFIX = re.compile(r"^\s+a\s+(?:private\s+|direct\s+)?message\b", re.IGNORECASE)
_SAY = re.compile(_LEAD + rf"(?P<verb>{_SPEECH})\b(?:\s+(?:aloud|out loud)\b)?(?:\s+to\b)?\s*", re.IGNORECASE)
_ACT = re.compile(_LEAD + rf"{_VISIBLE}\b", re.IGNORECASE)
_OBJECT_ACT = re.compile(_LEAD + rf"{_OBJECT}\b\s*", re.IGNORECASE)
_PHYSICAL_OBJECT = re.compile(
    r"(?:a|an|the|my|our)\s+(?:hands?|palms?|bag|backpack|book|notebook|note|letter|cup|glass|"
    r"box|case|seat|badge|ticket|card|coin|wallet|phone|key|keys|paper|envelope|folder|bottle|pen)\b",
    re.IGNORECASE,
)
_RELAYS = re.compile(r"^\s+to\s+(?:tell|show|explain to|speak to|say to)\s+", re.IGNORECASE)
_JOIN_TARGET = re.compile(r"\s*(?:,\s*(?:and\s+)?|\s+and\s+)\s*", re.IGNORECASE)
_RESTRICTED_SPEECH = re.compile(r"(?:whisper|murmur)(?:s|ed)?", re.IGNORECASE)
_PUBLIC_SPEECH = re.compile(r"\b(?:aloud|out loud|shout|yell)(?:s|ed)?\b", re.IGNORECASE)
_ORDINARY_SPEECH = re.compile(r"(?:say|ask|answer|reply|shout|yell)(?:s|ed)?", re.IGNORECASE)
_SPEECH_END = re.compile(r"[.!?\s]*$")
_QUOTE_DELIMITER = re.compile(r"[,:\s]*$")
_SPEECH_TAG = r"(?:says?|said|asks?|asked|tells?|told|answers?|answered|reply|replies|replied|shouts?|shouted)"
_CLAUSE_START = r"(?:^|(?<=[.!?])[ \t]+|\n)[ \t]*"
_SCENE_SPLIT = re.compile(r"\r?\n+|(?<=[.!?])[ \t]+")
_SCENE_CUT = re.compile(
    r"^(?:in another (?:room|place)|elsewhere|meanwhile|later (?:that|the)|the next (?:day|morning|night)|"
    r"cut to|you (?:leave\b|enter\b|(?:walk|step|go|head) (?:into|out|away|upstairs|downstairs)\b))",
    re.IGNORECASE,
)
_SCENE_ACT = re.compile(
    r"(?:stands?|sits?|rises?|steps?|walks?|moves?|turns?|looks?|glances?|nods?|shakes?|smiles?|"
    r"frowns?|waves?|points?|raises?|lowers?|sets?|puts?|takes?|holds?|opens?|closes?|reaches?|"
    r"leans?|leaned|enters?|leaves?|follows?|approaches?|heads?|folds?|draws?|laughs?|blinks?|grips?|"
    r"rests?|pulls?|pushes?|settles?|shifts?|tilts?|inhales?|exhales?|breathes?|crosses?|sweeps?)\b",
    re.IGNORECASE,
)
_SCENE_EXIT = re.compile(r"(?:leaves?|exits?)\b(?:[.!?]|\s+(?:the (?:room|hall|gym)|through|by)\b)|(?:walks?|steps?) out\b", re.I)
_SCENE_ARRIVAL = re.compile(r"(?:arrive(?:s|d)?|enter(?:s|ed)?|(?:walks?|steps?) (?:in|through|into))\b", re.I)
_SCENE_LOCATION = re.compile(
    r"(?:the|a|an) (?:room|hallway|corridor|atrium|gym|courtyard|classroom|table|door|window|floor|"
    r"ceiling|walls?|lights?|bell|chairs?|stairs?)\s+(?:is|are|sits?|stands?|opens?|closes?|"
    r"flickers?|dims?|shines?|rings?|glows?|rattles?|creaks?|falls?|goes?|grows?)\b",
    re.IGNORECASE,
)
_SCENE_LIMIT = re.compile(
    r"\b(?:on (?:the|a) (?:phone|screen|radio|monitor)|in (?:the|a) (?:reflection|mirror|photo|picture)|"
    r"through the (?:phone|radio|wall|speaker)|over (?:the|a) (?:phone|radio|speaker)|"
    r"from (?:another|the other) room|offscreen|voice-over|only you|nobody else|whispers?|murmurs?|"
    r"(?:thought|memory) of|reminded|imagined|wished|had once|used to)\b",
    re.IGNORECASE,
)
_SCENE_BARRIER = re.compile(
    r"\b(?:the room is empty|you are (?:left )?alone|out of (?:earshot|sight)|"
    r"(?:a|the) door (?:shuts|closes) between)\b", re.IGNORECASE,
)
_PHYSICAL_ASIDE = re.compile(r"\b(?:when|feeling|reminded|thinking|believing|wanting|wishing|remembered|hoped)\b", re.I)
_ACTION_ASIDE = re.compile(
    r"[:()]|\b(?:because|since|while|so that|in order to|as if|which|who|whose|where|knowing|hoping)\b",
    re.IGNORECASE,
)
_LIST_ITEM = r"(?:[\w'’-]+\s+){0,3}[\w'’-]+"
_PUBLIC_LIST = re.compile(rf"(?:,\s*{_LIST_ITEM})+(?:,\s*|\s+)(?:and|or)\s+{_LIST_ITEM}[.!?]?\s*$", re.IGNORECASE)
_STAGING = re.compile(r"^\s*(?:with\s+)?", re.IGNORECASE)
_NEARBY = re.compile(
    r"\s+(?:(?:is|are|stand|stands|standing|sit|sits|sitting)\s+)*(?:here|nearby|within earshot|"
    r"(?:beside|next to|across from|in front of)\s+(?:me|us|you|each other)|at (?:the|our) table)[.!]?\s*",
    re.IGNORECASE,
)
_DEPART = re.compile(
    _LEAD + r"(?:leave|enter|(?:head|go|return|drive|hurry|jog|walk|run|step|climb)\s+"
    r"(?:to|into|out|away|upstairs|downstairs))\b",
    re.IGNORECASE,
)
_OOC = re.compile(r"^\s*(?:\[|\(|ooc\b|out of character\b|author(?:'s)? note\b)", re.IGNORECASE)
_CONTINUE = re.compile(r"\s*(?:continue|go on|i wait)[.!]?\s*", re.IGNORECASE)
_OPENING = re.compile(r"\s*Begin the adventure (?:at|in) [^\n]+[.!]\s*", re.IGNORECASE)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]")

_WAIT = "Continue from the observable scene and let the world respond."


@dataclass(frozen=True)
class TurnPlan:
    speakers: tuple[str, ...]
    current: str
    speaker_names: tuple[str, ...] = ()
    receiver: str | None = None
    receiver_name: str | None = None
    receiver_current: str = ""
    departed: bool = False

    @property
    def owner(self) -> str | None:
        return self.speakers[0] if len(self.speakers) == 1 else None


@dataclass(frozen=True)
class Handoff:
    prose: str
    cue: str | None
    status: str
    speaker: str
    recipient: str

    @property
    def spoken_line(self) -> str | None:
        if self.cue is None:
            return None
        return f'{self.speaker} says to {self.recipient}, "{self.cue}"'

    @property
    def rendered_prose(self) -> str:
        line = self.spoken_line
        return f"{self.prose}\n\n{line}" if line else self.prose


@dataclass(frozen=True)
class _Fragment:
    text: str
    targets: tuple[str, ...] = ()
    restricted: bool = False
    receiver: str | None = None


@dataclass(frozen=True)
class AttributedSpeech:
    speaker: str
    label: str
    quote: str
    clause: str
    addressee: str | None
    start: int
    end: int
    quote_start: int
    quote_end: int


@dataclass(frozen=True)
class SceneExcerpt:
    turn: int
    text: str
    kind: str
    audience: frozenset[str]


def _identity_index(references, memories):
    names = {}
    aliases = {}
    for section, character, record, _ in references:
        if section == "characters":
            names[character] = record["name"]
            aliases[character] = (record["name"], *record.get("aliases", ()))

    if memories:
        for character, identity in memories.identities.items():
            names.setdefault(character, identity.name)
            aliases[character] = (*aliases.get(character, ()), identity.name, *identity.aliases)

    by_name = {}
    for character, labels in aliases.items():
        for label in labels:
            by_name.setdefault(label.casefold(), set()).add(character)
    return names, {label: next(iter(ids)) for label, ids in by_name.items() if len(ids) == 1}


@lru_cache(maxsize=16)
def _target_pattern(labels: tuple[str, ...]) -> re.Pattern:
    names = "|".join(re.escape(label) for label in labels)
    return re.compile(rf"(?:{names})(?![\w'’])", re.IGNORECASE)


def _known_target(text: str, aliases: dict[str, str]) -> tuple[str, str] | None:
    if aliases and (match := _target_pattern(tuple(aliases)).match(text)):
        if (character := aliases.get(match[0].casefold())) is not None:
            return character, text[match.end():]
    return None


@lru_cache(maxsize=16)
def _attribution_patterns(labels: tuple[str, ...]):
    names = "|".join(re.escape(label) for label in labels)
    tag = (
        rf"(?P<label>{names})[ \t]+(?:then[ \t]+)?{_SPEECH_TAG}\b"
        rf"(?:[ \t]+(?:to[ \t]+)?(?P<recipient>you|{names}))?"
    )
    before = re.compile(rf"{_CLAUSE_START}(?P<tag>{tag})[ \t]*[,:]?[ \t]*\Z", re.IGNORECASE)
    after = re.compile(rf"[ \t]*,?[ \t]+(?P<tag>{tag})[ \t]*(?:[.!?](?=\s|$)|(?=[,\r\n]|\Z))", re.IGNORECASE)
    return before, after


def attributed_scene_speech(text: str, aliases: dict[str, str]) -> tuple[AttributedSpeech, ...]:
    """Parse exact, explicitly attributed ordinary speech without entering nested quotations."""
    if not aliases:
        return ()
    labels = tuple(sorted(aliases, key=lambda label: (-len(label), label)))
    before, after = _attribution_patterns(labels)
    masked = _QUOTED.sub(_mask_sentence_quote, text)
    result = []
    for quote in _QUOTED.finditer(text):
        start, end = quote.span()
        if start + 2 >= end or not quote[0][1:-1].strip():
            continue
        tag = before.search(masked, 0, start)
        if tag:
            clause_start, clause_end = tag.start("tag"), end
            # A suffix can move an otherwise audible line onto a private channel.
            suffix = text[end:]
            ended = re.match(r"[ \t]*(?:[.!?](?=\s|$)|\r?\n|\Z)", suffix)
            next_sentence = quote[0][-2] in ".!?" and re.match(r"[ \t]+[A-Z]", suffix)
            if not ended and not next_sentence:
                continue
        else:
            lead = masked[:start]
            sentence_start = not lead.strip() or lead.rstrip().endswith((".", "!", "?")) or re.search(r"\n[ \t]*\Z", lead)
            tag = after.match(masked, end) if sentence_start else None
            if not tag:
                continue
            clause_start, clause_end = start, tag.end()
            if _unsafe_attribution_suffix(masked[clause_end:]):
                continue
        label = text[tag.start("label"):tag.end("label")]
        speaker = aliases.get(label.casefold())
        if speaker is None:
            continue
        recipient = tag["recipient"]
        addressee = ("player" if recipient.casefold() == "you" else aliases.get(recipient.casefold())) if recipient else None
        if recipient and addressee is None:
            continue
        result.append(AttributedSpeech(
            speaker, label, quote[0][1:-1], text[clause_start:clause_end],
            addressee, clause_start, clause_end, start + 1, end - 1,
        ))
    return tuple(result)


def _mask_sentence_quote(match: re.Match) -> str:
    quote = match[0]
    return "\0" * (len(quote) - 1) + (quote[-2] if len(quote) > 2 and quote[-2] in ".!?" else "\0")


def _unsafe_attribution_suffix(suffix: str) -> bool:
    if not suffix.startswith(","):
        return False
    modifier = _SCENE_SPLIT.split(suffix, maxsplit=1)[0]
    return bool(_PRIVATE.search(modifier) or _SCENE_LIMIT.search(modifier) or _CONTACT_CHANNEL.search(modifier)
                or re.search(r"\b(?:quietly|softly|into|in a low voice|only .*hear|without)\b", modifier, re.I))


def _clauses(action: str):
    def mask_quote(match):
        quote = match[0]
        if quote[-2] in ".!?" and _SENTENCE_SUBJECT.match(action, match.end()):
            return "_" * (len(quote) - 1) + quote[-2]
        return "_" * len(quote)

    masked = _QUOTED.sub(mask_quote, action)
    start = 0
    for separator in _SPLIT.finditer(masked):
        stop = separator.start()
        sentence_end = stop > 0 and masked[stop - 1] in ".!?" and separator[0].isspace()
        yield action[start:stop].strip(" \t\r\n,"), masked[start:stop].strip(" \t\r\n,"), sentence_end
        start = separator.end()
    yield action[start:].strip(), masked[start:].strip(), True


def _nearby(visible: str, aliases: dict[str, str]) -> tuple[str, ...]:
    first = _known_target(visible[_STAGING.match(visible).end():], aliases)
    if not first:
        return ()
    character, remainder = first
    separator = _JOIN_TARGET.match(remainder)
    other = _known_target(remainder[separator.end():], aliases) if separator else None
    if other and _NEARBY.fullmatch(other[1]):
        return character, other[0]
    return (character,) if _NEARBY.fullmatch(remainder) else ()


def _object_action(text: str, visible: str, act: re.Match, aliases: dict[str, str]) -> _Fragment | None:
    remainder = visible[act.end():]
    target = _known_target(remainder, aliases)
    after_target = target[1].lstrip() if target else remainder
    item = _PHYSICAL_OBJECT.match(after_target)
    if item is None:
        return None
    end = len(visible) - len(after_target) + item.end()
    if not target:
        preposition = re.match(r"\s+to\s+", visible[end:], re.IGNORECASE)
        if preposition:
            recipient = visible[end + preposition.end():]
            target = _known_target(recipient, aliases)
            if target:
                end = len(visible) - len(target[1])
    if not target and _PRIVATE.search(visible):
        return None
    return _Fragment(text[:end], (target[0],) if target else (), restricted=target is not None)


def _contact_attempt(text: str, visible: str, aliases: dict[str, str], nearby: set[str], sentence_end: bool):
    match = _CONTACT.match(visible)
    if match is None:
        return None
    verb = (match["verb"] or "").casefold()
    mode = (match["mode"] or match["tool"] or "").casefold()
    delivery = None
    if mode in {"telepathically", "telepathy"}:
        delivery = "telepathically"
    elif verb == "radio" or mode.endswith("radio"):
        delivery = "over the radio"
    elif match["send"] or verb in {"text", "dm", "message"}:
        delivery = "by private message"
    elif mode == "privately" or verb in {"whisper", "murmur"}:
        delivery = "privately"

    remainder = visible[match.end():]
    target = _known_target(remainder, aliases)
    if target is None:
        return (None, False) if delivery or _CONTACT_CHANNEL.search(remainder) else None

    character, rest = target
    target_end = len(visible) - len(rest)
    suffix = _CONTACT_SUFFIX.match(rest)
    mode_match = suffix or _CONTACT_CHANNEL.search(rest)
    if mode_match:
        delivery = {"mind": "telepathically", "radio": "over the radio", "private": "privately"}[mode_match.lastgroup]
    elif verb == "send" and (suffix := _TEXT_SUFFIX.match(rest)):
        delivery = "by private message"
    if delivery is None:
        return None

    name = text[match.end():target_end]
    payload = text[target_end + (suffix.end() if suffix else 0):].strip(" \t,:.!?")
    if (delivery == "privately" and verb in {"whisper", "murmur"} and character in nearby
        and _QUOTED.fullmatch(payload) and not re.search(r"\b(?:try|attempt)\s+to\b", visible[:match.end()], re.I)):
        return _Fragment(text, (character,), restricted=True), True
    # Without a quoted end, the rest of the turn may still be the outgoing message.
    delimited = bool(_QUOTED.fullmatch(payload)) if payload else sentence_end
    return _Fragment(f"I try to reach {name} {delivery}.", (character,), restricted=True), delimited


def _ordinary_quote(text: str, speech: re.Match, quote: re.Match) -> bool:
    prefix = text[:speech.end()]
    return bool(
        _ORDINARY_SPEECH.fullmatch(speech["verb"])
        and not re.search(r"\bto\s*$", prefix, re.IGNORECASE)
        and _QUOTE_DELIMITER.fullmatch(text[speech.end():quote.start()])
        and _SPEECH_END.fullmatch(text[quote.end():])
    )


def _fragments(clauses, aliases: dict[str, str], present: tuple[str, ...]):
    nearby = set()
    for text, visible, sentence_end in clauses:
        if not visible or _OOC.match(visible):
            continue

        if _DEPART.match(visible):
            nearby.clear()
            present = ()
        if staged := _nearby(visible, aliases):
            nearby.update(staged)
            continue

        if contact := _contact_attempt(text, visible, aliases, nearby, sentence_end):
            fragment, delimited = contact
            if fragment:
                yield fragment
            if not delimited:
                break
            continue

        group = tuple(dict.fromkeys((*present, *sorted(nearby))))
        if len(group) == 1 and _QUOTED.fullmatch(text.rstrip(".!? ")):
            yield _Fragment(text, group, restricted=True)
            continue

        speech = _SAY.match(visible)
        if not speech:
            if (act := _OBJECT_ACT.match(visible)) and (fragment := _object_action(text, visible, act, aliases)):
                yield fragment
            elif act := _ACT.match(visible):
                aside = _ACTION_ASIDE.search(visible, act.end())
                quote = _QUOTED.search(text, act.end())
                end = min((match.start() for match in (aside, quote) if match), default=len(text))
                comma = visible.find(",", act.end(), end)
                if comma >= 0 and not _PUBLIC_LIST.fullmatch(visible[comma:end]):
                    end = comma
                if not _PRIVATE.search(visible[:end]):
                    yield _Fragment(text[:end].rstrip())
            continue
        if _PRIVATE.search(visible) or _SCENE_LIMIT.search(visible):
            continue

        remainder = visible[speech.end():]
        target = _known_target(remainder, aliases)
        targets = []
        while target:
            character, remainder = target
            targets.append(character)
            separator = _JOIN_TARGET.match(remainder)
            target = _known_target(remainder[separator.end():], aliases) if separator else None
        restricted = bool(_RESTRICTED_SPEECH.fullmatch(speech["verb"]) or not _PUBLIC_SPEECH.search(visible[:speech.end()]))
        if not targets and (quote := _QUOTED.search(text)):
            if not _ordinary_quote(text, speech, quote):
                continue
            targets.extend(group)
            restricted = bool(group)
        if not targets and len(group) == 1 and restricted:
            targets.extend(group)
        if not targets and restricted:
            continue

        relay = _RELAYS.match(remainder) if len(targets) == 1 else None
        receiver = _known_target(remainder[relay.end():], aliases) if relay else None
        confirmed = receiver[0] if receiver and receiver[0] in nearby else None
        yield _Fragment(text, tuple(dict.fromkeys(targets)), restricted, confirmed)


def _project(fragments: tuple[_Fragment, ...], speakers: tuple[str, ...]) -> str:
    lines = [fragment.text for fragment in fragments if not fragment.restricted or (
        speakers and all(speaker in fragment.targets for speaker in speakers)
    )]
    return "\n".join(lines) if lines else _WAIT


def plan_turn(action: str, references, memories=None) -> TurnPlan:
    """Route recognized speech and strictly omit private or ambiguous fragments."""
    names, aliases = _identity_index(references, memories)
    aliases = dict(sorted(aliases.items(), key=lambda item: -len(item[0])))
    present = tuple(character for character in (memories.present if memories else ()) if character in names)
    if _CONTINUE.fullmatch(action):
        return TurnPlan(present, action, tuple(names[character] for character in present))
    if _OPENING.fullmatch(action):
        return TurnPlan((), "Begin the adventure at the established starting location.")

    fragments = tuple(_fragments(_clauses(action), aliases, present))
    last_departure = max((index for index, fragment in enumerate(fragments) if _DEPART.match(fragment.text)), default=-1)
    departed = last_departure >= 0
    if departed:
        # Keep visible movement in sequence. Do not carry addressed material across a scene change.
        fragments = tuple(fragment for index, fragment in enumerate(fragments)
                          if index >= last_departure or not fragment.restricted)
        present = ()
    targets = tuple(dict.fromkeys(character for fragment in fragments for character in fragment.targets))
    speakers = targets or present
    current = _project(fragments, speakers)
    if len(targets) == 1 and not departed:
        candidate = next((fragment.receiver for fragment in fragments if fragment.receiver
                          and fragment.receiver != targets[0]), None)
        if candidate is not None:
            # The request to disclose merely stages a possible relay. The second writer sees the
            # delivered words only after the first writer explicitly chooses to say them aloud.
            receiver_fragments = tuple(fragment for fragment in fragments if not fragment.receiver)
            return TurnPlan(speakers, current, (names[targets[0]],), candidate, names[candidate],
                            _project(receiver_fragments, (candidate,)))

    return TurnPlan(speakers, current, tuple(names[character] for character in speakers), departed=departed)


def _reply_beats(reply: str, aliases: dict[str, str]):
    speeches = attributed_scene_speech(reply, aliases)
    masked = _QUOTED.sub(_mask_sentence_quote, reply)
    beats = [(speech.start, speech) for speech in speeches]
    start = 0
    for separator in (*_SCENE_SPLIT.finditer(masked), None):
        end = separator.start() if separator else len(reply)
        visible = masked[start:end]
        text = reply[start:end].strip()
        if text and ("\0" not in visible or _SCENE_CUT.match(visible.strip()) or _SCENE_BARRIER.search(visible)):
            beats.append((start, text))
        if separator:
            start = separator.end()
    return (beat for _, beat in sorted(beats, key=lambda item: item[0]))


def _visual_stage(beat: str, aliases: dict[str, str]) -> tuple[str, tuple[str, ...], str] | None:
    if ("\"" in beat or "“" in beat or "‘" in beat or _OOC.match(beat) or _PRIVATE.search(beat)
        or _SCENE_LIMIT.search(beat) or _CONTACT_CHANNEL.search(beat)):
        return None
    if near := _nearby(beat, aliases):
        return beat, near, "position"
    target = _known_target(beat, aliases)
    if target:
        character, remainder = target
        remainder = remainder.lstrip()
        if _SCENE_EXIT.match(remainder):
            return beat, (character,), "departure"
        if _SCENE_ARRIVAL.match(remainder) and not _ACTION_ASIDE.search(remainder):
            return beat.split(",", 1)[0], (character,), "arrival"
        action = _SCENE_ACT.match(remainder)
        if action:
            # Past explanations, opinions and attributed interior states are outside the visible action.
            asides = (_ACTION_ASIDE.search(remainder, action.end()), _PHYSICAL_ASIDE.search(remainder, action.end()))
            offset = len(beat) - len(remainder)
            end = min((offset + aside.start() for aside in asides if aside), default=len(beat))
            comma = beat.find(",", offset + action.end(), end)
            if comma >= 0:
                end = comma
            return beat[:end].rstrip(), (character,), "action"
    if _SCENE_LOCATION.match(beat) and not _ACTION_ASIDE.search(beat):
        return beat.split(",", 1)[0].rstrip(), (), "location"
    return None


def recent_scene_excerpts(conversation, references, memories, speakers: tuple[str, ...]) -> tuple[SceneExcerpt, ...]:
    """Read exact recent actions and lines through the audience established at each point."""
    audience = frozenset(speakers)
    if not conversation or not audience:
        return ()
    _, aliases = _identity_index(references, memories)
    aliases = dict(sorted(aliases.items(), key=lambda item: (-len(item[0]), item[0])))
    nearby: set[str] = set()
    excerpts = []

    def remember(turn: int, text: str, kind: str, witnesses):
        if audience.issubset(witnesses):
            excerpts.append(SceneExcerpt(turn, text, kind, audience))

    completed = len(conversation) // 2
    for index in range(max(0, completed - 6), completed):
        action, reply = (message["content"] for message in conversation[index * 2:index * 2 + 2])
        turn = index + 1
        for fragment in _fragments(_clauses(action), aliases, tuple(nearby)):
            text = fragment.text
            if _DEPART.match(text):
                nearby.clear()
                continue
            if text not in action:
                continue  # Contact attempts may include synthetic text. They are not historical excerpts.
            if fragment.restricted:
                witnesses = nearby.intersection(fragment.targets)
            else:
                witnesses = nearby
            remember(turn, text, "player", witnesses)

        for beat in _reply_beats(reply, aliases):
            if isinstance(beat, AttributedSpeech):
                # Addressing someone establishes the delivery for that recipient. Open speech only
                # goes to people already placed in the current scene.
                if beat.addressee:
                    witnesses = {beat.speaker, beat.addressee}
                else:
                    witnesses = nearby if beat.speaker in nearby else {beat.speaker}
                remember(turn, beat.clause, "dialogue", witnesses)
                continue
            if _SCENE_CUT.match(beat) or _SCENE_BARRIER.search(beat):
                nearby.clear()
            if stage := _visual_stage(beat, aliases):
                text, actors, kind = stage
                nearby.update(actors)
                remember(turn, text, kind, nearby)
                if kind == "departure":
                    nearby.difference_update(actors)

    return tuple(excerpts)


def writer_instruction(plan: TurnPlan) -> str:
    if plan.owner:
        focus = f"Center the next exchange on {plan.speaker_names[0]}. Write that character's response."
    elif plan.speakers:
        focus = f"Write this exchange using the shared viewpoint of {', '.join(plan.speaker_names)}."
    else:
        focus = "Continue the scene from the visible action and public setting."
    return (
        f"{focus} Give characters only what this context establishes they can perceive, recall, or infer. "
        "An attributed statement can be wrong. You may invent ordinary personal history when canon leaves "
        "it open. Preserve the player's next decision."
    )


def handoff_instruction(plan: TurnPlan) -> str:
    return (
        f"Write only {plan.speaker_names[0]}'s beat. Do not write {plan.receiver_name}'s response. "
        'For this beat only, wrap the prose as one JSON object with keys "prose" and "cue". '
        f'The "prose" is the playable scene up to any disclosure. The optional "cue" is the exact words '
        f'{plan.speaker_names[0]} deliberately and audibly says to {plan.receiver_name} in this scene. '
        'Omit speech marks and speaker tags from the cue, do not repeat it in the prose, and use null if '
        'there is no audible delivery or the next decision belongs to the player. The server appends the cue.'
    )


def accept_handoff(text: str, plan: TurnPlan) -> Handoff | None:
    if not plan.receiver or not plan.receiver_name or not plan.owner or not isinstance(text, str):
        return None
    fenced = re.fullmatch(r"\s*```(?:json)?\s*\n(.*?)\n```\s*", text, re.IGNORECASE | re.DOTALL)
    try:
        result = json.loads(fenced[1] if fenced else text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(result, dict):
        return None
    prose = result.get("prose")
    if not isinstance(prose, str) or not prose.strip() or _CONTROL.search(prose):
        return None
    if set(result) != {"prose", "cue"}:
        return Handoff(prose, None, "invalid_cue", plan.speaker_names[0], plan.receiver_name)

    cue = result["cue"]
    if cue is None:
        return Handoff(prose, None, "no_cue", plan.speaker_names[0], plan.receiver_name)
    if (not isinstance(cue, str) or not cue.strip() or len(cue) > 1_200 or cue != cue.strip()
        or any(character in cue for character in '\n\r"“”') or _CONTROL.search(cue) or cue in prose):
        return Handoff(prose, None, "invalid_cue", plan.speaker_names[0], plan.receiver_name)
    return Handoff(prose, cue, "ready", plan.speaker_names[0], plan.receiver_name)


def receiver_plan(plan: TurnPlan, handoff: Handoff) -> TurnPlan | None:
    line = handoff.spoken_line
    if (not plan.receiver or not plan.receiver_name or not line or handoff.status != "ready"
        or handoff.speaker != plan.speaker_names[0] or handoff.recipient != plan.receiver_name):
        return None
    prior = f"{plan.receiver_current}\n\n" if plan.receiver_current != _WAIT else ""
    return TurnPlan((plan.receiver,), f"{prior}{line}", (plan.receiver_name,))

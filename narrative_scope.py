"""Project a player turn into the information its dialogue writers can use."""

from dataclasses import dataclass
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
_ACTION_ASIDE = re.compile(
    r"[:()]|\b(?:because|since|while|so that|in order to|as if|which|who|whose|where|knowing|hoping)\b",
    re.IGNORECASE,
)
_LIST_ITEM = r"(?:[\w'’-]+\s+){0,3}[\w'’-]+"
_PUBLIC_LIST = re.compile(rf"(?:,\s*{_LIST_ITEM})+(?:,\s*|\s+)(?:and|or)\s+{_LIST_ITEM}[.!?]?\s*$", re.IGNORECASE)
_STAGING = re.compile(r"^\s*(?:with\s+)?", re.IGNORECASE)
_NEARBY = re.compile(
    r"\s+(?:(?:is|are|stand|stands|standing|sit|sits|sitting)\s+)*(?:here|nearby|within earshot|"
    r"(?:beside|next to|across from|in front of)\s+(?:me|us|each other)|at (?:the|our) table)[.!]?\s*",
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


def _known_target(text: str, aliases: dict[str, str]) -> tuple[str, str] | None:
    for label, character in aliases.items():
        match = re.match(re.escape(label) + r"(?![\w'’])", text, re.IGNORECASE)
        if match:
            return character, text[match.end():]
    return None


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


def _fragments(clauses, aliases: dict[str, str], interlocutor: str | None):
    nearby = set()
    for text, visible, sentence_end in clauses:
        if not visible or _OOC.match(visible):
            continue

        if _DEPART.match(visible):
            nearby.clear()
            interlocutor = None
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

        if interlocutor and _QUOTED.fullmatch(text.rstrip(".!? ")):
            yield _Fragment(text, (interlocutor,), restricted=True)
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
        if _PRIVATE.search(visible):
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
        if not targets and interlocutor and restricted:
            targets.append(interlocutor)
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

    interlocutor = present[0] if len(present) == 1 else None
    fragments = tuple(_fragments(_clauses(action), aliases, interlocutor))
    targets = tuple(dict.fromkeys(character for fragment in fragments for character in fragment.targets))
    departed = any(_DEPART.match(fragment.text) for fragment in fragments)
    if departed:
        present = ()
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

    return TurnPlan(speakers, current, tuple(names[character] for character in speakers))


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

"""Project reviewed world-card facts for a character-facing model call."""

import re
from collections.abc import Mapping, Sequence


PUBLIC_FIELDS = {
    "characters": ("type", "role", "school_id", "cohort", "year", "species", "kind", "appearance"),
    "schools": ("type",),
    "locations": ("type",),
    "items": ("type", "kind"),
    "factions_and_groups": ("type",),
    "races_and_peoples": ("type",),
    "classes": ("type",),
    "alignments": ("type",),
}
OWNER_FIELDS = ("personality", "owner_lore")


def project_lore(section: str, record: Mapping, *, owner: bool = False) -> dict[str, str | int]:
    """Expose approved scalar fields, and private characterization only to its owner."""
    fields = ("name", *PUBLIC_FIELDS.get(section, ()), "public_lore")
    if section == "characters" and owner:
        fields += OWNER_FIELDS
    return {
        field: value
        for field in fields
        if (isinstance(value := record.get(field), str) and value.strip()) or type(value) is int
    }


def reserved_canon(references: Sequence, speaker: str, projected_current: str) -> bool:
    """Detect a visible topic reserved by this single speaker's reviewed card."""
    text = " ".join(projected_current.replace("’", "'").casefold().split())
    for section, card_id, record, _ in references:
        if section != "characters" or card_id != speaker:
            continue
        cues = record.get("reserved_topics", ())
        if not isinstance(cues, (list, tuple)):
            return False
        for cue in cues:
            if isinstance(cue, str) and cue.strip():
                phrase = " ".join(cue.replace("’", "'").casefold().split())
                if re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text):
                    return True
        return False
    return False

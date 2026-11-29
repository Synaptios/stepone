"""Retain the observable portion of a GM-resolved exchange alongside its transcript."""

from collections.abc import Sequence


def valid_gm_public(message: dict) -> bool:
    public = message.get("gm_public")
    content = message.get("content")
    return (
        message.get("role") == "assistant"
        and isinstance(content, str)
        and isinstance(public, dict)
        and public.keys() == {"action", "reply", "keeps_scene"}
        and isinstance(public["action"], str)
        and isinstance(public["reply"], str)
        and type(public["keeps_scene"]) is bool
        and (not public["reply"] or content.endswith("\n\n" + public["reply"]))
    )


def quiet_gm_turn(message: dict) -> bool:
    return valid_gm_public(message) and not message["gm_public"]["reply"]


def public_transcript(messages: Sequence[dict]) -> list[dict]:
    """Return the character-facing transcript with the same turn positions."""
    projected = list(messages)
    for index in range(1, len(messages), 2):
        if valid_gm_public(messages[index]):
            public = messages[index]["gm_public"]
            projected[index - 1] = {"role": "user", "content": public["action"]}
            projected[index] = {"role": "assistant", "content": public["reply"]}
    return projected

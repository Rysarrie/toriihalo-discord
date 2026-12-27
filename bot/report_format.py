"""Forms and text for bug reports and feature requests. No Discord calls here."""
from __future__ import annotations

from dataclasses import dataclass

MESSAGE_LIMIT = 2000


@dataclass(frozen=True, slots=True)
class Field:
    label: str          # Discord limit: 45 characters
    heading: str        # heading used in the forum post
    max_length: int
    paragraph: bool = True
    required: bool = True
    placeholder: str = ""  # Discord limit: 100 characters


TITLE = Field("Short title", "", 90, paragraph=False, placeholder="Say what it is in a few words")

FORMS: dict[str, tuple[Field, ...]] = {
    "bug": (
        Field("What happened, and what did you expect?", "What happened?", 600),
        Field("How can we make it happen?", "How can we make it happen?", 500, required=False,
              placeholder="Step by step. Leave empty if you're not sure"),
        Field("Game version", "Game version", 40, paragraph=False,
              placeholder="Bottom of the Settings panel"),
        Field("Device, map, mods and how often", "Device, map, mods and how often", 400,
              placeholder="Also any technical details"),
    ),
    "feature": (
        Field("What would you like?", "What would you like?", 500),
        Field("Why would it help?", "Why would it help?", 400),
        Field("How would you expect it to work?", "How would you expect it to work?", 500),
        Field("Anything else?", "Anything else", 300, required=False,
              placeholder="Other games that do it, technical ideas"),
    ),
}


def private_title(title: str, tag_name: str | None) -> str:
    """Threads have no forum tags, so the tag goes in the name."""
    name = title.strip() or "Untitled"
    return (f"[{tag_name}] {name}" if tag_name else name)[:100]


def build_post(kind: str, reporter_id: int, answers: list[str]) -> str:
    """Build the first message of the forum post. Empty answers are skipped."""
    parts = [f"-# Submitted by <@{reporter_id}>"]
    for field, answer in zip(FORMS[kind], answers, strict=True):
        text = answer.strip()
        if text:
            parts.append(f"**{field.heading}**\n{text}")
    return "\n\n".join(parts)[:MESSAGE_LIMIT]

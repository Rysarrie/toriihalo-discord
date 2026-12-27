"""Turn ticket messages into one or more standalone HTML files, in memory."""
from __future__ import annotations

from dataclasses import dataclass
from html import escape


@dataclass(frozen=True, slots=True)
class Entry:
    author: str
    author_id: int
    time: str
    text: str
    files: tuple[tuple[str, str], ...] = ()  # (filename, url)


HEAD = ('<!doctype html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>{title}</title><style>body{{font-family:sans-serif;max-width:50em;margin:auto;"
        "padding:1em}}.m{{margin:1em 0}}.t{{color:#777;font-size:.8em}}"
        ".b{{white-space:pre-wrap;overflow-wrap:anywhere}}</style></head><body><h1>{title}</h1>"
        "<p class=t>Attachment links expire. Open the archived thread for the originals.</p>")
TAIL = "</body></html>"


def _block(entry: Entry) -> str:
    files = "".join(f'<div><a href="{escape(url)}">{escape(name)}</a></div>' for name, url in entry.files)
    return (f"<div class=m><b>{escape(entry.author)}</b> <span class=t>{entry.author_id} · "
            f"{escape(entry.time)}</span><div class=b>{escape(entry.text)}</div>{files}</div>")


def render(title: str, entries: list[Entry], max_bytes: int) -> list[bytes]:
    """Split into several files if one would be over the upload limit."""
    head, tail = HEAD.format(title=escape(title)).encode(), TAIL.encode()
    parts, body, size = [], [], len(head) + len(tail)
    for entry in entries:
        block = _block(entry).encode()
        if body and size + len(block) > max_bytes:
            parts.append(head + b"".join(body) + tail)
            body, size = [], len(head) + len(tail)
        body.append(block)
        size += len(block)
    parts.append(head + b"".join(body) + tail)
    return parts

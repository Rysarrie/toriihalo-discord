"""Turn ticket messages into standalone chat-style HTML files, in memory.

No scripts, and all user text is escaped before any formatting is applied.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html import escape


@dataclass(frozen=True, slots=True)
class File:
    name: str
    url: str
    is_image: bool = False
    data_uri: str | None = None  # set for small images so they outlive the link


@dataclass(frozen=True, slots=True)
class Embed:
    title: str = ""
    description: str = ""
    fields: tuple[tuple[str, str], ...] = ()
    color: int = 0


@dataclass(frozen=True, slots=True)
class Entry:
    author: str
    author_id: int
    time: datetime
    text: str
    files: tuple[File, ...] = ()
    avatar: str = ""
    color: int = 0
    is_bot: bool = False
    reply: tuple[str, str] | None = None  # (author, text)
    embeds: tuple[Embed, ...] = ()
    reactions: tuple[tuple[str, int], ...] = ()
    edited: bool = False
    system: bool = False


@dataclass(frozen=True, slots=True)
class Names:
    users: Mapping[int, str] = field(default_factory=dict)
    roles: Mapping[int, str] = field(default_factory=dict)
    channels: Mapping[int, str] = field(default_factory=dict)


CSS = """
body{margin:0;background:#313338;color:#dbdee1;font:16px/1.375 'Noto Sans',Helvetica,Arial,sans-serif}
header{position:sticky;top:0;background:#313338;border-bottom:1px solid #222;padding:12px 16px;font-weight:600}
header small{color:#949ba4;font-weight:400;margin-left:8px}
main{padding:8px 0 24px}
.m{position:relative;padding:2px 16px 2px 72px;overflow-wrap:anywhere}
.m:hover{background:#2e3035}
.first{margin-top:16px}
.av{position:absolute;left:16px;width:40px;height:40px;border-radius:50%;background:#5865f2}
.name{font-weight:600;color:#f2f3f5}
.tag{background:#5865f2;color:#fff;border-radius:4px;font-size:10px;padding:1px 4px;margin-left:4px}
.time,.edited{color:#949ba4;font-size:12px;margin-left:8px;font-weight:400}
.b{white-space:pre-wrap}
.sys{color:#949ba4}
.reply{color:#949ba4;font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
a{color:#00a8fc;text-decoration:none}
.mention{background:#3c4270;color:#c9cdfb;border-radius:3px;padding:0 2px}
code{background:#2b2d31;border-radius:3px;padding:1px 4px;font-family:Consolas,monospace;font-size:14px}
pre{background:#2b2d31;border:1px solid #1e1f22;border-radius:4px;padding:8px;margin:4px 0;white-space:pre-wrap}
pre code{padding:0}
blockquote{border-left:4px solid #4e5058;margin:0;padding:0 0 0 12px}
.h1{font-size:24px;font-weight:700}.h2{font-size:20px;font-weight:700}.h3{font-weight:700}
.sub{font-size:13px;color:#949ba4}
.sp{background:#1e1f22;color:transparent;border-radius:3px}
.sp:hover,.sp:focus{color:inherit;background:#45474d}
.emoji{width:22px;height:22px;vertical-align:bottom}
.pic{display:block;max-width:min(400px,100%);max-height:300px;border-radius:8px;margin:4px 0}
.file,.embed{background:#2b2d31;border-radius:6px;padding:8px 12px;margin:4px 0;max-width:520px}
.embed{border-left:4px solid #1e1f22}
.react{display:inline-block;background:#2b2d31;border-radius:8px;padding:2px 8px;margin:4px 4px 0 0;font-size:14px}
"""

CSP = ("default-src 'none'; style-src 'unsafe-inline'; "
       "img-src data: https://cdn.discordapp.com https://media.discordapp.net")
HEAD = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{CSP}">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>Transcript of {title}</title><style>" + CSS.replace("{", "{{").replace("}", "}}") +
        "</style></head><body><header># {title}<small>Ticket transcript · times in UTC</small></header><main>")
TAIL = "</main></body></html>"

_CODE = re.compile(r"```(?:[\w+.-]*\n)?(.*?)```|`([^`\n]+)`", re.S)
_LINK = re.compile(r"\[([^\]\n]+)\]\(<?(https?://[^\s)>\x00]+)>?\)|<?(https?://[^\s<>\x00]+[^\s<>\x00.,:;!?)\]\"'])>?")
_SPECIAL = re.compile(r"<(@[!&]?|#)(\d+)>|<(a?):(\w+):(\d+)>|<t:(-?\d+)(?::[tTdDfFR])?>")
_INLINE = (
    (re.compile(r"\|\|(.+?)\|\|", re.S), r'<span class="sp" tabindex="0">\1</span>'),
    (re.compile(r"\*\*(.+?)\*\*", re.S), r"<b>\1</b>"),
    (re.compile(r"__(.+?)__", re.S), r"<u>\1</u>"),
    (re.compile(r"~~(.+?)~~", re.S), r"<s>\1</s>"),
    (re.compile(r"(?<![\w*])\*(?!\s)([^*\n]+?)\*(?![\w*])"), r"<i>\1</i>"),
    (re.compile(r"(?<!\w)_(?!\s)([^_\n]+?)_(?!\w)"), r"<i>\1</i>"),
)
_LINES = (("### ", "h3"), ("## ", "h2"), ("# ", "h1"), ("-# ", "sub"))


def markdown(text: str, names: Names) -> str:
    """Discord-style formatting. Finished HTML is parked so later rules skip it."""
    parked: list[str] = []

    def park(html: str) -> str:
        parked.append(html)
        return f"\x00{len(parked) - 1}\x00"

    def code(m: re.Match) -> str:
        if m[1] is not None:
            return park(f"<pre><code>{escape(m[1].strip(chr(10)))}</code></pre>")
        return park(f"<code>{escape(m[2])}</code>")

    def link(m: re.Match) -> str:
        url = escape(m[2] or m[3])
        label = f"{escape(m[1])} ({url})" if m[1] else url  # always show where it goes
        return park(f'<a href="{url}" rel="noreferrer">{label}</a>')

    def special(m: re.Match) -> str:
        if m[1]:
            ident = int(m[2])
            table, sign = ((names.channels, "#") if m[1] == "#" else
                           (names.roles, "@") if m[1] == "@&" else (names.users, "@"))
            return park(f'<span class="mention">{sign}{escape(table.get(ident, str(ident)))}</span>')
        if m[5]:
            ext = "gif" if m[3] else "png"
            return park(f'<img class="emoji" src="https://cdn.discordapp.com/emojis/{m[5]}.{ext}" '
                        f'alt=":{m[4]}:">')
        try:
            return park(f"{datetime.fromtimestamp(int(m[6]), UTC):%d/%m/%Y %H:%M}")
        except (OverflowError, ValueError, OSError):
            return park(escape(m[0]))

    text = text.replace("\x00", "")
    text = _CODE.sub(code, text)
    text = _LINK.sub(link, text)
    text = _SPECIAL.sub(special, text)
    out, quote = [], []

    def flush() -> None:
        if quote:
            out.append(park("<blockquote>") + "\n".join(quote) + park("</blockquote>"))
            quote.clear()

    for line in text.split("\n"):
        quoted = line.startswith("> ")
        line = escape(line[2:] if quoted else line, quote=False)
        for prefix, cls in _LINES:
            if line.startswith(prefix):
                line = park(f'<span class="{cls}">') + line[len(prefix):] + park("</span>")
                break
        if quoted:
            quote.append(line)
        else:
            flush()
            out.append(line)
    flush()
    html = "\n".join(out)
    for pattern, repl in _INLINE:
        html = pattern.sub(repl, html)
    # A parked link label can itself hold parked code, so restore recursively.
    def restore(value: str) -> str:
        return re.sub(r"\x00(\d+)\x00", lambda m: restore(parked[int(m[1])]), value)

    # Block elements already break the line.
    return re.sub(r"(</blockquote>|</pre>)\n", r"\1", restore(html))


def _color(value: int, default: str) -> str:
    return f"#{value:06x}" if value else default


def _block(e: Entry, names: Names, compact: bool) -> str:
    stamp = f"{e.time:%d/%m/%Y %H:%M}"
    if e.system:
        return f'<div class="m first sys">→ {escape(e.author)} {escape(e.text)}<span class="time">{stamp}</span></div>'
    out = [f'<div class="m{"" if compact else " first"}" title="{stamp} UTC">']
    if e.reply:
        who, said = e.reply
        out.append(f'<div class="reply">↱ <b>{escape(who)}</b> {escape(said[:120])}</div>')
    if not compact:
        if e.avatar:
            out.append(f'<img class="av" src="{escape(e.avatar)}" alt="">')
        tag = '<span class="tag">APP</span>' if e.is_bot else ""
        out.append(f'<div><span class="name" style="color:{_color(e.color, "#f2f3f5")}" '
                   f'title="{e.author_id}">{escape(e.author)}</span>{tag}<span class="time">{stamp}</span></div>')
    if e.text:
        edited = '<span class="edited">(edited)</span>' if e.edited else ""
        out.append(f'<div class="b">{markdown(e.text, names)}{edited}</div>')
    for f in e.files:
        src = f.data_uri or f.url
        if f.is_image:
            out.append(f'<img class="pic" src="{escape(src)}" alt="{escape(f.name)}">')
        else:
            out.append(f'<div class="file">📄 <a href="{escape(f.url)}" rel="noreferrer">{escape(f.name)}</a></div>')
    for em in e.embeds:
        parts = []
        if em.title:
            parts.append(f"<b>{markdown(em.title, names)}</b>")
        if em.description:
            parts.append(f'<div class="b">{markdown(em.description, names)}</div>')
        parts += [f'<div><b>{markdown(n, names)}</b><div class="b">{markdown(v, names)}</div></div>'
                  for n, v in em.fields]
        if parts:
            out.append(f'<div class="embed" style="border-color:{_color(em.color, "#1e1f22")}">'
                       + "".join(parts) + "</div>")
    out += [f'<span class="react">{markdown(emoji, names)} {count}</span>' for emoji, count in e.reactions]
    out.append("</div>")
    return "".join(out)


def _follows(previous: Entry | None, e: Entry) -> bool:
    return (previous is not None and not previous.system and not e.reply
            and previous.author_id == e.author_id
            and (e.time - previous.time).total_seconds() < 420)


def render(title: str, entries: list[Entry], max_bytes: int, names: Names = Names()) -> list[bytes]:
    """Split into several files if one would be over the upload limit."""
    head, tail = HEAD.format(title=escape(title)).encode(), TAIL.encode()
    empty = len(head) + len(tail)
    parts, body, size, previous = [], [], empty, None
    for entry in entries:
        block = _block(entry, names, _follows(previous, entry)).encode()
        if body and size + len(block) > max_bytes:
            parts.append(head + b"".join(body) + tail)
            body, size = [], empty
            block = _block(entry, names, False).encode()  # a new file needs the name again
        body.append(block)
        size += len(block)
        previous = entry
    parts.append(head + b"".join(body) + tail)
    return parts

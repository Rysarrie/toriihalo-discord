from datetime import UTC, datetime, timedelta

from bot.transcript import Entry, File, Names, markdown, render

NOW = datetime(2026, 12, 27, 10, 0, tzinfo=UTC)


def entry(text, **kw):
    return Entry(kw.pop("author", "a<b>"), 1, kw.pop("time", NOW), text, **kw)


def test_user_text_is_escaped():
    bad = '<script>x</script> [a"><img>](https://x/?a="onerror=1) `<i>` ||<b onmouseover=1>||'
    html = render("ticket-x", [entry(bad, files=(File('"f', 'https://x/?a="'),))], 10**6)[0].decode()
    assert "<script>" not in html and "<img>" not in html and "<b onmouseover" not in html
    assert 'a="onerror' not in html and "a&lt;b&gt;" in html


def test_formatting_and_mentions():
    out = markdown("**bold** <@5> <@&6> snake_case_name\n> quoted\n-# small", Names({5: "Remi"}, {6: "Staff"}))
    assert "<b>bold</b>" in out and "@Remi" in out and "@Staff" in out and "snake_case_name" in out
    assert "<blockquote>quoted</blockquote>" in out and 'class="sub">small' in out


def test_code_is_left_alone():
    out = markdown("`**x** <@5> https://a.b`", Names())
    assert out == "<code>**x** &lt;@5&gt; https://a.b</code>"


def test_messages_close_together_are_grouped():
    html = render("t", [entry("one"), entry("two", time=NOW + timedelta(minutes=1))], 10**6)[0].decode()
    assert html.count('class="name"') == 1


def test_long_tickets_are_split_without_losing_messages():
    limit = 6000
    parts = render("t", [entry(f"msg{i} " + "x" * 500) for i in range(30)], limit)
    assert len(parts) > 1 and all(len(p) <= limit + 200 and 'class="name"' in p.decode() for p in parts)
    joined = b"".join(parts).decode()
    assert all(f"msg{i} " in joined for i in range(30))


def test_code_inside_a_link_label_is_restored():
    out = markdown("[see `x`](https://a.b)", Names())
    assert "\x00" not in out and "<code>x</code>" in out

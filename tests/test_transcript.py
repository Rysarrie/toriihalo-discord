from bot.transcript import Entry, render


def entry(text, files=()):
    return Entry("a<b>", 1, "2026-12-27 10:00 UTC", text, files)


def test_user_text_is_escaped():
    html = render("ticket-x", [entry("<script>x</script>", (('"f', 'https://x/?a="'),))], 10**6)[0].decode()
    assert "<script>" not in html and "&lt;script&gt;" in html and "a&lt;b&gt;" in html
    assert 'a="' not in html


def test_long_tickets_are_split_without_losing_messages():
    parts = render("t", [entry(f"msg{i} " + "x" * 500) for i in range(20)], 3000)
    assert len(parts) > 1 and all(len(p) <= 3000 for p in parts)
    joined = b"".join(parts).decode()
    assert all(f"msg{i} " in joined for i in range(20))

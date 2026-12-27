from bot.report_format import FORMS, MESSAGE_LIMIT, TITLE, build_post, private_title


def test_forms_fit_discord_limits():
    for fields in FORMS.values():
        assert len(fields) + 1 <= 5  # title + fields
        for field in (TITLE, *fields):
            assert len(field.label) <= 45
            assert len(field.placeholder) <= 100


def test_fullest_post_is_not_truncated():
    for kind, fields in FORMS.items():
        answers = ["x" * f.max_length for f in fields]
        post = build_post(kind, 10**19, answers)
        assert len(post) <= MESSAGE_LIMIT
        assert post.endswith(answers[-1])


def test_empty_optional_answers_are_skipped():
    post = build_post("bug", 1, ["Crash", "  ", "2026.1", "PC"])
    assert "How can we make it happen?" not in post
    assert "**What happened?**\nCrash" in post


def test_private_title_carries_the_tag():
    assert private_title(" No sound ", "Audio") == "[Audio] No sound"
    assert private_title("", None) == "Untitled"
    assert len(private_title("x" * 100, "Audio")) == 100

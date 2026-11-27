import time

import pytest

from newsletter.rendering import render_html, render_text
from newsletter.tokens import (
    InvalidToken,
    make_confirm_token,
    make_unsubscribe_token,
    read_confirm_token,
    read_unsubscribe_token,
)


def test_confirm_token_roundtrip_and_expiry():
    token = make_confirm_token(42, "a@example.com")
    assert read_confirm_token(token) == (42, "a@example.com")
    time.sleep(1.1)
    with pytest.raises(InvalidToken):
        read_confirm_token(token, max_age=1)


def test_tokens_are_not_interchangeable_or_forgeable():
    confirm = make_confirm_token(1, "a@example.com")
    unsub = make_unsubscribe_token(1, "a@example.com")
    with pytest.raises(InvalidToken):
        read_unsubscribe_token(confirm)
    with pytest.raises(InvalidToken):
        read_confirm_token(unsub)
    with pytest.raises(InvalidToken):
        read_unsubscribe_token(unsub[:-2] + "xx")
    assert read_unsubscribe_token(unsub) == (1, "a@example.com")


def test_render_html_sanitises():
    html = render_html("# Hi\n\n<script>alert(1)</script>\n\n[x](javascript:alert(1)) **bold**")
    assert "<h1>Hi</h1>" in html
    assert "<script" not in html
    assert "javascript:" not in html
    assert "<strong>bold</strong>" in html


def test_render_text():
    text = render_text("## Title\n\nRead **this** [post](https://example.com/p).")
    assert text == "Title\n\nRead this post (https://example.com/p).\n"

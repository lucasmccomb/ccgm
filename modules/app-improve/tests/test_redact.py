"""Tests for app_improve.redact."""

import pytest

from app_improve.redact import mask_query, redact

# Fake secrets assembled at runtime so no scanner flags this file.
ANT = "sk-ant-" + "api03-" + "A" * 40
GHP = "ghp_" + "b" * 36
GHO = "gho_" + "c" * 36
PAT = "github_pat_" + "11ABCDEFG" + "_" + "d" * 50
JWT = "eyJhbGciOiJIUzI1NiJ9" + "." + "eyJzdWIiOiIxMjM0NTY3ODkwIn0" + "." + "dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
AKIA = "AKIA" + "IOSFODNN7EXAMPLE"
PEM = "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA\nabc\n-----END RSA PRIVATE KEY-----"


@pytest.mark.parametrize("secret", [ANT, GHP, GHO, PAT, JWT, AKIA, "sk_live_" + "e" * 24, "xoxb-" + "1" * 12 + "-abcdef"])
def test_token_shapes_are_masked(secret):
    out = redact(f"before {secret} after")
    assert secret not in out
    assert out.startswith("before ") and out.endswith(" after")
    assert "[REDACTED" in out


def test_private_key_block_masked():
    out = redact(f"key:\n{PEM}\nend")
    assert "MIIEowIBAAKCAQEA" not in out
    assert out.startswith("key:") and out.endswith("end")


def test_unterminated_private_key_masked_to_end():
    out = redact("-----BEGIN OPENSSH PRIVATE KEY-----\nAAAAB3Nza\nmore")
    assert "AAAAB3Nza" not in out


def test_bearer_header_masked():
    out = redact("Authorization: Bearer abc.def-ghi_123")
    assert "abc.def-ghi_123" not in out
    assert "Authorization" in out


def test_key_value_secrets_masked():
    out = redact('password=hunter2 api_key: "q1w2e3" token=zzz&x=1 AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI')
    for s in ("hunter2", "q1w2e3", "zzz", "wJalrXUtnFEMI"):
        assert s not in out
    assert "x=1" in out


def test_email_masked():
    out = redact("contact owner@example.com now")
    assert "owner@example.com" not in out
    assert "[REDACTED_EMAIL]" in out


def test_plain_text_untouched():
    text = "Make the header button blue and move it left."
    assert redact(text) == text


def test_cap_keeps_head_and_marks_cut():
    out = redact("a" * 100, limit=10)
    assert out.startswith("a" * 10)
    assert "truncated 90" in out


def test_cap_tail_mode_keeps_end():
    out = redact("x" * 50 + "ERROR at end", limit=12, keep="tail")
    assert out.endswith("ERROR at end")
    assert "truncated" in out


def test_redaction_happens_before_the_cut():
    # A secret straddling the cut must not leave a usable prefix behind.
    text = "x" * 5 + GHP
    out = redact(text, limit=20)
    assert GHP[:15] not in out


def test_non_string_input():
    assert redact(None) == ""
    assert redact(123) == "123"


def test_default_limit_is_4096():
    assert len(redact("a" * 10000)) < 4200


@pytest.mark.parametrize("route, masked", [
    ("/cb?code=abc&state=x", "/cb?code=…&state=…"),
    ("/login?token=" + JWT, "/login?token=…"),
    ("/magic?t=" + GHP + "&next=%2Fhome", "/magic?t=…&next=…"),
    ("/cb?code=abc#access_token=secret", "/cb?code=…"),
    ("/s?tag=a&tag=b&flag", "/s?tag=…&tag=…&flag=…"),
    ("/s?a%20b=1&x%26y=2&a+c=3", "/s?…=…&…=…&…=…"),
    ("/s?filter[tag]=x&a.b-c_d=1", "/s?filter%5Btag%5D=…&a.b-c_d=…"),
    ("/settings", "/settings"),
    ("/settings?", "/settings"),
    ("/settings#top", "/settings"),
    ("/cb?code=…&state=…", "/cb?code=…&state=…"),
])
def test_mask_query_keeps_names_and_drops_values(route, masked):
    assert mask_query(route) == masked


def test_mask_query_passes_none_through():
    assert mask_query(None) is None


def test_mask_query_masks_a_token_used_as_a_key():
    assert mask_query("/cb?" + JWT) == "/cb?…=…"
    assert mask_query("/cb?" + GHP + "&page=2") == "/cb?…=…&page=…"


def test_mask_query_keeps_a_normal_key():
    assert mask_query("/list?page=3") == "/list?page=…"


def test_mask_query_masks_a_key_longer_than_32_chars():
    assert mask_query("/s?" + "k" * 32 + "=1&" + "k" * 33 + "=2") == "/s?" + "k" * 32 + "=…&…=…"


# Shared with widget/app-improve-widget.test.mjs: both tables must stay identical.
UUID = "123e4567-e89b-12d3-a456-426614174000"
SHARED_ROUTES = [
    ("/share/" + "a1b2c3d4e5f6g7h8i9j0k1", "/share/…"),
    ("/share/" + UUID, "/share/…"),
    ("/files/" + "0123456789abcdef0123456789abcdef", "/files/…"),
    ("/files/" + "deadbeef" * 3, "/files/…"),
    ("/u/42/orders/7", "/u/42/orders/7"),
    ("/docs/terms-and-conditions-of-service", "/docs/terms-and-conditions-of-service"),
    ("/a/abc123def456", "/a/abc123def456"),
    ("/share/a1b2c3d4e5f6g7h8i9j/edit", "/share/a1b2c3d4e5f6g7h8i9j/edit"),
    ("/share/a1b2c3d4e5f6g7h8i9j0/edit?x=1", "/share/…/edit?x=…"),
    ("/x/" + "a1" * 10 + "/y/" + "b2" * 10, "/x/…/y/…"),
    ("/", "/"),
]


@pytest.mark.parametrize("route,masked", SHARED_ROUTES)
def test_mask_query_masks_random_path_segments(route, masked):
    assert mask_query(route) == masked


def test_redact_masks_password_input_value():
    html = '<input type="password" name="pw" value="hunter2">'
    assert redact(html) == '<input type="password" name="pw" value="[REDACTED]">'


@pytest.mark.parametrize("html,out", [
    ("<input value='abc' type='hidden'>", '<input value="[REDACTED]" type=\'hidden\'>'),
    ('<INPUT TYPE=PASSWORD VALUE=plain>', '<INPUT TYPE=PASSWORD value="[REDACTED]">'),
    ('<input name="a>b" type="hidden" value="x y">', '<input name="a>b" type="hidden" value="[REDACTED]">'),
    ('<input type = "password" value = "p">', '<input type = "password" value="[REDACTED]">'),
])
def test_redact_masks_hidden_and_password_value_in_any_order_and_quote(html, out):
    assert redact(html) == out


def test_redact_keeps_other_input_values():
    html = '<input type="text" value="hello"><input type="checkbox" value="on">'
    assert redact(html) == html


def test_redact_masks_every_input_in_a_subtree_and_keeps_markup():
    html = '<form><input type="hidden" value="a"><p>hi</p><input type="password" value="b"></form>'
    assert redact(html) == (
        '<form><input type="hidden" value="[REDACTED]"><p>hi</p>'
        '<input type="password" value="[REDACTED]"></form>')


def test_redact_masks_value_in_a_cut_off_tag():
    assert redact('<input type="password" value="hunter2') == '<input type="password" value="[REDACTED]"'

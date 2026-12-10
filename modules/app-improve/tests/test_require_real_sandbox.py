"""The real-sandbox gate: skip locally, fail on CI when bwrap is unusable.

Linux CI sets APP_IMPROVE_REQUIRE_BWRAP=1, so a broken bwrap fails the
real-sandbox tests instead of skipping them unseen (#1251).
"""

import sys

import pytest

import conftest
from conftest import REQUIRE_BWRAP_ENV, real_sandbox_available, require_real_sandbox


@pytest.fixture
def unusable_bwrap(tmp_path, monkeypatch):
    """Linux, with a bwrap on PATH that cannot create namespaces."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "bwrap"
    fake.write_text("#!/bin/sh\necho 'bwrap: No permissions to create new namespace' >&2\nexit 1\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setattr(sys, "platform", "linux")


def test_unusable_bwrap_is_not_a_real_sandbox(unusable_bwrap):
    assert conftest.bwrap_works() is False
    assert real_sandbox_available() is False


def test_missing_bwrap_is_not_a_real_sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "linux")
    assert real_sandbox_available() is False


def test_unusable_bwrap_skips_without_the_variable(unusable_bwrap, monkeypatch):
    monkeypatch.delenv(REQUIRE_BWRAP_ENV, raising=False)
    with pytest.raises(pytest.skip.Exception, match="working bwrap"):
        require_real_sandbox(real_sandbox_available())


def test_unusable_bwrap_fails_with_the_variable(unusable_bwrap, monkeypatch):
    monkeypatch.setenv(REQUIRE_BWRAP_ENV, "1")
    with pytest.raises(pytest.fail.Exception, match=f"{REQUIRE_BWRAP_ENV}=1"):
        require_real_sandbox(real_sandbox_available())


def test_working_sandbox_neither_skips_nor_fails(monkeypatch):
    monkeypatch.setenv(REQUIRE_BWRAP_ENV, "1")
    assert require_real_sandbox(True) is None

"""Tests for app_improve.queue: the sqlite job store and its state machine."""

import time

import pytest

from app_improve import queue
from app_improve.queue import IllegalTransition, JobStore


@pytest.fixture
def store():
    s = JobStore()
    yield s
    s.close()


def test_state_set_is_exact():
    assert queue.STATES == {
        "queued", "setup", "running", "checking", "landing",
        "landed", "failed", "interrupted", "refused",
    }
    assert queue.TERMINAL == {"landed", "failed", "interrupted", "refused"}


def test_default_location_follows_env(tmp_path):
    s = JobStore()
    assert s.path == tmp_path / "state" / "queue.sqlite3"
    s.close()


def test_create_and_get(store):
    job_id = store.create("example-app", {"text": "make the button blue"}, land_mode="pr-review")
    job = store.get(job_id)
    assert job["state"] == "queued"
    assert job["app_id"] == "example-app"
    assert job["request"] == {"text": "make the button blue"}
    assert job["cost_usd"] == 0
    assert job["attempts"] == 0
    assert job["created_at"] <= time.time()


def test_happy_path_transitions_record_fields(store):
    j = store.create("example-app", {"text": "x"})
    store.transition(j, "setup", base_sha="a" * 40, base_branch="main", worktree="/w/1", branch="b1")
    store.transition(j, "running", pgid=4242)
    store.transition(j, "checking")
    store.transition(j, "landing")
    store.transition(j, "landed", landed_range="aaa..bbb", pr_url="https://github.com/o/r/pull/1")
    job = store.get(j)
    assert job["state"] == "landed"
    assert job["base_sha"] == "a" * 40
    assert job["base_branch"] == "main"
    assert job["worktree"] == "/w/1"
    assert job["pgid"] == 4242
    assert job["landed_range"] == "aaa..bbb"
    assert job["pr_url"].endswith("/pull/1")
    assert job["finished_at"] is not None


def test_retry_moves_checking_back_to_running(store):
    j = store.create("example-app", {})
    for s in ("setup", "running", "checking", "running", "checking", "landing"):
        store.transition(j, s)
    assert store.get(j)["state"] == "landing"


@pytest.mark.parametrize(
    "path,bad",
    [
        ([], "running"),
        ([], "landed"),
        (["setup"], "landing"),
        (["setup", "running"], "landed"),
        (["setup", "running", "checking", "landing", "landed"], "running"),
        (["failed"], "queued"),
        (["refused"], "setup"),
        (["setup"], "refused"),
    ],
)
def test_illegal_transitions_raise(store, path, bad):
    j = store.create("example-app", {})
    for s in path:
        store.transition(j, s)
    with pytest.raises(IllegalTransition):
        store.transition(j, bad)


@pytest.mark.parametrize("state", ["queued", "setup", "running", "checking", "landing"])
def test_every_non_terminal_state_can_be_interrupted_or_failed(store, state):
    order = ["setup", "running", "checking", "landing"]
    for target in ("interrupted", "failed"):
        j = store.create("example-app", {})
        for s in order[: order.index(state) + 1] if state != "queued" else []:
            store.transition(j, s)
        store.transition(j, target, error="boom")
        assert store.get(j)["state"] == target


def test_unknown_state_and_unknown_field_rejected(store):
    j = store.create("example-app", {})
    with pytest.raises(ValueError):
        store.transition(j, "nonsense")
    with pytest.raises(ValueError):
        store.update(j, state="landed")
    with pytest.raises(ValueError):
        store.update(j, request="{}")


def test_missing_job(store):
    assert store.get("nope") is None
    with pytest.raises(KeyError):
        store.transition("nope", "setup")


def test_cost_accumulates_and_attempts_count(store):
    j = store.create("example-app", {})
    store.add_cost(j, 0.25)
    store.add_cost(j, 0.5)
    assert store.get(j)["cost_usd"] == pytest.approx(0.75)
    assert store.increment_attempts(j) == 1
    assert store.increment_attempts(j) == 2
    with pytest.raises(ValueError):
        store.add_cost(j, -1)


def test_store_survives_reopen(tmp_path):
    s1 = JobStore()
    j = s1.create("example-app", {"text": "persist"})
    s1.add_cost(j, 1.5)
    s1.close()
    s2 = JobStore()
    assert s2.get(j)["cost_usd"] == pytest.approx(1.5)
    s2.close()


def test_non_terminal_listing(store):
    a = store.create("example-app", {})
    b = store.create("example-app", {})
    store.transition(b, "refused", error="rate limited")
    c = store.create("example-app", {})
    store.transition(c, "setup")
    ids = {j["id"] for j in store.non_terminal()}
    assert ids == {a, c}


def test_hourly_rate_limit(store):
    now = 1_000_000.0
    for _ in range(10):
        store.create("example-app", {}, now=now - 100)
    store.create("other-app", {}, now=now - 100)
    store.create("example-app", {}, now=now - 4000)  # outside the hour
    assert store.requests_in_last_hour("example-app", now=now) == 10
    assert store.rate_limited("example-app", now=now)
    assert not store.rate_limited("example-app", limit=11, now=now)
    assert not store.rate_limited("other-app", now=now)
    assert queue.DEFAULT_HOURLY_LIMIT == 10


def test_daily_spend(store):
    now = time.time()
    a = store.create("example-app", {}, now=now)
    b = store.create("other-app", {}, now=now)
    old = store.create("example-app", {}, now=now - 3 * 86400)
    store.add_cost(a, 1.0)
    store.add_cost(b, 2.0)
    store.add_cost(old, 50.0)
    assert store.daily_spend(now=now) == pytest.approx(3.0)
    assert store.daily_spend("example-app", now=now) == pytest.approx(1.0)

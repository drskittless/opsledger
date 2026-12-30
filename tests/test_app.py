"""Sandboxes, cookies and request checks."""

import os
import time

import pytest

from app import sandbox
from app.main import COOKIE


def test_first_visit_shows_seeded_orders_and_a_safe_cookie(browser):
    response = browser().get("/api/state")
    assert {"ORD-1001", "ORD-1002", "ORD-1003"} <= {order["id"] for order in response.json()["orders"]}
    assert response.json()["was_reset"] is False
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "secure" in cookie


def test_page_and_health(browser):
    assert "OpsLedger" in browser().get("/").text
    assert browser().get("/healthz").json() == {"status": "ok"}


def test_two_browsers_have_separate_data(browser):
    one, two = browser(), browser()
    one.get("/api/state"), two.get("/api/state")
    one.post("/api/chaos", json={"on": True})
    assert one.get("/api/state").json()["chaos"] is True
    assert two.get("/api/state").json()["chaos"] is False


def test_reset_gives_a_new_id_and_leaves_the_old_file(browser):
    visitor = browser()
    visitor.get("/api/state")
    old = visitor.cookies[COOKIE]
    visitor.post("/api/chaos", json={"on": True})
    visitor.post("/api/reset", json={})
    assert visitor.cookies[COOKIE] != old
    assert visitor.get("/api/state").json()["chaos"] is False
    assert sandbox.exists(old)


def test_a_lost_file_is_replaced_and_the_visitor_is_told(browser):
    visitor = browser()
    visitor.get("/api/state")
    old = visitor.cookies[COOKIE]
    (sandbox.VAR / "sandboxes" / f"{old}.db").unlink()
    assert visitor.post("/api/chaos", json={"on": True}).status_code == 409
    assert visitor.get("/api/state").json()["was_reset"] is True
    assert visitor.cookies[COOKIE] != old
    assert visitor.get("/api/state").json()["was_reset"] is False


@pytest.mark.parametrize("bad", ["../seed", "a" * 31, "A" * 32, "a" * 32 + "\n", "", None])
def test_a_forged_id_never_becomes_a_path(var, bad):
    assert not sandbox.exists(bad)
    with pytest.raises((ValueError, TypeError)):
        sandbox.connect(bad)


@pytest.mark.parametrize("headers, status", [
    ({"Origin": "https://evil.example"}, 403),
    ({"Origin": "null"}, 403),
    ({"Origin": ""}, 403),
    ({"Content-Type": "text/plain"}, 415),
])
def test_cross_site_and_non_json_posts_are_refused(browser, headers, status):
    visitor = browser()
    visitor.get("/api/state")
    assert visitor.post("/api/chaos", content='{"on": true}',
                        headers={"Content-Type": "application/json", **headers}).status_code == status
    assert visitor.get("/api/state").json()["chaos"] is False


def test_only_day_old_copies_expire(var):
    stale, fresh = sandbox.create(), sandbox.create()
    two_days_ago = time.time() - 2 * sandbox.MAX_AGE_SECONDS
    os.utime(var / "sandboxes" / f"{stale}.db", (two_days_ago, two_days_ago))
    sandbox.create()
    assert not sandbox.exists(stale)
    assert sandbox.exists(fresh)


def test_the_number_of_copies_is_capped(var, monkeypatch):
    monkeypatch.setattr(sandbox, "MAX_COPIES", 3)
    for _ in range(6):
        newest = sandbox.create()
    assert len(list((var / "sandboxes").glob("*.db"))) == 3
    assert sandbox.exists(newest)

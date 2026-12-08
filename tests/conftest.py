"""Shared fixtures: FreshCart in a thread on a free port, and a fresh headless Chromium page."""

import sys
import threading
from pathlib import Path

import pytest
import requests
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from shop.app import app  # noqa: E402


@pytest.fixture(scope="module")
def shop():
    server = make_server("127.0.0.1", 0, app, threaded=True)  # port 0: the OS picks a free one
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join()


@pytest.fixture(autouse=True)
def _fresh_shop(request):
    """Every test that uses the shop starts from its initial state."""
    if "shop" in request.fixturenames:
        requests.post(f"{request.getfixturevalue('shop')}/mock/reset").raise_for_status()


@pytest.fixture(scope="module")
def browser():
    # Module scope, so a module that starts its own sync_playwright (tests/test_mocks.py) never overlaps this one.
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        yield browser
        browser.close()


@pytest.fixture
def page(browser, shop):
    context = browser.new_context()  # fresh cookies, cart and sign-in for each test
    context.route("**/mock/**", lambda route: route.abort())  # as in the agent's own run
    yield context.new_page()
    context.close()


PHONE = "9000000001"


@pytest.fixture
def checkout_page(shop, page):
    """The page, signed in, with 1 L milk in the cart, on the payment summary (total 93)."""
    from shop.mock_client import latest_otp

    page.goto(f"{shop}/?q=milk")
    page.click("[data-product=milk-1l] button")
    page.goto(f"{shop}/checkout")
    page.fill("input[name=phone]", PHONE)
    page.click("text=Send OTP")
    page.fill("input[name=otp]", latest_otp(PHONE, shop))
    page.click("text=Verify")
    assert page.url.endswith("/checkout")
    return page


@pytest.fixture(autouse=True)
def _runs_in_tmp(tmp_path, monkeypatch):
    """No test writes run traces into the repo."""
    monkeypatch.setenv("OZYN_RUNS_DIR", str(tmp_path / "runs"))

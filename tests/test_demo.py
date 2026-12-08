"""The demo's pieces, with fakes: no model call, no visible browser, no terminal input."""

import os

import pytest
import requests

from agent.contract import RunResult
from shop import app as shop_app
from tools import demo


def test_defaults_and_options_parse():
    args = demo.parse_args([])
    assert (args.chaos, args.message, args.headless, args.port) == (None, None, False, 5050)
    args = demo.parse_args(["--chaos", "price_bump", "--message", "hi", "--headless", "--port", "6000"])
    assert (args.chaos, args.message, args.headless, args.port) == ("price_bump", "hi", True, 6000)


def test_an_unknown_chaos_switch_is_refused():
    with pytest.raises(SystemExit):
        demo.parse_args(["--chaos", "nope"])


@pytest.mark.parametrize("name", demo.CHAOS_CHOICES)
def test_prepare_shop_sets_only_the_chosen_switch_on_the_shop_state(name):
    shop_app.state["orders"]["x"] = {"id": "x"}
    demo.prepare_shop(name)
    assert shop_app.state["orders"] == {}  # reset first
    assert shop_app.state["chaos"][name] is True
    assert [k for k in demo.CHAOS_CHOICES if shop_app.state["chaos"][k]] == [name]
    demo.prepare_shop(None)
    assert not any(shop_app.state["chaos"][k] for k in demo.CHAOS_CHOICES)


def test_start_shop_serves_the_home_page_and_reports_a_taken_port():
    server, url = demo.start_shop(0)
    try:
        assert requests.get(url + "/").status_code == 200
        with pytest.raises(OSError):
            demo.start_shop(server.server_port)
    finally:
        server.shutdown()


def fake_run_factory(seen):
    def run(message, chat, shop_url):
        seen.update(message=message, chat=chat, url=shop_url, chaos=dict(shop_app.state["chaos"]),
                    headless=os.environ.get("OZYN_HEADLESS"))
        shop_app.state["orders"]["o1"] = {"id": "o1", "total": 103, "status": "paid"}
        return RunResult("t", "paid", total_inr=103)

    return run


def test_main_runs_the_agent_with_the_chaos_switch_on_and_prints_the_orders(monkeypatch, capsys):
    monkeypatch.delenv("OZYN_HEADLESS", raising=False)
    seen = {}
    made = []

    def make_chat(shop_url):
        made.append(shop_url)
        return "chat"

    code = demo.main(["--chaos", "price_bump", "--message", "Order milk", "--headless", "--port", "0"],
                     run=fake_run_factory(seen), make_chat=make_chat)
    out = capsys.readouterr().out
    assert code == 0
    assert seen["message"] == "Order milk" and seen["chat"] == "chat"
    assert seen["chaos"]["price_bump"] is True and seen["headless"] == "1"
    assert made == [seen["url"]] and seen["url"].startswith("http://127.0.0.1:")
    assert out.count(seen["url"] + "/mock/sms") == 1  # the inbox URL, once
    assert "₹103" in out and "paid" in out
    monkeypatch.delenv("OZYN_HEADLESS", raising=False)  # main set it; keep the rest of the suite clean


def test_main_shows_the_window_unless_headless_is_asked_for(monkeypatch):
    monkeypatch.setenv("OZYN_HEADLESS", "1")  # even if the environment says headless, a demo shows the window
    seen = {}
    demo.main(["--message", "x", "--port", "0"], run=fake_run_factory(seen), make_chat=lambda shop_url: None)
    assert seen["headless"] == "0"
    monkeypatch.delenv("OZYN_HEADLESS", raising=False)


def test_main_asks_in_the_terminal_when_there_is_no_message(monkeypatch, capsys):
    seen = {}
    code = demo.main(["--port", "0"], run=fake_run_factory(seen), make_chat=lambda shop_url: None,
                     read_message=lambda prompt: "  Get me bread ")
    assert code == 0 and seen["message"] == "Get me bread"


def test_main_stops_cleanly_when_the_port_is_taken(capsys):
    server, _ = demo.start_shop(0)
    try:
        code = demo.main(["--port", str(server.server_port), "--message", "x"],
                         run=lambda *a: pytest.fail("must not run"), make_chat=lambda shop_url: None)
    finally:
        server.shutdown()
    assert code == 1 and "--port" in capsys.readouterr().out


def test_a_failed_run_gives_a_non_zero_exit_code(capsys):
    code = demo.main(["--message", "x", "--port", "0"], run=lambda m, c, u: RunResult("t", "failed", note="boom"),
                     make_chat=lambda shop_url: None)
    assert code == 1 and "boom" in capsys.readouterr().out

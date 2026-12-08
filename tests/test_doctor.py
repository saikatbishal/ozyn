"""The doctor's checks, with fakes for the parts that need a network or a model."""

import sys
from types import SimpleNamespace

import pytest

from agent import llm
from tools import doctor


def test_python_check_passes_here_and_fails_on_an_old_version(monkeypatch):
    assert doctor.check_python()[0] is True
    monkeypatch.setattr(sys, "version_info", SimpleNamespace(major=3, minor=9, micro=1))
    ok, detail = doctor.check_python()
    assert not ok and "3.11" in detail


def test_packages_check_names_what_is_missing(monkeypatch):
    assert doctor.check_packages()[0] is True
    real = doctor.importlib.import_module

    def fake(name):
        if name == "flask":
            raise ImportError(name)
        return real(name)

    monkeypatch.setattr(doctor.importlib, "import_module", fake)
    ok, detail = doctor.check_packages()
    assert not ok and "flask" in detail and "pip install" in detail


def test_chromium_check_passes_with_a_fake_browser(monkeypatch):
    opened = []

    class Page:
        def goto(self, url):
            opened.append(url)

    class Browser:
        def new_page(self):
            return Page()

        def close(self):
            opened.append("closed")

    class Playwright:
        chromium = SimpleNamespace(launch=lambda headless: Browser())

    class Context:
        def __enter__(self):
            return Playwright()

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr("playwright.sync_api.sync_playwright", lambda: Context())
    assert doctor.check_chromium()[0] is True
    assert opened == ["about:blank", "closed"]


def test_chromium_check_fails_with_the_install_command(monkeypatch):
    def broken():
        raise RuntimeError("Executable doesn't exist at /x\nmore")

    monkeypatch.setattr("playwright.sync_api.sync_playwright", broken)
    ok, detail = doctor.check_chromium()
    assert not ok and "playwright install chromium" in detail and "more" not in detail


def test_api_key_check(monkeypatch):
    monkeypatch.setattr(doctor, "load_env", lambda: None)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    assert doctor.check_api_key()[0] is True
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    ok, detail = doctor.check_api_key()
    assert not ok and ".env" in detail


def test_model_check_passes_and_asks_for_one_word(monkeypatch):
    calls = []

    def fake_text(system, prompt, model=None, max_tokens=300):
        calls.append((prompt, max_tokens))
        return "OK"

    monkeypatch.setattr(llm, "text", fake_text)
    ok, detail = doctor.check_model()
    assert ok and "OK" in detail
    assert len(calls) == 1 and calls[0][1] == 5 and "OK" in calls[0][0]


def test_model_check_failure_shows_status_and_suggests_ozyn_model(monkeypatch):
    def fail(*args, **kwargs):
        raise llm.LLMError("404: model: nope-9 not found")

    monkeypatch.setattr(llm, "text", fail)
    ok, detail = doctor.check_model()
    assert not ok and "404" in detail and "not found" in detail and "OZYN_MODEL" in detail


def test_shop_check_starts_the_shop_and_gets_200():
    ok, detail = doctor.check_shop()
    assert ok, detail


def test_offline_skips_the_model_check():
    names = [name for name, _ in doctor.checks(offline=True)]
    assert "model" not in names
    assert [name for name, _ in doctor.checks()].index("model") == names.index("api key") + 1


def test_run_checks_prints_one_line_each_and_fails_if_any_fails():
    lines = []
    items = [("a", lambda: (True, "fine")), ("b", lambda: (False, "fix it")), ("c", lambda: 1 / 0)]
    assert doctor.run_checks(items, out=lines.append) is False
    assert [line.split()[0] for line in lines] == ["PASS", "FAIL", "FAIL"]
    assert "crashed" in lines[2]


@pytest.mark.parametrize("ok, code", [(True, 0), (False, 1)])
def test_exit_code_follows_the_checks(monkeypatch, capsys, ok, code):
    monkeypatch.setattr(doctor, "checks", lambda offline=False: [("x", lambda: (ok, "d"))])
    assert doctor.main(["--offline"]) == code
    assert ("PASS" if ok else "FAIL") in capsys.readouterr().out

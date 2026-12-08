"""Checks that this machine can run the agent: `python -m tools.doctor [--offline]`.

Each check is a function returning (ok, detail). The CLI prints one PASS or FAIL line per check.
Harness code: it may start the shop in this process.
"""

import argparse
import importlib
import logging
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.config import load_env, settings  # noqa: E402


def check_python():
    version = sys.version_info
    found = f"{version.major}.{version.minor}.{version.micro}"
    if (version.major, version.minor) >= (3, 11):
        return True, f"Python {found}"
    return False, f"Python {found} is too old. Install Python 3.11 or newer and make a new venv."


def check_packages():
    missing = []
    for name in ("flask", "playwright", "pytest", "requests"):
        try:
            importlib.import_module(name)
        except ImportError:
            missing.append(name)
    if missing:
        return False, f"Missing: {', '.join(missing)}. Run: pip install -r requirements.txt"
    return True, "flask, playwright, pytest and requests import"


def check_chromium():
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                browser.new_page().goto("about:blank")
            finally:
                browser.close()
    except Exception as error:
        first_line = (str(error).strip().splitlines() or [type(error).__name__])[0]
        return False, f"Chromium did not start ({first_line}). Run: playwright install chromium"
    return True, "Chromium started headless and opened about:blank"


def check_api_key():
    load_env()
    if settings().api_key:
        return True, "ANTHROPIC_API_KEY is set"
    return False, "ANTHROPIC_API_KEY is missing. Copy .env.example to .env and paste your key after the ="


def check_model():
    from agent import llm

    model = settings().model
    try:
        answer = llm.text("Follow the instruction exactly.", "Reply with the single word OK.", model=model, max_tokens=5)
    except Exception as error:
        return False, (f"The model call failed: {error}. If the model name is unknown, set OZYN_MODEL "
                       f"in .env to a model your key can use (now: {model}).")
    return True, f"{model} answered {answer!r}"


def check_shop():
    import requests
    from werkzeug.serving import make_server

    from shop.app import app

    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    server = make_server("127.0.0.1", 0, app, threaded=True)  # port 0: the OS picks a free port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_port
        status = requests.get(f"http://127.0.0.1:{port}/", timeout=10).status_code
    except Exception as error:
        return False, f"FreshCart did not answer ({error}). Check that nothing blocks local ports."
    finally:
        server.shutdown()
        thread.join()
    if status != 200:
        return False, f"FreshCart home page returned {status}, not 200. Run: pytest -q tests/test_mocks.py"
    return True, f"FreshCart started on port {port} and its home page returned 200"


def checks(offline=False):
    """[(name, function)] in the order they run."""
    items = [("python", check_python), ("packages", check_packages), ("chromium", check_chromium),
             ("api key", check_api_key)]
    if not offline:
        items.append(("model", check_model))
    items.append(("shop", check_shop))
    return items


def run_checks(items, out=print):
    """Prints one line per check. Returns True only if none failed."""
    ok_all = True
    for name, function in items:
        try:
            ok, detail = function()
        except Exception as error:  # a check must never end the doctor with a traceback
            ok, detail = False, f"The check crashed: {type(error).__name__}: {error}"
        ok_all = ok_all and ok
        out(f"{'PASS' if ok else 'FAIL'}  {name:<9} {detail}")
    return ok_all


def main(argv=None):
    parser = argparse.ArgumentParser(description="Check that this machine can run the agent.")
    parser.add_argument("--offline", action="store_true", help="skip the model call (no network needed)")
    args = parser.parse_args(argv)
    ok = run_checks(checks(args.offline))
    print("\nAll checks passed." if ok else "\nSome checks failed. Fix the FAIL lines above, then run this again.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

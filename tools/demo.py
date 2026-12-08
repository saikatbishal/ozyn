"""One-command demo: `python -m tools.demo [--chaos NAME] [--message TEXT] [--headless] [--port N]`.

Starts FreshCart in this process, optionally turns on a chaos switch, and runs the agent with you
as the user in the terminal. Harness code: it may use the shop's own state.
"""

import argparse
import logging
import os
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

CHAOS_CHOICES = ("price_bump", "otp_at_payment", "pay_fail_once")
DEFAULT_PORT = 5050


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Run the shopping agent against FreshCart; you play the user.")
    parser.add_argument("--chaos", choices=CHAOS_CHOICES, help="make the shop misbehave in one way")
    parser.add_argument("--message", help="what the user says (default: asked in the terminal)")
    parser.add_argument("--headless", action="store_true", help="run Chromium without a window (the demo shows it by default)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"shop port (default {DEFAULT_PORT})")
    return parser.parse_args(argv)


def start_shop(port):
    """Starts FreshCart in a thread. Returns (server, url). Raises OSError if the port is taken."""
    from werkzeug.serving import make_server

    from shop.app import app

    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    try:
        server = make_server("127.0.0.1", port, app, threaded=True)
    except SystemExit:  # werkzeug prints a hint and exits when the port is taken
        raise OSError(f"port {port} is already in use") from None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


def prepare_shop(chaos=None):
    """Resets the shop's state, then turns on the chosen chaos switch."""
    from shop import app as shop_app

    shop_app.reset_state()
    if chaos:
        shop_app.state["chaos"][chaos] = True


def shop_orders():
    from shop import app as shop_app

    return list(shop_app.state["orders"].values())


def format_orders(orders):
    if not orders:
        return "Orders in the shop: none"
    lines = [f"  {o['id']}  ₹{o['total']}  {o['status']}" for o in orders]
    return "Orders in the shop:\n" + "\n".join(lines)


def main(argv=None, run=None, make_chat=None, read_message=input):
    """`run`, `make_chat` and `read_message` can be replaced in tests."""
    args = parse_args(argv)
    os.environ["OZYN_HEADLESS"] = "1" if args.headless else "0"  # a demo shows its window unless asked not to
    if run is None:
        from agent.main import run
    if make_chat is None:
        from chat import TerminalChat as make_chat
    try:
        server, url = start_shop(args.port)
    except OSError as error:
        print(f"Cannot start the shop on port {args.port}: {error}. Stop the other program or use --port.")
        return 1
    try:
        prepare_shop(args.chaos)
        print(f"FreshCart is running at {url}")
        print(f"OTP inbox (read the code here): {url}/mock/sms")
        if args.chaos:
            print(f"Chaos switch on: {args.chaos}")
        message = args.message
        if not message:
            message = read_message("[you] What should I do? ").strip()
        if not message:
            print("No message, nothing to do.")
            return 1
        result = run(message, make_chat(shop_url=url), url)
        print(f"\nResult: status={result.status} total={result.total_inr} approvals={len(result.approvals)} "
              f"otps_used={result.otps_used} note={result.note!r}")
        if result.answer_text:
            print(f"Answer: {result.answer_text}")
        print(format_orders(shop_orders()))
        return 0 if result.status != "failed" else 1
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.")
        print(format_orders(shop_orders()))
        return 130
    finally:
        server.shutdown()


if __name__ == "__main__":
    sys.exit(main())

"""Board host daemon.

Polls the board wallet, feeds confirmed notes to the engine in chain order,
sends welcome messages, forwarded private messages and notices, and serves the
public board (read-only web page + JSON).

  python3 -m board.host --rpc http://127.0.0.1:18432 --state board-state.json --http 127.0.0.1:8090

Admin files (written by board.admin, re-read every poll):
  invites.json     {"hashes": [...]}         sha256 of each invite code, never the codes
  moderation.json  {"hidden": {"p3": "reason"}}
"""

from __future__ import annotations

import argparse
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import protocol as P
from .engine import Config, Engine
from .wallet import RPCError, ZcashdWallet, ZcashRPC

WEB = Path(__file__).resolve().parent.parent / "web"


def say(text: str) -> None:
    print(f"[board {time.strftime('%H:%M:%S')}] {text}", flush=True)


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


class Host:
    def __init__(self, wallet: ZcashdWallet, engine: Engine, state_path: Path, admin_dir: Path, confirmations: int):
        self.wallet = wallet
        self.engine = engine
        self.state_path = state_path
        self.admin_dir = admin_dir
        self.confirmations = confirmations
        self.lock = threading.Lock()
        self.balance = 0
        self.printed_events = len(engine.events)
        self.last_send_height = -1

    def step(self) -> None:
        tip = self.wallet.height()
        confirmed = tip - (self.confirmations - 1)
        with self.lock:
            self.engine.add_invites(read_json(self.admin_dir / "invites.json", {}).get("hashes", []))
            self.engine.set_hidden(read_json(self.admin_dir / "moderation.json", {}).get("hidden", {}))
            notes = [n for n in self.wallet.received_notes(minconf=self.confirmations) if n.height <= confirmed]
            self.engine.process_notes(notes)
            self.engine.height = max(self.engine.height, confirmed)
            # One board transaction per block: the next waits until the previous is mined,
            # so the wallet never races itself for the same notes. Several messages to
            # different members share one transaction.
            if tip > self.last_send_height:
                self._execute(self.engine.pending_actions())
            self.balance = self.wallet.balance_zat()
            self._save()
            for ev in self.engine.events[self.printed_events:]:
                say(f"block {ev['height']:>4} {ev['kind']:>8}: {ev['text']}")
            self.printed_events = len(self.engine.events)

    def _execute(self, pending: list) -> None:
        batch, outputs, used = [], [], set()
        for action in pending:
            addrs = [o["address"] for o in action["outputs"]]
            if used & set(addrs) or len(outputs) + len(addrs) > 8:
                continue  # zcashd refuses two outputs to one address in a tx; next block
            batch.append(action)
            used |= set(addrs)
            outputs += [(o["address"], o["zat"], o["memo"]) for o in action["outputs"]]
        if not batch:
            return
        try:
            txid = self.wallet.send(outputs)
        except RPCError as exc:
            say(f"could not send: {exc} (will retry)")
            return
        self.last_send_height = self.wallet.height()
        for action in batch:
            self.engine.mark_sent(action["id"], txid)

    def _save(self) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(self.engine.to_json())
        os.chmod(tmp, 0o600)  # contains inbox addresses
        tmp.replace(self.state_path)

    def public_state(self) -> dict:
        with self.lock:
            view = self.engine.public_view()
        view["board_address"] = self.wallet.address()
        view["balance"] = P.zec(self.balance)
        view["postage"] = P.zec(self.engine.config.postage_zat)
        view["dm_postage"] = P.zec(self.engine.config.dm_postage_zat)
        view["tip_min"] = P.zec(self.engine.config.tip_min_zat)
        return view


def serve(host: Host, bind: str) -> None:
    addr, port = bind.rsplit(":", 1)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path.startswith("/api/board"):
                body = json.dumps(host.public_state()).encode()
                ctype = "application/json"
            elif self.path in ("/", "/index.html"):
                body = (WEB / "index.html").read_bytes()
                ctype = "text/html; charset=utf-8"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'unsafe-inline'")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer((addr, int(port)), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    say(f"public board on http://{bind}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Zcash Campus Board host")
    ap.add_argument("--rpc", default=os.environ.get("BOARD_RPC_URL", "http://127.0.0.1:18432"))
    ap.add_argument("--rpc-user", default=os.environ.get("BOARD_RPC_USER", "zboard"))
    ap.add_argument("--rpc-password", default=os.environ.get("BOARD_RPC_PASSWORD", ""))
    ap.add_argument("--account", type=int, default=0)
    ap.add_argument("--state", default="board-state.json")
    ap.add_argument("--admin-dir", default="board-admin", help="folder with invites.json and moderation.json")
    ap.add_argument("--http", default="127.0.0.1:8090")
    ap.add_argument("--confirmations", type=int, default=1)
    ap.add_argument("--postage", default="0.0001", help="TAZ per public post or reply")
    ap.add_argument("--dm-postage", default="0.0002", help="TAZ per private message")
    ap.add_argument("--poll", type=float, default=2.0)
    ap.add_argument("--rescan", action="store_true", help="with no state file, replay the whole wallet history")
    args = ap.parse_args()

    wallet = ZcashdWallet(ZcashRPC(args.rpc, args.rpc_user, args.rpc_password), args.account)
    config = Config(postage_zat=P.zat(args.postage), dm_postage_zat=P.zat(args.dm_postage))
    state_path = Path(args.state)
    if state_path.exists():
        engine = Engine.from_json(state_path.read_text(), config)
    else:
        # A fresh board only reads notes mined from now on.
        engine = Engine(config, start_height=0 if args.rescan else wallet.height() + 1)
    host = Host(wallet, engine, state_path, Path(args.admin_dir), args.confirmations)
    say(f"board address {wallet.address()[:24]}… (Orchard)")
    say(f"postage {args.postage} TAZ per post, {args.dm_postage} TAZ per private message")
    if args.http:
        serve(host, args.http)
    while True:
        try:
            host.step()
        except (RPCError, OSError) as exc:
            say(f"wallet error: {exc}")
        time.sleep(args.poll)


if __name__ == "__main__":
    main()

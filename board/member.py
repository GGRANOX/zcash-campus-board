"""Member client for the Zcash Campus Board.

Each member runs their own Zcash wallet. The client keeps the secret start of
the member's hash chain in ~/.zboard/<name>.json (mode 0600) and never sends
it anywhere.

  python3 -m board.member --name alice --rpc http://127.0.0.1:18442 join --board <board_address> --invite <code>
  python3 -m board.member --name alice post --channel dorm "Heating is off on floor 4 again"
  python3 -m board.member --name bob   reply --post p1 "Same on floor 3"
  python3 -m board.member --name bob   dm --to p1 "Let's write to the dorm office together"
  python3 -m board.member --name carol tip --to p4 --amount 0.01 "thanks for the answer"
  python3 -m board.member --name alice inbox
  python3 -m board.member --name alice audit --board-url http://127.0.0.1:8090/api/board
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from pathlib import Path

from . import protocol as P
from .audit import load
from .wallet import RPCError, ZcashdWallet, ZcashRPC


def say(name: str, text: str) -> None:
    print(f"[{name} {time.strftime('%H:%M:%S')}] {text}", flush=True)


def send_retry(wallet: ZcashdWallet, outputs, attempts: int = 6) -> str:
    """Send; if the wallet's previous transaction is still settling (its notes are
    momentarily unusable), wait for the next block and try again."""
    for i in range(attempts):
        try:
            return wallet.send(outputs)
        except RPCError as exc:
            if i == attempts - 1 or not any(s in str(exc) for s in ("duplicate-nullifier", "Insufficient funds", "operation lost", "different pool")):
                raise
            start = wallet.height()
            while wallet.height() <= start + (1 if "lost" in str(exc) else 0):
                time.sleep(1)


class Member:
    def __init__(self, name: str, wallet: ZcashdWallet, home: Path):
        self.name = name
        self.wallet = wallet
        self.path = home / f"{name}.json"
        home.mkdir(parents=True, exist_ok=True)
        self.s = json.loads(self.path.read_text()) if self.path.exists() else {}

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.s, indent=1))
        os.chmod(tmp, 0o600)  # holds the chain secret
        tmp.replace(self.path)

    def _need_join(self) -> None:
        if "secret" not in self.s:
            raise SystemExit(f"{self.name} has not joined a board yet")

    def next_token(self) -> str:
        return P.token_for(self.s["secret"], self.s["used"], self.s["length"])

    def _send(self, memo: str, amount: int, kind: str, ref: str, text: str | None, token: str) -> str:
        txid = send_retry(self.wallet, [(self.s["board"], amount, memo)])
        self.s["sent"].append({"kind": kind, "ref": ref, "token": token, "txid": txid,
                               "text_sha256": hashlib.sha256(text.encode()).hexdigest() if text else None})
        self.save()
        return txid

    def _token(self, forced: str | None) -> str:
        if forced:  # demo of an attack: use someone else's or a made-up token
            return forced
        token = self.next_token()
        self.s["used"] += 1
        return token

    # --------------------------------------------------------------- commands

    def join(self, board: str, invite: str, inbox: bool) -> None:
        if "secret" in self.s:
            raise SystemExit(f"{self.name} already joined as {self.s['nym']}")
        secret = P.new_secret()
        anchor = P.anchor_of(secret)
        self.s = {"board": board, "secret": secret, "length": P.CHAIN_LENGTH, "used": 0,
                  "anchor": anchor, "nym": P.nym_of(anchor), "sent": [], "old_secrets": [],
                  "since": self.wallet.height()}
        say(self.name, f"secret chain created locally, {P.CHAIN_LENGTH} links; anchor {anchor[:12]}…")
        say(self.name, f"my pseudonym will be {self.s['nym']}")
        memo = P.encode_join(invite, anchor, self.wallet.address() if inbox else None)
        txid = send_retry(self.wallet, [(board, 0, memo)])
        self.s["sent"].append({"kind": "join", "ref": None, "token": anchor, "txid": txid, "text_sha256": None})
        self.save()
        say(self.name, f"JOIN sent in shielded tx {txid[:12]}… ({'with' if inbox else 'without'} a private inbox)")

    def post(self, channel: str, text: str, postage: int, forced: str | None) -> None:
        self._need_join()
        token = self._token(forced)
        memo = P.encode_post(token, channel, text)
        txid = self._send(memo, postage, "post", channel, P.clean_text(text), token)
        say(self.name, f"POST #{channel} sent, token {token[:10]}…, postage {P.zec(postage)} TAZ, tx {txid[:12]}…")

    def reply(self, post_id: str, text: str, postage: int, forced: str | None) -> None:
        self._need_join()
        token = self._token(forced)
        txid = self._send(P.encode_reply(token, post_id, text), postage, "reply", post_id, P.clean_text(text), token)
        say(self.name, f"REPLY to {post_id} sent, token {token[:10]}…, tx {txid[:12]}…")

    def dm(self, target: str, text: str, postage: int, forced: str | None) -> None:
        self._need_join()
        token = self._token(forced)
        txid = self._send(P.encode_dm(token, target, text), postage, "dm", target, P.clean_text(text), token)
        say(self.name, f"private message to {target} sent, token {token[:10]}…, tx {txid[:12]}…")

    def tip(self, target: str, amount: int, note: str, url: str | None) -> None:
        """Send TAZ to the author of a post (or a pseudonym) without either side
        learning the other's address. No chain token is sent, so the board
        cannot tell who tipped either."""
        board = self.s.get("board")
        if url:
            view = load(url)
            board = board or view["board_address"]
            nym = next((p["nym"] for p in view["posts"] if p["id"] == target), target)
            m = next((m for m in view["members"] if m["nym"] == nym), None)
            if m is None or not m["has_inbox"]:
                raise SystemExit(f"{target}: author does not accept tips (no private inbox), nothing sent")
        if not board:
            raise SystemExit("unknown board address: join first or pass --board-url")
        txid = send_retry(self.wallet, [(board, amount, P.encode_tip(target, note))])
        say(self.name, f"anonymous tip of {P.zec(amount)} TAZ for {target} sent, no token attached, tx {txid[:12]}…")

    def rotate(self) -> None:
        self._need_join()
        token = self._token(None)
        new_secret = P.new_secret()
        new_anchor = P.anchor_of(new_secret)
        txid = self._send(P.encode_rotate(token, new_anchor), 0, "rotate", new_anchor, None, token)
        self.s["old_secrets"].append(self.s["secret"])
        self.s.update(secret=new_secret, used=0)
        self.save()
        say(self.name, f"ROTATE sent: new chain anchor {new_anchor[:12]}…, same pseudonym, tx {txid[:12]}…")

    def inbox(self, wait: float, expect: int) -> list:
        """Print board messages received by this wallet; wait until `expect` of them arrived."""
        deadline = time.time() + wait
        shown = set(self.s.get("inbox_seen", []))
        msgs = []
        while True:
            msgs = []
            for n in self.wallet.received_notes():
                if n.height <= self.s.get("since", 0):
                    continue  # older messages belong to an earlier membership
                try:
                    msg = P.parse(n.memo)
                except P.ProtocolError:
                    continue
                if isinstance(msg, (P.Welcome, P.DMForward, P.Notice, P.TipForward)):
                    msgs.append((n, msg))
            if len(msgs) >= expect or time.time() > deadline:
                break
            time.sleep(2)
        for n, msg in msgs:
            if n.id in shown:
                continue
            shown.add(n.id)
            if isinstance(msg, P.Welcome):
                say(self.name, f"inbox block {n.height}: WELCOME, you are {msg.nym}")
            elif isinstance(msg, P.TipForward):
                say(self.name, f"inbox block {n.height}: anonymous tip of {P.zec(n.amount_zat)} TAZ for {msg.ref}" + (f": \"{msg.note}\"" if msg.note else ""))
            elif isinstance(msg, P.DMForward):
                say(self.name, f"inbox block {n.height}: private message from {msg.from_nym} about {msg.ref}: \"{msg.text}\"")
            else:
                say(self.name, f"inbox block {n.height}: notice about {msg.ref}: {msg.text}")
        if self.s:
            self.s["inbox_seen"] = sorted(shown)
            self.save()
        return msgs

    def audit(self, url: str) -> bool:
        """Compare what the board publishes for my pseudonym with what I actually sent."""
        self._need_join()
        view = load(url)
        me = next((m for m in view["members"] if m["nym"] == self.s["nym"]), None)
        if me is None:
            say(self.name, "audit: my pseudonym is not on the board (yet)")
            return False
        mine = {e["token"]: e for e in self.s["sent"] if e["kind"] != "join"}
        posts = {p["id"]: p for p in view["posts"]}
        ok = True
        for e in me["log"]:
            sent = mine.get(e["token"])
            if sent is None:
                say(self.name, f"audit: FAIL board shows a {e['kind']} at block {e['height']} that I never sent")
                ok = False
                continue
            if e["kind"] in ("post", "reply"):
                p = posts.get(e["ref"])
                if p is None or p["text_sha256"] != sent["text_sha256"]:
                    say(self.name, f"audit: FAIL {e['ref']} does not show the text I sent")
                    ok = False
            elif e["kind"] not in (sent["kind"], "rejected"):
                say(self.name, f"audit: FAIL board says {e['kind']}, I sent {sent['kind']}")
                ok = False
        for p in view["posts"]:
            if p["nym"] == self.s["nym"] and p["token"] not in mine:
                say(self.name, f"audit: FAIL {p['id']} is shown under my name but I never sent it")
                ok = False
        if ok:
            say(self.name, f"audit: OK, all {len(me['log'])} actions under {self.s['nym']} are mine, texts unchanged")
        return ok


def main() -> None:
    ap = argparse.ArgumentParser(description="Zcash Campus Board member client")
    ap.add_argument("--name", required=True, help="local profile name")
    ap.add_argument("--rpc", default=os.environ.get("BOARD_RPC_URL", "http://127.0.0.1:18442"))
    ap.add_argument("--rpc-user", default=os.environ.get("BOARD_RPC_USER", "zboard"))
    ap.add_argument("--rpc-password", default=os.environ.get("BOARD_RPC_PASSWORD", ""))
    ap.add_argument("--account", type=int, default=0)
    sub = ap.add_subparsers(dest="cmd", required=True)
    j = sub.add_parser("join")
    j.add_argument("--board", required=True)
    j.add_argument("--invite", required=True)
    j.add_argument("--no-inbox", action="store_true", help="do not accept private messages")
    for kind in ("post", "reply", "dm"):
        c = sub.add_parser(kind)
        if kind == "post":
            c.add_argument("--channel", default="general")
        elif kind == "reply":
            c.add_argument("--post", required=True)
        else:
            c.add_argument("--to", required=True, help="post id (p3) or pseudonym")
        c.add_argument("text")
        c.add_argument("--postage", default="0.0002" if kind == "dm" else "0.0001")
        c.add_argument("--token", help=argparse.SUPPRESS)  # attack demos only
    t = sub.add_parser("tip")
    t.add_argument("--to", required=True, help="post id (p3) or pseudonym")
    t.add_argument("--amount", required=True, help="TAZ, at least 0.001")
    t.add_argument("note", nargs="?", default="")
    t.add_argument("--board-url", default="http://127.0.0.1:8090/api/board")
    sub.add_parser("rotate")
    i = sub.add_parser("inbox")
    i.add_argument("--wait", type=float, default=0)
    i.add_argument("--expect", type=int, default=0)
    a = sub.add_parser("audit")
    a.add_argument("--board-url", default="http://127.0.0.1:8090/api/board")
    sub.add_parser("whoami")
    args = ap.parse_args()

    home = Path(os.environ.get("ZBOARD_HOME", Path.home() / ".zboard"))
    m = Member(args.name, ZcashdWallet(ZcashRPC(args.rpc, args.rpc_user, args.rpc_password), args.account), home)
    if args.cmd == "join":
        m.join(args.board, args.invite, not args.no_inbox)
    elif args.cmd == "post":
        m.post(args.channel, args.text, P.zat(args.postage), args.token)
    elif args.cmd == "reply":
        m.reply(args.post, args.text, P.zat(args.postage), args.token)
    elif args.cmd == "dm":
        m.dm(args.to, args.text, P.zat(args.postage), args.token)
    elif args.cmd == "tip":
        m.tip(args.to, P.zat(args.amount), args.note, args.board_url)
    elif args.cmd == "rotate":
        m.rotate()
    elif args.cmd == "inbox":
        m.inbox(args.wait, args.expect)
    elif args.cmd == "audit":
        raise SystemExit(0 if m.audit(args.board_url) else 1)
    else:
        m._need_join()
        say(m.name, f"{m.s['nym']}, {m.s['length'] - m.s['used']} links left on the current chain")


if __name__ == "__main__":
    main()

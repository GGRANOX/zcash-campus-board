"""Board admin tools: issue invite codes and hide posts.

  python3 -m board.admin --dir board-admin invites 5
  python3 -m board.admin --dir board-admin hide p3 "personal data"

Invite codes are printed once and never stored: the board keeps only their
sha256. Hand them out so that you cannot tell which code went to whom (for
example, printed slips drawn from a box), and the board cannot link a
pseudonym to a person.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from . import protocol as P


def _update(path: Path, fn) -> None:
    data = json.loads(path.read_text()) if path.exists() else {}
    fn(data)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def main() -> None:
    ap = argparse.ArgumentParser(description="Zcash Campus Board admin")
    ap.add_argument("--dir", default="board-admin")
    sub = ap.add_subparsers(dest="cmd", required=True)
    inv = sub.add_parser("invites", help="issue one-time invite codes")
    inv.add_argument("count", type=int)
    hide = sub.add_parser("hide", help="hide a post (its chain record stays public)")
    hide.add_argument("post_id")
    hide.add_argument("reason")
    args = ap.parse_args()
    d = Path(args.dir)
    d.mkdir(parents=True, exist_ok=True)

    if args.cmd == "invites":
        codes = [P.new_invite() for _ in range(args.count)]
        _update(d / "invites.json", lambda data: data.setdefault("hashes", []).extend(P.invite_hash(c) for c in codes))
        print(f"issued {len(codes)} one-time invite codes (only their hashes are stored):")
        for c in codes:
            print(f"  {c}")
    else:
        _update(d / "moderation.json", lambda data: data.setdefault("hidden", {}).__setitem__(args.post_id, args.reason))
        print(f"{args.post_id} will be hidden: {args.reason}")


if __name__ == "__main__":
    main()

"""Public audit of a board snapshot.

Anyone can run this against the board's public JSON (/api/board). It checks
that every post, reply and private-message record is backed by a link of its
author's hash chain, in order, starting from the anchor the author published
when joining. Since sha256 cannot be inverted, the board operator cannot
produce such links: a post the operator invented under someone's pseudonym
fails this check.

A member can additionally compare the board's log for their own pseudonym with
the list of messages their client actually sent (member.py `audit`): that
catches an operator who reuses a member's own link for different content.

  python3 -m board.audit http://127.0.0.1:8090/api/board
  python3 -m board.audit snapshot.json
"""

from __future__ import annotations

import json
import sys
import urllib.request

from . import protocol as P


def audit(view: dict, max_skip: int = P.MAX_SKIP) -> list[str]:
    """Return a list of problems; empty means the snapshot is consistent."""
    problems = []
    members = {m["nym"]: m for m in view["members"]}
    backed = {}  # (nym, token) -> log entry
    for nym, m in members.items():
        if P.nym_of(m["anchor"]) != nym:
            problems.append(f"{nym}: pseudonym does not match its anchor")
        cur = m["anchor"]
        for e in m["log"]:
            j = P.steps_to(e["token"], cur, max_skip)
            if j == 0:
                problems.append(f"{nym}: token {e['token'][:10]}… at block {e['height']} is not the next link of the chain")
                continue
            cur = e["token"]
            backed[(nym, e["token"])] = e
            if e["kind"] == "rotate":
                cur = e["ref"]
    seen_tokens = set()
    for p in view["posts"]:
        if p["token"] in seen_tokens:
            problems.append(f"{p['id']}: token used twice")
        seen_tokens.add(p["token"])
        if p["nym"] not in members:
            problems.append(f"{p['id']}: author {p['nym']} is not a member")
            continue
        e = backed.get((p["nym"], p["token"]))
        if e is None:
            problems.append(f"{p['id']} by {p['nym']}: no valid chain link backs this post (forged?)")
        elif e["kind"] != p["kind"] or e["ref"] != p["id"]:
            problems.append(f"{p['id']}: chain log says {e['kind']} {e['ref']}, board shows {p['kind']} {p['id']}")
        if p.get("text") is not None and P.h(p["text"].encode().hex()) != p["text_sha256"]:
            problems.append(f"{p['id']}: text does not match its published hash")
    return problems


def load(source: str) -> dict:
    if source.startswith("http"):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(source) as r:
            return json.load(r)
    with open(source) as f:
        return json.load(f)


def main() -> None:
    source = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8090/api/board"
    view = load(source)
    problems = audit(view)
    posts, members = len(view["posts"]), len(view["members"])
    links = sum(len(m["log"]) for m in view["members"])
    print(f"audit: {members} pseudonyms, {links} chain links, {posts} posts and replies checked")
    if problems:
        for p in problems:
            print(f"audit: FAIL {p}")
        sys.exit(1)
    print("audit: OK, every post is signed by its author's hash chain")


if __name__ == "__main__":
    main()

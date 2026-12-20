"""Board state machine.

Deterministic: feed it the board wallet's received notes in chain order and it
produces the same members, posts and outgoing messages every time. It never
talks to the network; the host loop (host.py) executes the actions it emits
and reports the txids back.

Private (never published): members' inbox addresses, invite codes, DM texts.
Public: posts, replies, pseudonyms, chain anchors and every accepted token.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from . import protocol as P


@dataclass(frozen=True)
class Note:
    """One shielded output received by the board wallet."""

    txid: str
    outindex: int
    amount_zat: int
    memo: str | None
    height: int

    @property
    def id(self) -> str:
        return f"{self.txid}:{self.outindex}"


@dataclass
class Config:
    postage_zat: int = 10_000  # 0.0001 TAZ per public post or reply (anti-spam)
    dm_postage_zat: int = 20_000  # 0.0002 TAZ per private message (pays the forwarding tx)
    rate_window: int = 20  # blocks
    rate_limit: int = 5  # posts + replies + DMs per member per window
    tip_min_zat: int = 100_000  # 0.001 TAZ
    tip_fee_zat: int = 10_000  # the board keeps one transaction fee when forwarding a tip
    chain_length: int = P.CHAIN_LENGTH
    max_skip: int = P.MAX_SKIP


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


@dataclass
class Engine:
    config: Config = field(default_factory=Config)
    seen: set = field(default_factory=set)
    invites: dict = field(default_factory=dict)  # invite hash -> {"used": bool, ...}
    members: dict = field(default_factory=dict)  # nym -> member dict (inbox is private)
    used_tokens: dict = field(default_factory=dict)  # token -> nym
    posts: list = field(default_factory=list)
    hidden: dict = field(default_factory=dict)  # post id -> reason
    actions: dict = field(default_factory=dict)
    events: list = field(default_factory=list)
    height: int = 0
    start_height: int = 0
    postage_total: int = 0
    tips: dict = field(default_factory=dict)  # post id or nym -> number of tips (public)
    tips_kept: int = 0  # tips that could not be forwarded (no inbox), in zatoshis

    # ----------------------------------------------------------------- admin

    def add_invites(self, hashes) -> None:
        for ih in hashes:
            self.invites.setdefault(ih, {"used": False, "height": None})

    def set_hidden(self, hidden: dict) -> None:
        for pid, reason in hidden.items():
            if pid not in self.hidden:
                self.hidden[pid] = reason
                self._log(self.height, "moderate", f"{pid} hidden by moderator: {reason}")

    # ----------------------------------------------------------------- input

    def process_notes(self, notes) -> None:
        """Process notes in chain order. Within one block, chain actions of the
        same member are ordered by their position in the chain, so two posts
        mined in the same block are never rejected for arriving out of order."""
        by_height: dict[int, list] = {}
        for n in notes:
            if n.id in self.seen:
                continue
            by_height.setdefault(n.height, []).append(n)
        for height in sorted(by_height):
            batch = by_height[height]
            batch.sort(key=lambda n: (self._chain_rank(n), n.txid, n.outindex))
            for n in batch:
                self.process_note(n)

    def _chain_rank(self, note: Note) -> int:
        try:
            msg = P.parse(note.memo)
        except P.ProtocolError:
            return 0
        token = getattr(msg, "token", None)
        if token is None:
            return 0
        for m in self.members.values():
            j = P.steps_to(token, m["tip"], self.config.max_skip)
            if j:
                return j
        return 0

    def process_note(self, note: Note) -> None:
        if note.id in self.seen:
            return
        self.seen.add(note.id)
        self.height = max(self.height, note.height)
        if note.height < self.start_height:
            return
        try:
            msg = P.parse(note.memo)
        except P.ProtocolError as exc:
            if note.memo and note.memo.startswith(P.TAG):
                self._log(note.height, "rejected", f"note {note.id[:12]} rejected: {exc}")
            return
        if isinstance(msg, P.Join):
            self._on_join(note, msg)
            return
        if isinstance(msg, P.Tip):
            self._on_tip(note, msg)
            return
        if not isinstance(msg, (P.Post, P.Reply, P.DM, P.Rotate)):
            self._log(note.height, "rejected", f"{type(msg).__name__} is not accepted from members")
            return
        nym = self._authenticate(note, msg.token)
        if nym is None:
            return
        if isinstance(msg, P.Rotate):
            self._on_rotate(note, nym, msg)
        elif isinstance(msg, P.Post):
            self._on_post(note, nym, msg)
        elif isinstance(msg, P.Reply):
            self._on_reply(note, nym, msg)
        else:
            self._on_dm(note, nym, msg)

    # ---------------------------------------------------------------- joins

    def _on_join(self, note: Note, msg: P.Join) -> None:
        ih = P.invite_hash(msg.invite)
        inv = self.invites.get(ih)
        if inv is None:
            self._log(note.height, "rejected", f"JOIN with unknown invite code {msg.invite[:6]}…")
            return
        if inv["used"]:
            self._log(note.height, "rejected", f"JOIN with invite {msg.invite[:6]}… that was already used")
            if msg.inbox:
                self._action(f"notice:{note.id}", "notice", [(msg.inbox, 0, P.encode_notice("join", "invite already used"))])
            return
        if any(m["anchor"] == msg.anchor for m in self.members.values()) or msg.anchor in self.used_tokens:
            self._log(note.height, "rejected", "JOIN reuses an existing anchor")
            return
        nym = P.nym_of(msg.anchor)
        inv.update(used=True, height=note.height)
        self.members[nym] = {
            "nym": nym,
            "anchor": msg.anchor,
            "tip": msg.anchor,
            "tokens_left": self.config.chain_length,
            "inbox": msg.inbox,  # private
            "joined": note.height,
            "log": [],  # public: every accepted token in order
            "recent": [],
        }
        self._log(note.height, "join", f"new member {nym} (invite accepted, {'private inbox' if msg.inbox else 'no inbox'})")
        if msg.inbox:
            self._action(f"welcome:{nym}", "welcome", [(msg.inbox, 0, P.encode_welcome(nym, self.config.chain_length))])

    # -------------------------------------------------------- authentication

    def _authenticate(self, note: Note, token: str) -> str | None:
        """Find the member whose hash chain this token extends; advance their chain."""
        if token in self.used_tokens:
            self._log(note.height, "rejected", f"replayed token {token[:10]}… (already used by {self.used_tokens[token]})")
            return None
        for nym, m in self.members.items():
            j = P.steps_to(token, m["tip"], self.config.max_skip)
            if j:
                m["tip"] = token
                m["tokens_left"] -= j
                self.used_tokens[token] = nym
                m["log"].append({"height": note.height, "token": token, "steps": j, "kind": None, "ref": None})
                return nym
        self._log(note.height, "rejected", f"token {token[:10]}… does not extend any member's chain (forged)")
        return None

    def _record(self, nym: str, kind: str, ref: str | None) -> None:
        entry = self.members[nym]["log"][-1]
        entry["kind"], entry["ref"] = kind, ref

    def _notice(self, nym: str, key: str, ref: str, text: str) -> None:
        inbox = self.members[nym]["inbox"]
        if inbox:
            self._action(f"notice:{key}", "notice", [(inbox, 0, P.encode_notice(ref, text))])

    def _rate_ok(self, note: Note, nym: str) -> bool:
        m = self.members[nym]
        m["recent"] = [h for h in m["recent"] if note.height - h < self.config.rate_window]
        if len(m["recent"]) >= self.config.rate_limit:
            self._record(nym, "rejected", "rate limit")
            self._log(note.height, "rejected", f"{nym}: rate limit ({self.config.rate_limit} per {self.config.rate_window} blocks)")
            self._notice(nym, note.id, "rate", "rate limit reached, try again later")
            return False
        m["recent"].append(note.height)
        return True

    def _postage_ok(self, note: Note, nym: str, needed: int) -> bool:
        if note.amount_zat < needed:
            self._record(nym, "rejected", "postage")
            self._log(note.height, "rejected", f"{nym}: postage {P.zec(note.amount_zat)} below {P.zec(needed)} TAZ")
            self._notice(nym, note.id, "postage", f"needs {P.zec(needed)} TAZ postage")
            return False
        self.postage_total += note.amount_zat
        return True

    # --------------------------------------------------------------- actions

    def _on_rotate(self, note: Note, nym: str, msg: P.Rotate) -> None:
        m = self.members[nym]
        if msg.new_anchor in self.used_tokens or any(x["anchor"] == msg.new_anchor for x in self.members.values()):
            self._record(nym, "rejected", "rotate")
            self._log(note.height, "rejected", f"{nym}: ROTATE to an anchor already seen")
            return
        m["tip"] = msg.new_anchor
        m["tokens_left"] = self.config.chain_length
        self._record(nym, "rotate", msg.new_anchor)
        self._log(note.height, "rotate", f"{nym} moved to a new hash chain (same pseudonym)")

    def _new_post(self, note: Note, nym: str, kind: str, channel: str, parent: str | None, text: str) -> dict:
        post = {
            "id": f"p{len(self.posts) + 1}",
            "kind": kind,
            "channel": channel,
            "parent": parent,
            "nym": nym,
            "text": text,
            "text_sha256": text_hash(text),
            "height": note.height,
            "txid": note.txid,
            "token": self.members[nym]["tip"],
        }
        self.posts.append(post)
        return post

    def _on_post(self, note: Note, nym: str, msg: P.Post) -> None:
        if not self._postage_ok(note, nym, self.config.postage_zat) or not self._rate_ok(note, nym):
            return
        post = self._new_post(note, nym, "post", msg.channel, None, msg.text)
        self._record(nym, "post", post["id"])
        self._log(note.height, "post", f"{post['id']} #{msg.channel} by {nym}: {msg.text[:70]}")

    def _find_post(self, pid: str) -> dict | None:
        for p in self.posts:
            if p["id"] == pid:
                return p
        return None

    def _on_reply(self, note: Note, nym: str, msg: P.Reply) -> None:
        parent = self._find_post(msg.post_id)
        if parent is None:
            self._record(nym, "rejected", msg.post_id)
            self._log(note.height, "rejected", f"{nym}: reply to unknown post {msg.post_id}")
            self._notice(nym, note.id, msg.post_id, "no such post")
            return
        if not self._postage_ok(note, nym, self.config.postage_zat) or not self._rate_ok(note, nym):
            return
        root = parent["parent"] or parent["id"]
        post = self._new_post(note, nym, "reply", parent["channel"], root, msg.text)
        self._record(nym, "reply", post["id"])
        self._log(note.height, "reply", f"{post['id']} reply to {root} by {nym}: {msg.text[:60]}")

    def _on_dm(self, note: Note, nym: str, msg: P.DM) -> None:
        if P.is_post_id(msg.target):
            post = self._find_post(msg.target)
            to = post["nym"] if post else None
        else:
            to = msg.target if msg.target in self.members else None
        if to is None:
            self._record(nym, "rejected", "dm")
            self._log(note.height, "rejected", f"{nym}: DM to unknown {msg.target}")
            self._notice(nym, note.id, msg.target, "no such post or member")
            return
        if not self.members[to]["inbox"]:
            self._record(nym, "rejected", "dm")
            self._log(note.height, "rejected", f"{nym}: DM to {to}, who has no private inbox")
            self._notice(nym, note.id, msg.target, "recipient does not accept private messages")
            return
        if not self._postage_ok(note, nym, self.config.dm_postage_zat) or not self._rate_ok(note, nym):
            return
        self._record(nym, "dm", None)  # recipient and text stay private
        self._action(f"dm:{note.id}", "dm", [(self.members[to]["inbox"], 0, P.encode_dmfwd(msg.target, nym, msg.text))])
        self._log(note.height, "dm", f"{nym} sent a private message; forwarded to the recipient's inbox (recipient and text not published)")

    def _on_tip(self, note: Note, msg: P.Tip) -> None:
        """A tip carries no token: whoever sent it stays anonymous, even to the board.
        The board forwards the value to the author's private inbox."""
        if P.is_post_id(msg.target):
            post = self._find_post(msg.target)
            to = post["nym"] if post else None
        else:
            to = msg.target if msg.target in self.members else None
        if note.amount_zat < self.config.tip_min_zat:
            self._log(note.height, "rejected", f"tip of {P.zec(note.amount_zat)} TAZ below the {P.zec(self.config.tip_min_zat)} minimum, kept as postage")
            self.postage_total += note.amount_zat
            return
        if to is None or not self.members[to]["inbox"]:
            self.tips_kept += note.amount_zat
            self._log(note.height, "rejected", f"tip for {msg.target}: {'unknown target' if to is None else 'author has no inbox'}, held by the board")
            return
        value = note.amount_zat - self.config.tip_fee_zat
        self.tips[msg.target] = self.tips.get(msg.target, 0) + 1
        self._action(f"tip:{note.id}", "tip", [(self.members[to]["inbox"], value, P.encode_tipfwd(msg.target, msg.note))])
        self._log(note.height, "tip", f"anonymous tip for {msg.target} forwarded privately (sender unknown, amount not published)")

    # -------------------------------------------------------------- outgoing

    def _action(self, action_id: str, kind: str, outputs: list) -> None:
        if action_id in self.actions:
            return
        self.actions[action_id] = {
            "id": action_id,
            "kind": kind,
            "outputs": [{"address": a, "zat": z, "memo": memo} for a, z, memo in outputs],
            "status": "pending",
            "txid": None,
        }

    def pending_actions(self) -> list:
        return [a for a in self.actions.values() if a["status"] == "pending"]

    def mark_sent(self, action_id: str, txid: str) -> None:
        a = self.actions[action_id]
        a["status"] = "sent"
        a["txid"] = txid
        # After delivery the board forgets DM text and recipient address.
        if a["kind"] in ("dm", "tip"):
            for o in a["outputs"]:
                o["memo"] = "(delivered, text erased)"
                o["address"] = "(erased)"
        self._log(self.height, "sent", f"{a['kind']} delivered in shielded tx {txid[:12]}…")

    # -------------------------------------------------------------- utilities

    def _log(self, height: int, kind: str, text: str) -> None:
        self.events.append({"height": height, "kind": kind, "text": text})

    def to_json(self) -> str:
        d = {k: getattr(self, k) for k in ("invites", "members", "used_tokens", "posts", "hidden", "actions",
                                           "events", "height", "start_height", "postage_total", "tips", "tips_kept")}
        d["seen"] = sorted(self.seen)
        return json.dumps(d, indent=1)

    @classmethod
    def from_json(cls, text: str, config: Config | None = None) -> "Engine":
        d = json.loads(text)
        e = cls(config or Config())
        for k in ("invites", "members", "used_tokens", "posts", "hidden", "actions", "events", "height",
                  "start_height", "postage_total", "tips", "tips_kept"):
            setattr(e, k, d.get(k, getattr(e, k)))
        e.seen = set(d["seen"])
        return e

    def public_view(self) -> dict:
        """Everything here is safe to publish: no addresses, no invite codes, no DM texts."""
        posts = []
        for p in self.posts:
            row = {k: p[k] for k in ("id", "kind", "channel", "parent", "nym", "text", "text_sha256", "height", "txid", "token")}
            row["tips"] = self.tips.get(p["id"], 0)
            if p["id"] in self.hidden:
                row["text"] = None
                row["hidden"] = self.hidden[p["id"]]
            posts.append(row)
        members = [
            {"nym": m["nym"], "anchor": m["anchor"], "joined": m["joined"], "tokens_left": m["tokens_left"],
             "has_inbox": bool(m["inbox"]), "log": [{k: e[k] for k in ("height", "token", "steps", "kind", "ref")} for e in m["log"]]}
            for m in self.members.values()
        ]
        return {
            "height": self.height,
            "posts": posts,
            "members": members,
            "invites": {"issued": len(self.invites), "used": sum(1 for i in self.invites.values() if i["used"])},
            "postage_total": P.zec(self.postage_total),
            "events": self.events[-80:],
        }

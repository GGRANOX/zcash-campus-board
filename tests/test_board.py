"""Unit tests for the board protocol, engine and public audit (no network needed)."""

import copy
import json
import unittest

from board import protocol as P
from board.audit import audit
from board.engine import Config, Engine, Note

INBOX_A = "uregtest1" + "a" * 100
INBOX_B = "uregtest1" + "b" * 100


class Client:
    """Minimal in-memory member: a secret chain and a counter."""

    def __init__(self):
        self.secret = P.new_secret()
        self.anchor = P.anchor_of(self.secret)
        self.nym = P.nym_of(self.anchor)
        self.used = 0

    def token(self):
        t = P.token_for(self.secret, self.used)
        self.used += 1
        return t


class Base(unittest.TestCase):
    def setUp(self):
        self.e = Engine(Config())
        self.codes = [P.new_invite() for _ in range(3)]
        self.e.add_invites(P.invite_hash(c) for c in self.codes)
        self.n = 0
        self.alice, self.bob = Client(), Client()
        self.feed(P.encode_join(self.codes[0], self.alice.anchor, INBOX_A), height=10)
        self.feed(P.encode_join(self.codes[1], self.bob.anchor, INBOX_B), height=10)

    def note(self, memo, amount=0, height=20):
        self.n += 1
        return Note(txid=f"{self.n:064x}", outindex=0, amount_zat=amount, memo=memo, height=height)

    def feed(self, memo, amount=0, height=20):
        n = self.note(memo, amount, height)
        self.e.process_notes([n])
        return n

    def post(self, who, text, channel="general", amount=10_000, height=20):
        return self.feed(P.encode_post(who.token(), channel, text), amount, height)

    def last_event(self):
        return self.e.events[-1]


class ProtocolTests(unittest.TestCase):
    def test_chain_links_hash_down_to_anchor(self):
        c = Client()
        t1, t2 = c.token(), c.token()
        self.assertEqual(P.h(t1), c.anchor)
        self.assertEqual(P.h(t2), t1)
        self.assertEqual(P.steps_to(t2, c.anchor), 2)
        self.assertEqual(P.steps_to(c.anchor, t1), 0)

    def test_nym_is_deterministic_and_readable(self):
        a = P.anchor_of(P.new_secret())
        self.assertEqual(P.nym_of(a), P.nym_of(a))
        self.assertRegex(P.nym_of(a), r"^[a-z]+-[a-z]+-[0-9a-f]{4}$")

    def test_roundtrip_messages(self):
        tok = "ab" * 32
        self.assertEqual(P.parse(P.encode_post(tok, "dorm", "hi  there\n")), P.Post(tok, "dorm", "hi there"))
        self.assertEqual(P.parse(P.encode_reply(tok, "p3", "ok")), P.Reply(tok, "p3", "ok"))
        self.assertEqual(P.parse(P.encode_dm(tok, "quiet-otter-3fa2", "hey")), P.DM(tok, "quiet-otter-3fa2", "hey"))
        self.assertEqual(P.parse(P.encode_join("0" * 32, tok, INBOX_A)), P.Join("0" * 32, tok, INBOX_A))
        self.assertEqual(P.parse(P.encode_join("0" * 32, tok)).inbox, None)
        self.assertEqual(P.parse(P.encode_tip("p4", "thanks")), P.Tip("p4", "thanks"))
        self.assertEqual(P.parse(P.encode_tip("p4")), P.Tip("p4", ""))

    def test_bad_memos_rejected(self):
        for memo in ("", "hello", "ZBOARD1 POST xyz general hi", "ZBOARD1 POST " + "a" * 64 + " Bad_Chan hi",
                     "ZBOARD1 JOIN 123 " + "a" * 64, "ZBOARD1 REPLY " + "a" * 64 + " 12 hi"):
            with self.assertRaises(P.ProtocolError):
                P.parse(memo)

    def test_post_ids_and_nyms_are_not_confused(self):
        self.assertTrue(P.is_post_id("p12"))
        self.assertFalse(P.is_post_id("polar-panda-0a1b"))

    def test_memo_limit(self):
        with self.assertRaises(P.ProtocolError):
            P.encode_post("a" * 64, "general", "x" * 500)
        P.encode_post("a" * 64, "general", "x" * P.max_text_bytes("POST"))


class AccessTests(Base):
    def test_members_joined_with_welcome(self):
        self.assertEqual(set(self.e.members), {self.alice.nym, self.bob.nym})
        kinds = sorted(a["kind"] for a in self.e.pending_actions())
        self.assertEqual(kinds, ["welcome", "welcome"])

    def test_invite_is_one_time(self):
        carol = Client()
        self.feed(P.encode_join(self.codes[0], carol.anchor, None))
        self.assertNotIn(carol.nym, self.e.members)
        self.assertIn("already used", self.last_event()["text"])

    def test_unknown_invite_rejected(self):
        carol = Client()
        self.feed(P.encode_join(P.new_invite(), carol.anchor, None))
        self.assertNotIn(carol.nym, self.e.members)

    def test_invite_codes_are_not_stored(self):
        self.assertNotIn(self.codes[0], self.e.to_json())


class IdentityTests(Base):
    def test_post_accepted_and_chain_advances(self):
        self.post(self.alice, "Heating is off on floor 4")
        p = self.e.posts[-1]
        self.assertEqual((p["id"], p["nym"], p["text"]), ("p1", self.alice.nym, "Heating is off on floor 4"))
        self.assertEqual(self.e.members[self.alice.nym]["tokens_left"], P.CHAIN_LENGTH - 1)

    def test_forged_token_rejected(self):
        self.feed(P.encode_post(P.new_secret(), "general", "I am Alice, trust me"), 10_000)
        self.assertEqual(self.e.posts, [])
        self.assertIn("forged", self.last_event()["text"])

    def test_replayed_public_token_rejected(self):
        self.post(self.alice, "first")
        stolen = self.e.posts[-1]["token"]  # visible to everyone on the board
        self.feed(P.encode_post(stolen, "general", "fake Alice"), 10_000)
        self.assertEqual(len(self.e.posts), 1)
        self.assertIn("replayed", self.last_event()["text"])

    def test_older_link_cannot_be_used_after_newer(self):
        t1, t2 = self.alice.token(), self.alice.token()
        self.feed(P.encode_post(t2, "general", "second"), 10_000)
        self.feed(P.encode_post(t1, "general", "first, too late"), 10_000)
        self.assertEqual([p["text"] for p in self.e.posts], ["second"])

    def test_same_block_out_of_order_is_reordered(self):
        t1, t2 = self.alice.token(), self.alice.token()
        n2 = self.note(P.encode_post(t2, "general", "two"), 10_000, height=30)
        n1 = self.note(P.encode_post(t1, "general", "one"), 10_000, height=30)
        n1 = Note("f" * 64, 0, n1.amount_zat, n1.memo, 30)  # sorts after n2 by txid
        self.e.process_notes([n2, n1])
        self.assertEqual([p["text"] for p in self.e.posts], ["one", "two"])

    def test_skipped_links_are_tolerated(self):
        self.alice.token()  # lost transaction
        self.post(self.alice, "after a gap")
        self.assertEqual(len(self.e.posts), 1)
        self.assertEqual(self.e.members[self.alice.nym]["tokens_left"], P.CHAIN_LENGTH - 2)

    def test_rotate_keeps_pseudonym(self):
        new = Client()
        self.feed(P.encode_rotate(self.alice.token(), new.anchor))
        new.nym = self.alice.nym
        self.post(new, "from my new chain")
        self.assertEqual(self.e.posts[-1]["nym"], self.alice.nym)
        self.assertEqual(audit(self.e.public_view()), [])


class CommunicationTests(Base):
    def test_reply_threads_under_root(self):
        self.post(self.alice, "root")
        self.feed(P.encode_reply(self.bob.token(), "p1", "reply one"), 10_000)
        self.feed(P.encode_reply(self.alice.token(), "p2", "reply to reply"), 10_000)
        self.assertEqual([p["parent"] for p in self.e.posts], [None, "p1", "p1"])

    def test_dm_forwarded_to_private_inbox_only(self):
        self.post(self.alice, "anyone on floor 4?")
        self.feed(P.encode_dm(self.bob.token(), "p1", "me, room 412"), 20_000)
        dm = [a for a in self.e.pending_actions() if a["kind"] == "dm"][0]
        self.assertEqual(dm["outputs"][0]["address"], INBOX_A)
        self.assertIn(self.bob.nym, dm["outputs"][0]["memo"])
        public = json.dumps(self.e.public_view())
        self.assertNotIn("room 412", public)
        self.assertNotIn(INBOX_A, public)

    def test_dm_by_pseudonym(self):
        self.feed(P.encode_dm(self.alice.token(), self.bob.nym, "hi bob"), 20_000)
        dm = [a for a in self.e.pending_actions() if a["kind"] == "dm"][0]
        self.assertEqual(dm["outputs"][0]["address"], INBOX_B)

    def test_dm_text_erased_after_delivery(self):
        self.feed(P.encode_dm(self.alice.token(), self.bob.nym, "secret plan"), 20_000)
        dm = [a for a in self.e.pending_actions() if a["kind"] == "dm"][0]
        self.e.mark_sent(dm["id"], "ab" * 32)
        self.assertNotIn("secret plan", self.e.to_json())
        self.assertNotIn(INBOX_B, json.dumps(self.e.actions[dm["id"]]))

    def test_dm_to_member_without_inbox_rejected(self):
        carol = Client()
        self.feed(P.encode_join(self.codes[2], carol.anchor, None))
        self.feed(P.encode_dm(self.alice.token(), carol.nym, "hi"), 20_000)
        self.assertFalse(any(a["kind"] == "dm" for a in self.e.pending_actions()))
        self.assertIn("no private inbox", self.last_event()["text"])

    def test_postage_required(self):
        self.post(self.alice, "free post?", amount=0)
        self.assertEqual(self.e.posts, [])
        self.assertTrue(any(a["kind"] == "notice" for a in self.e.pending_actions()))

    def test_rate_limit(self):
        for i in range(7):
            self.post(self.alice, f"spam {i}", height=40)
        self.assertEqual(len(self.e.posts), Config().rate_limit)


class TipTests(Base):
    def setUp(self):
        super().setUp()
        self.post(self.alice, "deadline is Sunday 23:59")

    def test_tip_forwarded_with_value_to_author_inbox(self):
        self.feed(P.encode_tip("p1", "thanks!"), amount=1_000_000)
        tip = [a for a in self.e.pending_actions() if a["kind"] == "tip"][0]
        out = tip["outputs"][0]
        self.assertEqual((out["address"], out["zat"]), (INBOX_A, 1_000_000 - Config().tip_fee_zat))
        self.assertEqual(P.parse(out["memo"]), P.TipForward("p1", "thanks!"))

    def test_tip_carries_no_identity(self):
        before = {n: m["tokens_left"] for n, m in self.e.members.items()}
        self.feed(P.encode_tip(self.alice.nym), amount=500_000)
        self.assertEqual(before, {n: m["tokens_left"] for n, m in self.e.members.items()})
        view = json.dumps(self.e.public_view())
        self.assertNotIn("500000", view)
        self.assertNotIn("0.00490000", view)

    def test_tip_count_public_amount_and_note_not(self):
        self.feed(P.encode_tip("p1", "you saved my grade"), amount=1_000_000)
        tip = [a for a in self.e.pending_actions() if a["kind"] == "tip"][0]
        self.e.mark_sent(tip["id"], "cd" * 32)
        self.assertEqual(self.e.public_view()["posts"][0]["tips"], 1)
        self.assertNotIn("saved my grade", self.e.to_json())
        self.assertEqual(audit(self.e.public_view()), [])

    def test_tip_below_minimum_not_forwarded(self):
        self.feed(P.encode_tip("p1"), amount=5_000)
        self.assertFalse(any(a["kind"] == "tip" for a in self.e.pending_actions()))

    def test_tip_to_author_without_inbox_held(self):
        carol = Client()
        self.feed(P.encode_join(self.codes[2], carol.anchor, None))
        self.feed(P.encode_tip(carol.nym), amount=1_000_000)
        self.assertFalse(any(a["kind"] == "tip" for a in self.e.pending_actions()))
        self.assertEqual(self.e.tips_kept, 1_000_000)


class AuditTests(Base):
    def setUp(self):
        super().setUp()
        self.post(self.alice, "hello")
        self.feed(P.encode_reply(self.bob.token(), "p1", "hi"), 10_000)
        self.feed(P.encode_dm(self.bob.token(), "p1", "meet at room 412"), 20_000)
        self.post(self.alice, "second")

    def test_honest_board_passes(self):
        self.assertEqual(audit(self.e.public_view()), [])

    def test_operator_cannot_invent_a_post(self):
        view = copy.deepcopy(self.e.public_view())
        view["posts"].append({**view["posts"][0], "id": "p9", "text": "Alice loves the dean", "token": P.new_secret()})
        view["posts"][-1]["text_sha256"] = P.h("Alice loves the dean".encode().hex())
        self.assertTrue(any("forged" in p for p in audit(view)))

    def test_operator_cannot_edit_text_silently(self):
        view = copy.deepcopy(self.e.public_view())
        view["posts"][0]["text"] = "edited"
        self.assertTrue(any("hash" in p for p in audit(view)))

    def test_public_view_has_no_secrets(self):
        public = json.dumps(self.e.public_view())
        for secret in (INBOX_A, INBOX_B, self.codes[0], self.alice.secret, "room 412", self.alice.nym + " ->"):
            self.assertNotIn(secret, public)

    def test_hidden_post_keeps_chain_record(self):
        self.e.set_hidden({"p1": "off-topic"})
        view = self.e.public_view()
        self.assertIsNone(view["posts"][0]["text"])
        self.assertEqual(audit(view), [])

    def test_state_survives_restart(self):
        e2 = Engine.from_json(self.e.to_json(), Config())
        self.assertEqual(e2.public_view(), self.e.public_view())
        self.feed(P.encode_post(self.alice.token(), "general", "after restart"), 10_000)


if __name__ == "__main__":
    unittest.main()

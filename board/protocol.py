"""Zcash Campus Board wire protocol.

Every message is the memo of a shielded (Orchard) Zcash transaction. Memos are
UTF-8 text, at most 512 bytes, space separated and prefixed with the protocol
tag, so the board ignores unrelated payments.

Member -> board
  ZBOARD1 JOIN   <invite_code> <anchor> [inbox_address]     amount: any (0 is fine)
  ZBOARD1 POST   <token> <channel> <text...>                amount >= postage
  ZBOARD1 REPLY  <token> <post_id> <text...>                amount >= postage
  ZBOARD1 DM     <token> <post_id|nym> <text...>            amount >= dm postage
  ZBOARD1 ROTATE <token> <new_anchor>                       amount: any
  ZBOARD1 TIP    <post_id|nym> [note...]                    amount: the tip (no token:
                                                            the tipper stays anonymous,
                                                            even to the board)

Board -> member (only to members who gave an inbox address)
  ZBOARD1 WELCOME <nym> <tokens_left>
  ZBOARD1 DMFWD   <ref> <from_nym> <text...>
  ZBOARD1 NOTICE  <ref> <text...>
  ZBOARD1 TIPFWD  <ref> <note...>                           amount: tip minus one tx fee

Pseudonyms are one-way hash chains (the S/KEY idea):
  x_0 = random 32 bytes (kept secret by the member)
  x_i = sha256(x_{i-1})
  anchor = x_N, published when joining
Every POST/REPLY/DM/ROTATE carries the next unused link x_{N-1}, x_{N-2}, ...
The board accepts a token t only if sha256^j(t) equals the last link it saw
(j <= MAX_SKIP). Because sha256 cannot be inverted, nobody who has only seen
earlier links, the board operator included, can produce the next one. The
board publishes every accepted token, so anyone can re-check every post.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass

TAG = "ZBOARD1"
MEMO_MAX_BYTES = 512
CHAIN_LENGTH = 1000
MAX_SKIP = 16

_HEX32 = re.compile(r"^[0-9a-f]{32}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_CHANNEL = re.compile(r"^[a-z0-9-]{1,16}$")
_POST_ID = re.compile(r"^p[0-9]{1,6}$")
_NYM = re.compile(r"^[a-z]+-[a-z]+-[0-9a-f]{4}$")
_ADDR = re.compile(r"^(u1|utest1|uregtest1|zs1|ztestsapling1|zregtestsapling1)[0-9a-z]{20,500}$")

ADJECTIVES = (
    "amber", "brave", "calm", "clever", "cosmic", "curious", "dusty", "eager",
    "fuzzy", "gentle", "golden", "happy", "hidden", "icy", "jolly", "keen",
    "lucky", "mellow", "misty", "nimble", "polar", "quiet", "rapid", "rusty",
    "silent", "silver", "sleepy", "snowy", "sunny", "swift", "velvet", "witty",
)
ANIMALS = (
    "badger", "beaver", "bison", "crane", "falcon", "ferret", "finch", "fox",
    "gecko", "heron", "ibis", "koala", "lemur", "lynx", "marmot", "moose",
    "newt", "otter", "owl", "panda", "puffin", "quail", "raven", "seal",
    "sparrow", "stoat", "tapir", "tiger", "walrus", "wolf", "yak", "zebra",
)


class ProtocolError(ValueError):
    """Raised when a memo is not a valid board message."""


# ------------------------------------------------------------- hash chains


def h(hex_value: str) -> str:
    return hashlib.sha256(bytes.fromhex(hex_value)).hexdigest()


def new_secret() -> str:
    return secrets.token_hex(32)


def chain_link(secret_hex: str, i: int) -> str:
    """x_i of the chain started by secret_hex (x_0 = secret)."""
    x = secret_hex
    for _ in range(i):
        x = h(x)
    return x


def anchor_of(secret_hex: str, length: int = CHAIN_LENGTH) -> str:
    return chain_link(secret_hex, length)


def token_for(secret_hex: str, used: int, length: int = CHAIN_LENGTH) -> str:
    """The token for a member's next action after `used` actions."""
    if used >= length:
        raise ProtocolError("hash chain exhausted, rotate first")
    return chain_link(secret_hex, length - 1 - used)


def steps_to(token: str, tip: str, max_skip: int = MAX_SKIP) -> int:
    """Return j (1..max_skip) such that sha256^j(token) == tip, or 0."""
    if not _HEX64.match(token or ""):
        return 0
    x = token
    for j in range(1, max_skip + 1):
        x = h(x)
        if hmac.compare_digest(x, tip):
            return j
    return 0


def nym_of(anchor: str) -> str:
    """Human-friendly pseudonym derived from a chain anchor, e.g. quiet-otter-3fa2."""
    d = hashlib.sha256(f"{TAG}|nym|{anchor}".encode()).digest()
    return f"{ADJECTIVES[d[0] % 32]}-{ANIMALS[d[1] % 32]}-{d[2:4].hex()}"


def new_invite() -> str:
    return secrets.token_hex(16)


def invite_hash(code: str) -> str:
    return hashlib.sha256(f"{TAG}|invite|{code}".encode()).hexdigest()


# --------------------------------------------------------------- messages


@dataclass(frozen=True)
class Join:
    invite: str
    anchor: str
    inbox: str | None


@dataclass(frozen=True)
class Post:
    token: str
    channel: str
    text: str


@dataclass(frozen=True)
class Reply:
    token: str
    post_id: str
    text: str


@dataclass(frozen=True)
class DM:
    token: str
    target: str  # post id or nym
    text: str


@dataclass(frozen=True)
class Rotate:
    token: str
    new_anchor: str


@dataclass(frozen=True)
class Tip:
    target: str  # post id or nym
    note: str


@dataclass(frozen=True)
class TipForward:
    ref: str
    note: str


@dataclass(frozen=True)
class Welcome:
    nym: str
    tokens_left: int


@dataclass(frozen=True)
class DMForward:
    ref: str
    from_nym: str
    text: str


@dataclass(frozen=True)
class Notice:
    ref: str
    text: str


def _check_len(memo: str) -> str:
    if len(memo.encode()) > MEMO_MAX_BYTES:
        raise ProtocolError("memo longer than 512 bytes")
    return memo


def clean_text(text: str) -> str:
    """Collapse whitespace; the board shows text only, never HTML."""
    return re.sub(r"\s+", " ", text).strip()


def encode_join(invite: str, anchor: str, inbox: str | None = None) -> str:
    return _check_len(f"{TAG} JOIN {invite} {anchor}" + (f" {inbox}" if inbox else ""))


def encode_post(token: str, channel: str, text: str) -> str:
    return _check_len(f"{TAG} POST {token} {channel} {clean_text(text)}")


def encode_reply(token: str, post_id: str, text: str) -> str:
    return _check_len(f"{TAG} REPLY {token} {post_id} {clean_text(text)}")


def encode_dm(token: str, target: str, text: str) -> str:
    return _check_len(f"{TAG} DM {token} {target} {clean_text(text)}")


def encode_rotate(token: str, new_anchor: str) -> str:
    return _check_len(f"{TAG} ROTATE {token} {new_anchor}")


def encode_tip(target: str, note: str = "") -> str:
    return _check_len(f"{TAG} TIP {target} {clean_text(note)}".rstrip())


def encode_tipfwd(ref: str, note: str = "") -> str:
    return _check_len(f"{TAG} TIPFWD {ref} {clean_text(note)}".rstrip())


def encode_welcome(nym: str, tokens_left: int) -> str:
    return _check_len(f"{TAG} WELCOME {nym} {tokens_left}")


def encode_dmfwd(ref: str, from_nym: str, text: str) -> str:
    return _check_len(f"{TAG} DMFWD {ref} {from_nym} {clean_text(text)}")


def encode_notice(ref: str, text: str) -> str:
    return _check_len(f"{TAG} NOTICE {ref} {clean_text(text)}")


def max_text_bytes(kind: str, target: str = "general") -> int:
    """How many bytes of text fit in a POST/REPLY/DM memo."""
    head = len(f"{TAG} {kind} {'0' * 64} {target} ".encode())
    return MEMO_MAX_BYTES - head


def decode_memo_hex(memo_hex: str) -> str | None:
    """Decode a zcashd memo field (hex, zero padded) into text.

    Returns None for empty memos (0xF6...) and non-text memos (first byte > 0xF4).
    """
    try:
        raw = bytes.fromhex(memo_hex)
    except ValueError:
        return None
    if not raw or raw[0] > 0xF4:
        return None
    raw = raw.rstrip(b"\x00")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def parse(memo_text: str | None):
    """Parse a memo into a message object, or raise ProtocolError."""
    if not memo_text:
        raise ProtocolError("empty memo")
    parts = memo_text.strip().split(" ")
    if len(parts) < 2 or parts[0] != TAG:
        raise ProtocolError("not a board memo")
    kind, args = parts[1], parts[2:]

    def text_from(i: int) -> str:
        t = clean_text(" ".join(args[i:]))
        if not t:
            raise ProtocolError("empty text")
        return t

    if kind == "JOIN" and len(args) in (2, 3):
        if not _HEX32.match(args[0]):
            raise ProtocolError("bad invite code")
        if not _HEX64.match(args[1]):
            raise ProtocolError("bad anchor")
        inbox = args[2] if len(args) == 3 else None
        if inbox is not None and not _ADDR.match(inbox):
            raise ProtocolError("bad inbox address")
        return Join(args[0], args[1], inbox)
    if kind in ("POST", "REPLY", "DM", "ROTATE") and len(args) >= 2:
        if not _HEX64.match(args[0]):
            raise ProtocolError("bad token")
        if kind == "ROTATE":
            if len(args) != 2 or not _HEX64.match(args[1]):
                raise ProtocolError("bad new anchor")
            return Rotate(args[0], args[1])
        if len(args) < 3:
            raise ProtocolError("missing text")
        if kind == "POST":
            if not _CHANNEL.match(args[1]):
                raise ProtocolError("bad channel name")
            return Post(args[0], args[1], text_from(2))
        if kind == "REPLY":
            if not _POST_ID.match(args[1]):
                raise ProtocolError("bad post id")
            return Reply(args[0], args[1], text_from(2))
        if not (_POST_ID.match(args[1]) or _NYM.match(args[1])):
            raise ProtocolError("bad DM target")
        return DM(args[0], args[1], text_from(2))
    if kind == "TIP" and len(args) >= 1:
        if not (_POST_ID.match(args[0]) or _NYM.match(args[0])):
            raise ProtocolError("bad tip target")
        return Tip(args[0], clean_text(" ".join(args[1:])))
    if kind == "TIPFWD" and len(args) >= 1:
        return TipForward(args[0], " ".join(args[1:]))
    if kind == "WELCOME" and len(args) == 2:
        return Welcome(args[0], int(args[1]))
    if kind == "DMFWD" and len(args) >= 3:
        return DMForward(args[0], args[1], " ".join(args[2:]))
    if kind == "NOTICE" and len(args) >= 2:
        return Notice(args[0], " ".join(args[1:]))
    raise ProtocolError(f"unknown or malformed message {kind!r}")


def is_post_id(value: str) -> bool:
    return bool(_POST_ID.match(value))


def zat(amount_zec) -> int:
    """Convert a ZEC amount (str/float/Decimal) to zatoshis without float drift."""
    from decimal import Decimal

    return int((Decimal(str(amount_zec)) * 100_000_000).to_integral_value())


def zec(zats: int) -> str:
    sign = "-" if zats < 0 else ""
    zats = abs(zats)
    return f"{sign}{zats // 100_000_000}.{zats % 100_000_000:08d}"

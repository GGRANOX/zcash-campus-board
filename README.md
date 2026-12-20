# Zcash Campus Board: anonymous, invite-only student board on shielded memos

A message board for one campus where students post under pseudonyms, reply in threads and send each other private messages, and **every message travels as an encrypted memo of a shielded Zcash (Orchard) transaction**. Nobody, not other students, not the public page and not a chain observer, learns a student's Zcash address. Access is limited to people holding a one-time invite, and each pseudonym is backed by a hash chain, so **nobody can post under someone else's pseudonym, not even the board operator**, and anyone can check that.

Test funds only: TAZ / regtest coins. No real money.

| | |
|---|---|
| Category | II. Identity, Access & Communication (starter idea: Campus Message Board) |
| Challenge | None |
| Team | Artyom (GitHub `GGRANOX`), solo: idea, product decisions, review, demo |
| License | MIT |
| Network | Local Zcash **regtest** chain (real `zcashd` v6.20.0 nodes, NU6.1 rules, Orchard). Testnet: same RPC interface, see [Running on testnet](#running-on-testnet) |
| Demo video | Silent cut with captions: [`demo-out/zcash-campus-board-demo.mp4`](demo-out/zcash-campus-board-demo.mp4) (2:56). Narrated version: _Telegram post link goes here_ |
| Submitted version | _commit hash goes here_ |

## Problem and solution

Students often need a place to ask or report something without putting their name on it: the heating is off in the dorm, a deadline is unclear, a teacher's rule seems unfair. Today that happens in group chats (everyone sees your phone number and name) or in "anonymous" forms whose owner sees everything and can quietly edit or invent posts.

Zcash Campus Board gives that place four properties at once:

- **Access**: only people with a one-time invite can join. The board stores only hashes of invite codes, so if invites are handed out like raffle tickets, the board cannot tell which student is behind which pseudonym.
- **Identity without identity**: each student gets a stable pseudonym such as `calm-wolf-240c`. Every action reveals the next link of a secret SHA-256 hash chain (the S/KEY idea). Copying a public token, inventing one, or replaying an old one is rejected.
- **Private communication**: students can message the author of any post, or any pseudonym, privately. The board forwards the message as a shielded memo to the recipient's inbox address, which only the board knows. The sender never learns it, and the board erases the text after delivery.
- **Anonymous tips in TAZ**: liked an answer? Send its author a tip. The tip carries no chain token, so not even the board knows who sent it; the board forwards the value to the author's private inbox, so the tipper never learns the author's address either. The page shows only how many tips a post got. This is the one thing a plain anonymous forum can't do: reward a stranger with real value while both stay unknown to each other.
- **Verifiable honesty**: the board publishes every accepted chain link. Anyone can run the audit (or just open the page, which re-checks in the browser) and see that every post is signed by its author's chain. Each member's client also checks that the board published exactly what they sent.

Audience: student councils, dorms, study groups and clubs; more generally, any closed community that wants pseudonymous discussion with real anti-spam and real privacy.

## How it works

```
 student wallet                                  board wallet                       public page
   | JOIN: invite code + chain anchor [+ inbox]     |                                     |
   |----------------------------------------------->|  invite hash ok -> pseudonym         |
   | WELCOME calm-wolf-240c          (if inbox)     |------------------------------------>|
   |<-----------------------------------------------|                                     |
   | POST: next chain link + channel + text         |  sha256(link) == last link?         |
   |   + 0.0001 TAZ postage                         |  yes -> publish post + link ------->|
   |----------------------------------------------->|                                     |
   | DM to p1: next link + text + 0.0002 TAZ        |  forward to p1 author's inbox,      |
   |----------------------------------------------->|  erase text                         |
   |                                   other student <- DMFWD from calm-wolf-240c          |
```

Every arrow is an Orchard-to-Orchard Zcash transaction with a text memo (`board/protocol.py`):

| Message | Direction | Amount | Memo |
|---|---|---|---|
| JOIN | student → board | any (0 ok) | `ZBOARD1 JOIN <invite_code> <anchor> [inbox_address]` |
| POST | student → board | ≥ 0.0001 | `ZBOARD1 POST <token> <channel> <text>` |
| REPLY | student → board | ≥ 0.0001 | `ZBOARD1 REPLY <token> <post_id> <text>` |
| DM | student → board | ≥ 0.0002 | `ZBOARD1 DM <token> <post_id or pseudonym> <text>` |
| ROTATE | student → board | any | `ZBOARD1 ROTATE <token> <new_anchor>` |
| TIP | anyone → board | the tip, ≥ 0.001 | `ZBOARD1 TIP <post_id or pseudonym> [note]` (no token: the tipper stays anonymous) |
| TIPFWD | board → author | tip − 0.0001 fee | `ZBOARD1 TIPFWD <post_id or pseudonym> [note]` |
| WELCOME | board → student | 0 | `ZBOARD1 WELCOME <pseudonym> <links_left>` |
| DMFWD | board → student | 0 | `ZBOARD1 DMFWD <post_id or pseudonym> <from_pseudonym> <text>` |
| NOTICE | board → student | 0 | `ZBOARD1 NOTICE <ref> <reason>` |

Hash chain: the client picks a secret `x0` (32 random bytes), computes `x1 = sha256(x0)` … `x1000`, and publishes `x1000` as its anchor. Its first action carries `x999`, the next `x998`, and so on. The board accepts a token `t` only if `sha256^j(t)` equals the last link it accepted (up to 16 steps, so a lost transaction does not lock anyone out). Going from `x998` to `x997` means inverting SHA-256, so knowing every published link does not let anyone produce the next one. The pseudonym is derived from the anchor; `ROTATE` moves a member to a fresh chain without changing the pseudonym.

Rules (`board/engine.py`):

- Each invite works once. Unknown or reused invites are rejected (with a notice if the joiner gave an inbox).
- Postage 0.0001 TAZ per post or reply, 0.0002 TAZ per private message (pays the forwarding transaction). Underpaid messages are rejected and the member gets a notice.
- Rate limit: 5 actions per member per 20 blocks.
- Two actions of one member mined in the same block are applied in chain order.
- Members without an inbox cannot receive private messages; senders get a notice.
- Tips: at least 0.001 TAZ; the board keeps one transaction fee (0.0001) and forwards the rest. The member client checks on the public page that the author has an inbox before sending, because a tip to an author without one can't be forwarded or returned (the board doesn't know who sent it). Tip notes are erased after delivery; the page shows only the number of tips per post.
- Moderators can hide a post. The text disappears from the page, but its chain record and text hash stay public, so hiding is visible and cannot be passed off as "never posted".

## What works now

- Five real `zcashd` nodes on a private regtest network: miner, board, and three students (Alice, Bob, Carol), each with its own wallet.
- Board host: reads its wallet's shielded notes, runs the state machine, sends welcome messages, forwarded private messages and notices (several per transaction), saves its state atomically, and serves the public page and JSON at `http://127.0.0.1:8090`.
- Member CLI: join, post, reply, private message by post or pseudonym, anonymous tip, inbox, rotate, and audit of your own pseudonym.
- Admin CLI: issue invites, hide posts.
- Public audit tool and in-browser verification on the page.
- Verified end to end on chain with `scripts/demo.py` (log: `demo-out/demo-log.jsonl`, page: `demo-out/screens/`):
  three students join; a reused invite is rejected; posts and threaded replies appear under pseudonyms; Bob messages the author of a post and Alice answers his pseudonym, and both receive the messages in their own wallets; Carol tips Alice 0.01 TAZ for answering her question and Alice receives 0.0099 TAZ with Carol's note, without either learning the other's address; Carol's attempt to post with Alice's public token is rejected as a replay; a made-up token is rejected as forged; a post without postage is rejected and Bob gets a notice; the public audit passes on the real board and fails on a copy edited by a "dishonest operator"; a moderator hides an off-topic post and the audit still passes.

![Board page after the demo](demo-out/screens/board-2.png)

## Zcash integration

- **Why Zcash**: a pseudonymous board needs a private channel to submit messages, a way to pay small anti-spam fees without linking payments to people, and a private way to deliver replies. One shielded Orchard transaction with a memo gives all three: the memo carries the message, the value carries the postage, and the recipient's address and the amount stay encrypted.
- **Tools**: `zcashd` v6.20.0 JSON-RPC (`z_sendmany` with `FullPrivacy`, `z_listreceivedbyaddress`, `z_getaddressforaccount`, `z_listunspent`, `z_getoperationresult`), Orchard-only unified addresses, encrypted 512-byte memos, block height as the clock for rate limits.
- **Network**: local regtest with all upgrades through NU6.1 active from block 1. Testnet faucets and lightwalletd servers were not reachable from the build environment, so the recorded run is on regtest. Regtest runs the same consensus code and Orchard circuits as testnet and mainnet.
- **What an outside node sees** (`demo-out/chain-view.txt`, real output of `getrawtransaction` for the first post on the miner node, which has none of the keys): 0 transparent inputs and outputs, 2 Orchard actions, and only the network fee. Not visible: the text, the token, the postage, the sender, or that the transaction went to the board.

## Security and privacy model

| Threat | Defense | Evidence |
|---|---|---|
| Outsider joins | One-time invites, only hashes stored | `test_invite_is_one_time`, `test_invite_codes_are_not_stored`, demo scene 1 |
| Someone posts as another student by copying a public token | Each token is accepted once; older links can't follow newer ones | `test_replayed_public_token_rejected`, `test_older_link_cannot_be_used_after_newer`, demo scene 4 |
| Someone invents a token | A token must hash to the member's last link; SHA-256 preimage resistance | `test_forged_token_rejected`, demo scene 4 |
| Board operator invents a post under a pseudonym | Public audit: every post must be backed by its author's chain | `test_operator_cannot_invent_a_post`, demo scene 5 |
| Board operator edits a post | Published text hash plus member-side audit of what the client actually sent | `test_operator_cannot_edit_text_silently`, `member audit`, demo scene 5 |
| Spam | Postage in TAZ, rate limit, invites | `test_postage_required`, `test_rate_limit` |
| Learning a student's address | Addresses never leave the board's private state; DMs go through the board | `test_public_view_has_no_secrets`, `test_dm_forwarded_to_private_inbox_only` |
| Board database leak exposes old DMs | DM text and recipient address are erased once delivered | `test_dm_text_erased_after_delivery` |
| Linking a tipper to a tip | Tips carry no token; amounts and notes are not published | `test_tip_carries_no_identity`, `test_tip_count_public_amount_and_note_not` |
| Chain observer | All transfers are Orchard-to-Orchard with `FullPrivacy` | `demo-out/chain-view.txt` |
| Board restart | State saved atomically; notes processed once by `txid:index` | `test_state_survives_restart` |

**Trust assumptions, stated plainly**

- The board operator sees each member's optional inbox address and the text of private messages while forwarding them. A member who wants zero linkage can join without an inbox (they can still post, reply and send private messages, but cannot receive them).
- The operator chooses which invite goes to whom. If they record that, they can link a pseudonym to a person. The README and admin tool recommend handing out invites at random (printed slips from a box). Blind-signed invites would remove this trust and are listed below.
- The audit proves the operator can't put words in a member's mouth. It can't prove the operator didn't silently drop a message; the member's own `audit` shows which of their messages are missing.
- The public log shows when each pseudonym was active, including that it sent a private message (not to whom or what), because every chain link must be published for the audit.

## Installation and running

Prerequisites: Linux or macOS, Docker, Python 3.10+. No Python packages needed (standard library only).

```bash
git clone https://github.com/GGRANOX/zcash-campus-board && cd zcash-campus-board

# 1. Start five zcashd regtest nodes and fund the wallets (about 1 minute)
bash scripts/regtest_up.sh

# 2. Produce a block every 4 seconds (separate terminal)
python3 scripts/miner.py 4

# 3. Run the board (separate terminal); page at http://127.0.0.1:8090
export BOARD_RPC_PASSWORD=regtest-only      # regtest placeholder, not a secret
python3 -m board.host --rpc http://127.0.0.1:18432 --admin-dir board-admin

# 4. Issue invites and use the board as two students
python3 -m board.admin --dir board-admin invites 2          # prints two codes
BOARD=$(curl -s 127.0.0.1:8090/api/board | python3 -c 'import json,sys;print(json.load(sys.stdin)["board_address"])')
python3 -m board.member --name alice --rpc http://127.0.0.1:18442 join --board $BOARD --invite <code 1>
python3 -m board.member --name bob   --rpc http://127.0.0.1:18452 join --board $BOARD --invite <code 2>
python3 -m board.member --name alice --rpc http://127.0.0.1:18442 post --channel dorm "Heating is off on floor 4"
python3 -m board.member --name bob   --rpc http://127.0.0.1:18452 reply --post p1 "Floor 3 too"
python3 -m board.member --name bob   --rpc http://127.0.0.1:18452 dm --to p1 "Let's write to the dorm office together"
python3 -m board.member --name bob   --rpc http://127.0.0.1:18452 tip --to p1 --amount 0.01 "thanks!"
python3 -m board.member --name alice --rpc http://127.0.0.1:18442 inbox --wait 60 --expect 3
python3 -m board.audit http://127.0.0.1:8090/api/board
```

Or run the whole recorded scenario (eight scenes, including the attacks) in one command after step 1:

```bash
python3 scripts/demo.py          # writes demo-out/demo-log.jsonl; --no-screens skips page screenshots
python3 scripts/render_video.py  # turns that log into demo-out/zcash-campus-board-demo.mp4 (needs Pillow and ffmpeg)
```

The demo video is drawn frame by frame from `demo-log.jsonl` and the two page screenshots of that run: every line on screen is real program output. Waiting for blocks is shortened and marked "fast-forward" on screen.

Configuration: RPC URL, user and password come from flags or `BOARD_RPC_URL`, `BOARD_RPC_USER`, `BOARD_RPC_PASSWORD`. Member secrets are stored in `~/.zboard/<name>.json` (mode 0600, override with `ZBOARD_HOME`). The board state file holds inbox addresses and is written with mode 0600. Never commit real RPC passwords, seeds, spending keys or a real board state.

### Running on testnet

The host and the member client only need a zcashd-compatible JSON-RPC wallet. To run on testnet, point `--rpc` at a testnet `zcashd` (`testnet=1`) with an Orchard account funded from a TAZ faucet, and use `--confirmations 2` on the host. Testnet blocks are 75 s, so a message appears on the board a few minutes after it is sent. This path uses the same code but was **not exercised** for the submission because a synced testnet node was not available in the build environment.

## Testing

```bash
python3 -m unittest discover -s tests -t . -v
```

35 unit tests cover the protocol, invites, hash-chain identity, replies, private messages, anonymous tips, postage, rate limits, moderation, restart and the public audit, including every attack in the table above. Expected result: `Ran 35 tests ... OK` (see `demo-out/tests.txt`).

End to end on chain: `scripts/demo.py`. Expected lines in its output:

1. `JOIN with invite … that was already used` for the reused invite.
2. `replayed token … (already used by <Alice's pseudonym>)` and `token … does not extend any member's chain (forged)`.
3. `inbox block …: private message from <Bob's pseudonym> about p1: "…"` and `anonymous tip of 0.00990000 TAZ for p4` in Alice's terminal.
4. `audit: OK, every post is signed by its author's hash chain` for the real board and two `audit: FAIL` lines for the edited copy.

## Limitations

- Demonstrated on regtest, not on public testnet (see above).
- The board is a trusted relay for private messages and invites (see trust assumptions). Next steps: blind-signed invites so the operator can't link invites to people; end-to-end encrypting DM text to a per-member key published with the anchor, so the board forwards ciphertext only; publishing the board's viewing key so anyone can audit that no message was dropped.
- The member client uses a full `zcashd` wallet. A light-client version (Zingo or Zallet) would make it practical on phones; the wallet layer is one small file (`board/wallet.py`).
- `zcashd` v6.20.0 can abort if a block arrives while it builds an Orchard transaction. On regtest the miner waits for idle wallets, and both the host and the client retry a lost send on the next block.
- Text only, up to about 420 bytes per message (one memo).

## Existing work and AI assistance

- **Before Build Weekend**: nothing for this project. The regtest setup pattern (Docker `zcashd` nodes, miner script, wallet RPC wrapper) was first written for Artyom's other Build Weekend entry, Zcash Arena (Category V), on 19 December 2026 during the event, and adapted here.
- **During Build Weekend**: all code, tests, scripts and this README (19–20 December 2026).
- **Reused components**: `zcashd` (MIT) via the official Docker image `electriccoinco/zcashd`; `zenika/alpine-chrome` only to take page screenshots in the demo script; Pillow and ffmpeg only to render the demo video. No other third-party code.
- **AI assistance (significant)**: most of the code, tests and this README were written with Claude (Anthropic) under Artyom's direction. Artyom chose the category, the idea and the scope, and reviewed the code and the on-chain run.

## Submitted version and demo

- Repository: https://github.com/GGRANOX/zcash-campus-board
- Submitted commit: _full hash goes here_
- Demo video: _Telegram link goes here_
- Application URL: not applicable, runs locally.

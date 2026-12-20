"""Run the recorded demo on the local regtest network.

Starts the miner and the board host, issues invites, and runs scripted actions
from three students' real wallets (plus attack attempts). Every line printed by
every process is echoed and saved with its timestamp to demo-out/demo-log.jsonl,
which scripts/render_video.py turns into the demo video. Nothing is simulated:
each line is real program output.

  bash scripts/regtest_up.sh
  python3 scripts/demo.py            # add --no-screens to skip browser screenshots
"""

import copy
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from board import protocol as P  # noqa: E402
from board.audit import audit  # noqa: E402

OUT = Path(os.environ.get("DEMO_OUT", ROOT / "demo-out"))
URL = "http://127.0.0.1:8090/api/board"
ENV = {**os.environ, "BOARD_RPC_PASSWORD": "regtest-only", "ZBOARD_HOME": str(OUT / "members"), "PYTHONUNBUFFERED": "1"}
RPC = {"alice": 18442, "bob": 18452, "carol": 18462, "mallory": 18462}
SCREENS = "--no-screens" not in sys.argv
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

for sub in ("members", "admin", "screens"):
    shutil.rmtree(OUT / sub, ignore_errors=True)
    (OUT / sub).mkdir(parents=True)
(OUT / "board-state.json").unlink(missing_ok=True)
T0 = time.time()
log = open(OUT / "demo-log.jsonl", "w")
lock = threading.Lock()


def record(pane, text):
    with lock:
        log.write(json.dumps({"t": round(time.time() - T0, 2), "pane": pane, "text": text}) + "\n")
        log.flush()
        print(f"{pane:>8} | {text}", flush=True)


def pump(proc, pane):
    for line in proc.stdout:
        line = line.rstrip()
        if line:
            record(pane, line)


def start(args, pane):
    p = subprocess.Popen(args, cwd=ROOT, env=ENV, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    t = threading.Thread(target=pump, args=(p, pane), daemon=True)
    t.start()
    p.pump = t
    return p


def run(args, pane):
    p = start(args, pane)
    p.wait()
    p.pump.join()
    return p.returncode


def member(name, *args, show=None):
    record(name, "$ zboard " + (show or " ".join(args)))
    return run([sys.executable, "-m", "board.member", "--name", name, "--rpc", f"http://127.0.0.1:{RPC[name]}", *args], name)


def admin(*args):
    record("admin", "$ zboard-admin " + " ".join(args))
    return run([sys.executable, "-m", "board.admin", "--dir", str(OUT / "admin"), *args], "admin")


def board():
    with OPENER.open(URL) as r:
        return json.load(r)


def wait_until(pred, timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = board()
            if pred(v):
                return v
        except OSError:
            pass
        time.sleep(1)
    raise SystemExit("demo: timed out waiting for the board")


def events_contain(text):
    return lambda v: any(text in e["text"] for e in v["events"])


def post_id(text_start):
    return next(p["id"] for p in board()["posts"] if p["text"] and p["text"].startswith(text_start))


def screenshot(name):
    if not SCREENS:
        return
    os.chmod(OUT / "screens", 0o777)
    subprocess.run(["docker", "run", "--rm", "--network", "host", "-v", f"{OUT / 'screens'}:/out", "zenika/alpine-chrome",
                    "--no-sandbox", "--hide-scrollbars", f"--screenshot=/out/{name}.png", "--window-size=1600,1000",
                    "--virtual-time-budget=6000", "http://127.0.0.1:8090/"], capture_output=True, timeout=120)
    record("screen", f"{name}.png")


def scene(title):
    record("scene", title)


# --------------------------------------------------------------------- setup
miner = start([sys.executable, "scripts/miner.py", "4"], "chain")
host = start([sys.executable, "-m", "board.host", "--rpc", "http://127.0.0.1:18432", "--state", str(OUT / "board-state.json"),
              "--admin-dir", str(OUT / "admin"), "--http", "127.0.0.1:8090", "--poll", "1.5"], "board")
addr = wait_until(lambda v: True)["board_address"]
time.sleep(2)

scene("1. One-time invites")
codes_out = subprocess.run([sys.executable, "-m", "board.admin", "--dir", str(OUT / "admin"), "invites", "4"],
                           cwd=ROOT, env=ENV, capture_output=True, text=True).stdout.splitlines()
record("admin", "$ zboard-admin invites 4")
for line in codes_out:
    record("admin", line)
codes = [c.strip() for c in codes_out[1:]]

for name, code, extra in (("alice", codes[0], []), ("bob", codes[1], []), ("carol", codes[2], ["--no-inbox"])):
    member(name, "join", "--board", addr, "--invite", code, *extra,
           show=f"join --board {addr[:16]}… --invite {code[:8]}…" + (" --no-inbox" if extra else ""))
wait_until(lambda v: len(v["members"]) == 3)
member("alice", "inbox", "--wait", "90", "--expect", "1")
member("mallory", "join", "--board", addr, "--invite", codes[0], "--no-inbox",
       show=f"join --board {addr[:16]}… --invite {codes[0][:8]}…   # Alice's code, already used")
wait_until(events_contain("already used"))

scene("2. Posting under pseudonyms")
member("alice", "post", "--channel", "dorm", "Heating is off on floor 4 of Block B again. Anyone else? Should we write to the dorm office together?")
wait_until(lambda v: len(v["posts"]) >= 1)
member("carol", "post", "--channel", "courses", "Is the Linear Algebra homework deadline Friday or Sunday? The syllabus and the course page disagree.")
wait_until(lambda v: len(v["posts"]) >= 2)
heat, hw = post_id("Heating"), post_id("Is the Linear")
member("bob", "reply", "--post", heat, "Floor 3 too, since Monday night. I'm in.")
member("alice", "reply", "--post", hw, "The course page was updated on Tuesday: Sunday 23:59, late until Monday with a penalty.")
wait_until(lambda v: len(v["posts"]) >= 4)
screenshot("board-1")

scene("3. Private messages without revealing addresses")
member("bob", "dm", "--to", heat, "I can draft the letter to the dorm office tonight. Want to co-sign?")
member("alice", "inbox", "--wait", "120", "--expect", "2")
bob_nym = next(p["nym"] for p in board()["posts"] if p["text"].startswith("Floor 3"))
member("alice", "dm", "--to", bob_nym, "Yes! Send me the draft and I'll add the floor 4 details.")
member("bob", "inbox", "--wait", "120", "--expect", "2")

scene("4. Anonymous tips")
answer = post_id("The course page")
member("carol", "tip", "--to", answer, "--amount", "0.01", "Thanks, that saved my weekend")
member("alice", "inbox", "--wait", "120", "--expect", "3")

scene("5. Attacks")
v = board()
alice_token = next(p["token"] for p in v["posts"] if p["id"] == heat)
member("carol", "post", "--channel", "dorm", "This is Alice. Ignore my last post.", "--token", alice_token,
       show=f"post --channel dorm \"This is Alice. Ignore my last post.\" --token {alice_token[:10]}…   # copied from {heat}")
member("carol", "post", "--channel", "dorm", "Alice here, new account.", "--token", P.new_secret(),
       show="post --channel dorm \"Alice here, new account.\" --token <random 32 bytes>")
wait_until(events_contain("forged"))
member("bob", "post", "--channel", "general", "Free post?", "--postage", "0")
wait_until(events_contain("postage"))
member("bob", "inbox", "--wait", "90", "--expect", "3")

scene("6. Anyone can audit the board")
record("auditor", "$ python3 -m board.audit http://127.0.0.1:8090/api/board")
run([sys.executable, "-m", "board.audit", URL], "auditor")
member("alice", "audit")
# A dishonest operator edits the published board: invents a post under Alice's
# pseudonym and rewrites Carol's question. The same audit, run on the edited copy:
v = board()
bad = copy.deepcopy(v)
alice = next(p["nym"] for p in v["posts"] if p["id"] == heat)
fake = "I take back everything about the heating, the dorm office is perfect."
bad["posts"].append({**v["posts"][0], "id": "p9", "nym": alice, "text": fake, "text_sha256": P.h(fake.encode().hex()),
                     "token": P.new_secret(), "height": v["height"]})
next(p for p in bad["posts"] if p["id"] == hw)["text"] = "Can someone just send me the homework answers?"
(OUT / "tampered-board.json").write_text(json.dumps(bad))
record("auditor", "$ python3 -m board.audit tampered-board.json   # copy edited by a dishonest operator")
run([sys.executable, "-m", "board.audit", str(OUT / "tampered-board.json")], "auditor")

scene("7. Moderation stays transparent")
member("carol", "post", "--channel", "courses", "Selling my old graphing calculator, cheap, DM me")
wait_until(lambda v: len(v["posts"]) >= 5)
pid = board()["posts"][-1]["id"]
admin("hide", pid, "off-topic, please use #market")
wait_until(events_contain("hidden by moderator"))
record("auditor", "$ python3 -m board.audit http://127.0.0.1:8090/api/board")
run([sys.executable, "-m", "board.audit", URL], "auditor")
screenshot("board-2")

scene("8. What the blockchain shows")
run([sys.executable, "scripts/chain_view.py", str(OUT)], "chain-view")
scene("end")
time.sleep(2)
assert audit(board()) == []
(OUT / "board-public.json").write_text(json.dumps(board(), indent=1))
for p in (host, miner):
    p.terminate()

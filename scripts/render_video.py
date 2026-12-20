"""Render the demo video from real recorded output.

Input:  demo-out/demo-log.jsonl   every line printed by the board host, the students' clients,
                                  the admin and auditor tools during scripts/demo.py, with timestamps
        demo-out/screens/*.png    screenshots of the public board page taken during that run
        demo-out/chain-view.txt   the first post's transaction as an outside node sees it
        demo-out/tests.txt        unit test run
Output: demo-out/zcash-campus-board-demo.mp4  (1920x1080, captions burned in, no audio)
        demo-out/narration.md, demo-out/captions.srt  (timed to the video)

Waiting for blocks is shortened and marked "fast-forward" on screen; the text itself
is shown exactly as the programs printed it.
"""

import json
import re
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "demo-out"
W, H, FPS = 1920, 1080, 12
MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
SANS = "/usr/share/fonts/opentype/inter/Inter-Regular.otf"
SANS_B = "/usr/share/fonts/opentype/inter/Inter-Bold.otf"
SANS_SB = "/usr/share/fonts/opentype/inter/Inter-SemiBold.otf"

BG, PANEL, LINE = (15, 17, 21), (23, 26, 33), (38, 43, 54)
TEXT, MUTED, GOLD = (232, 234, 240), (138, 147, 166), (244, 183, 40)
GREEN, RED, BLUE, PINK = (76, 195, 138), (239, 91, 91), (110, 168, 254), (244, 143, 177)
WHO = {"alice": (255, 196, 120), "bob": (130, 200, 255), "carol": (190, 160, 255), "mallory": RED,
       "admin": MUTED, "auditor": GREEN}

f_mono = ImageFont.truetype(MONO, 19)
f_mono_s = ImageFont.truetype(MONO, 18)
f_title = ImageFont.truetype(SANS_B, 30)
f_head = ImageFont.truetype(SANS_SB, 22)
f_small = ImageFont.truetype(SANS, 20)
f_cap = ImageFont.truetype(SANS_SB, 34)
f_big = ImageFont.truetype(SANS_B, 72)
f_card = ImageFont.truetype(SANS, 34)
f_card_b = ImageFont.truetype(SANS_SB, 36)
CHAR_W = f_mono.getlength("x")

# (pane regex on "who|text", caption). Each fires once per scene, in order.
CAPTIONS = {
    "1": [("scene", "Only students with a one-time invite can join. The board stores just the hash of each code."),
          ("alice|pseudonym will be", "Each client makes a secret hash chain; the pseudonym comes from its last link. Joining is one shielded transaction."),
          ("board|join: new member", "The board accepts the invites and welcomes members in their own wallets."),
          ("board|already used", "Mallory reuses Alice's invite code: rejected, each invite works once.")],
    "2": [("scene", "Posts and replies appear under pseudonyms, never under names or addresses."),
          ("alice|POST #dorm sent", "A post carries the next link of the author's chain and 0.0001 TAZ postage against spam."),
          ("board|post: p1", "The board checks that the link hashes to the previous one, then publishes the post."),
          ("bob|REPLY", "Bob and Alice reply in threads. Every reply is its own shielded transaction.")],
    "3": [("scene", "Bob wants to talk to the author of p1 privately, without knowing who that is."),
          ("board|dm:", "The board forwards it to the author's private inbox. Recipient and text are never published."),
          ("alice|inbox block", "Alice reads it in her own wallet and answers Bob's pseudonym the same way. Neither learns the other's address.")],
    "4": [("scene", "Anonymous tips: Carol thanks Alice for her answer with 0.01 TAZ. The tip carries no chain link, so not even the board knows who sent it."),
          ("board|tip:", "The board forwards the value to the author's private inbox and keeps only one fee."),
          ("alice|anonymous tip", "Alice receives 0.0099 TAZ and the note. Neither side learns the other's address.")],
    "5": [("scene", "Attacks. Carol copies Alice's public token from p1 and tries to post as Alice."),
          ("board|replayed", "Rejected: each link works once, and older links can't follow newer ones."),
          ("board|forged", "She invents a token: rejected, making the next link would mean inverting SHA-256."),
          ("bob|notice", "Bob posts without postage: rejected, and he gets a private notice in his wallet.")],
    "6": [("scene", "Anyone can audit the board: every post must be backed by its author's chain."),
          ("alice|audit: OK", "Alice's client also checks the board shows exactly what she sent."),
          ("auditor|tampered", "Now a dishonest operator invents a post as Alice and edits Carol's question."),
          ("auditor|FAIL p9", "The same audit catches both. Not even the operator can put words in your mouth.")],
    "7": [("scene", "A moderator hides an off-topic post."),
          ("board|moderate", "The text disappears, but its chain record stays public, so the audit still passes.")],
}


def clean(who, text):
    text = re.sub(r"^\[(alice|bob|carol|mallory|board) \d\d:\d\d:\d\d\] ", "", text)
    text = re.sub(r"^block\s+(\d+)\s+(\w+):", r"#\1 \2:", text)
    return text


def color_for(text):
    if re.search(r"rejected|FAIL|forged|replayed|already used", text):
        return RED
    if re.search(r"OK|inbox block|tip:|post:|reply:|join: new|delivered", text):
        return GREEN if "OK" in text or "inbox block" in text else GOLD
    if text.startswith("$ "):
        return BLUE
    return TEXT


def wrap(text, n):
    out = []
    while len(text) > n:
        cut = text.rfind(" ", 0, n)
        cut = cut if cut > n * 0.5 else n
        out.append(text[:cut])
        text = "    " + text[cut:].lstrip()
    out.append(text)
    return out


def wrap_px(text, font, maxw):
    words, out, cur = text.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if font.getlength(t) > maxw and cur:
            out.append(cur)
            cur = w
        else:
            cur = t
    out.append(cur)
    return out


# ------------------------------------------------------------------ timeline
def build():
    """Turn the log into [(video_t, kind, payload)] with waits shortened."""
    events = [json.loads(l) for l in open(OUT / "demo-log.jsonl")]
    tl, vt, last = [], 0.0, None
    for e in events:
        pane, text = e["pane"], e["text"]
        if pane == "chain":
            m = re.search(r"block (\d+)", text)
            if m and last is not None:
                tl.append((vt, "block", int(m.group(1))))
            continue
        if last is None and pane != "scene":
            continue
        if pane in ("screen", "chain-view"):
            continue
        if pane == "scene":
            vt += 0 if last is None else 0.8
            last = e["t"]
            tl.append((vt, "scene", text))
            vt += 1.2
            continue
        gap = e["t"] - last
        if gap > 2.5:
            tl.append((vt + 0.1, "ff", None))
        vt += max(min(gap, 0.7), 0.25)
        last = e["t"]
        tl.append((vt, "line", (pane, clean(pane, text))))
    return tl


def caption_for(scene_no, pane, text, fired):
    for rx, cap in CAPTIONS.get(scene_no, []):
        if (scene_no, cap) in fired or rx == "scene":
            continue
        who, pat = rx.split("|", 1)
        if who == pane and re.search(pat, text):
            return cap
    return None


# ------------------------------------------------------------------ drawing
PX, PY, PG, PH = 30, 100, 20, 790
LW = 1060
RW = W - 2 * PX - PG - LW
LINE_H = 26


def frame(scene, block, ff, left, right, fresh, caption):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 78], fill=PANEL)
    d.line([0, 78, W, 78], fill=LINE, width=2)
    d.text((40, 20), "Zcash", font=f_title, fill=GOLD)
    d.text((40 + f_title.getlength("Zcash "), 20), "Campus Board", font=f_title, fill=TEXT)
    d.text((390, 26), scene, font=f_head, fill=TEXT)
    right_txt = f"block #{block}" if block else ""
    d.text((W - 40 - f_head.getlength(right_txt), 26), right_txt, font=f_head, fill=GOLD)
    sub = "local regtest · 5 real zcashd nodes · Orchard"
    d.text((W - 70 - f_head.getlength(right_txt) - f_small.getlength(sub), 28), sub, font=f_small, fill=MUTED)
    if ff:
        label = "fast-forward: waiting for blocks"
        x = 1010
        d.rounded_rectangle([x - 12, 22, x + f_small.getlength(label) + 12, 56], 8, fill=(40, 46, 60))
        d.text((x, 27), label, font=f_small, fill=MUTED)
    for x, w, title, rows, named in ((PX, LW, "Students' wallets, admin and auditor", left, True),
                                     (PX + LW + PG, RW, "Board host", right, False)):
        d.rounded_rectangle([x, PY, x + w, PY + PH], 12, fill=PANEL, outline=LINE, width=2)
        d.text((x + 18, PY + 14), title, font=f_head, fill=GOLD if not named else TEXT)
        d.line([x, PY + 54, x + w, PY + 54], fill=LINE, width=2)
        maxch = int((w - 40) // CHAR_W)
        drawn = []
        for idx, who, txt in rows:
            prefix = f"{who:>7} " if named and who else ""
            for j, part in enumerate(wrap(txt, maxch - len(prefix))):
                drawn.append((idx, prefix if j == 0 else " " * len(prefix), part, who, color_for(txt)))
        drawn = drawn[-int((PH - 76) // LINE_H):]
        y = PY + 68
        for idx, prefix, part, who, col in drawn:
            if idx in fresh:
                d.rectangle([x + 6, y - 2, x + 10, y + LINE_H - 6], fill=col)
            if prefix.strip():
                d.text((x + 18, y), prefix, font=f_mono, fill=WHO.get(who, TEXT))
            d.text((x + 18 + CHAR_W * len(prefix), y), part, font=f_mono, fill=col)
            y += LINE_H
    if caption:
        d.rectangle([0, 905, W, H], fill=(10, 11, 14))
        lines = wrap_px(caption, f_cap, W - 200)
        y = 992 - len(lines) * 24
        for ln in lines:
            d.text(((W - f_cap.getlength(ln)) / 2, y), ln, font=f_cap, fill=TEXT)
            y += 48
    return img


def card(title, body, mono=None, footer=None):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.text((120, 100), title, font=f_big, fill=TEXT)
    d.rectangle([120, 200, 220, 206], fill=GOLD)
    y = 250
    for ln in body:
        font, col = (f_card_b, GOLD) if ln.startswith("!") else (f_card, TEXT)
        for w in wrap_px(ln.lstrip("!"), font, W - 240):
            d.text((120, y), w, font=font, fill=col)
            y += 50
        y += 8
    if mono:
        d.rounded_rectangle([110, y + 10, W - 110, min(y + 40 + 30 * len(mono), H - 90)], 12, fill=PANEL, outline=LINE, width=2)
        yy = y + 28
        for ln in mono:
            if yy > H - 120:
                break
            col = GREEN if ln.rstrip().endswith(("ok", "OK")) else TEXT
            d.text((140, yy), ln[:150], font=f_mono_s, fill=col)
            yy += 30
    if footer:
        d.text((120, H - 75), footer, font=f_small, fill=MUTED)
    return img


def screen_card(path, caption):
    img = Image.new("RGB", (W, H), BG)
    shot = Image.open(path).convert("RGB")
    shot.thumbnail((W - 120, 860))
    img.paste(shot, ((W - shot.width) // 2, 30))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 905, W, H], fill=(10, 11, 14))
    lines = wrap_px(caption, f_cap, W - 200)
    y = 992 - len(lines) * 24
    for ln in lines:
        d.text(((W - f_cap.getlength(ln)) / 2, y), ln, font=f_cap, fill=TEXT)
        y += 48
    return img


def ts(sec, srt=True):
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s_, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s_:02d},{ms:03d}" if srt else f"{m}:{s_:02d}"


# ------------------------------------------------------------------ main
def main():
    tl = build()
    chain_view = (OUT / "chain-view.txt").read_text().splitlines()
    tests = (OUT / "tests.txt").read_text().splitlines()
    ok_tests = [t for t in tests if t.endswith("... ok")]
    dst = OUT / "zcash-campus-board-demo.mp4"
    ff = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
         "-i", "-", "-c:v", "libx264", "-preset", "slow", "-crf", "30", "-tune", "stillimage", "-pix_fmt", "yuv420p",
         "-movflags", "+faststart", str(dst)], stdin=subprocess.PIPE)
    clock = 0.0
    cues = []

    def emit(img, seconds, cue=None):
        nonlocal clock
        raw = img.tobytes()
        for _ in range(int(round(seconds * FPS))):
            ff.stdin.write(raw)
        if cue:
            cues.append((clock, clock + seconds, cue))
        clock += seconds

    emit(card("Zcash Campus Board", [
        "An invite-only anonymous board for students, built on shielded Zcash memos.",
        "Pseudonyms nobody can forge, private messages and anonymous tips, without anyone learning your address.",
        "!Everything next is real output from 5 zcashd nodes on a local regtest chain.",
    ], footer="Zcash Build Weekend Kazakhstan · Category II: Identity, Access & Communication · test coins only"), 7,
        "This is Zcash Campus Board: an invite-only anonymous board for students, where every post, private message and tip travels inside a shielded Zcash transaction.")
    emit(card("How it works", [
        "!Every message is an Orchard-to-Orchard transaction with an encrypted memo.",
        "Join: one-time invite + the anchor of a secret SHA-256 hash chain → a pseudonym.",
        "Post or reply: the next chain link + text + 0.0001 TAZ postage. Nobody can make the next link but you.",
        "Private message or tip: the board forwards it to the author's private inbox. Addresses stay hidden.",
        "Audit: the board publishes every link, so anyone can check that each post is really its author's.",
    ]), 12, "Students join with a one-time invite and the anchor of a secret hash chain. Each post reveals the next link, which only its owner can compute. Private messages and tips go through the board to a private inbox, and anyone can audit the board.")

    # live part
    left, right = [], []
    scene, scene_no, block, ff_until = "", "", 0, -1.0
    caption, hold_until, offset = "", 0.0, 0.0
    fired, fresh_until, counter = set(), {}, 0
    i, t = 0, 0.0
    shots = {"2": ("board-1.png", "The public page after scene 2. Each post shows its pseudonym and a check mark: the page re-verifies every chain link in your browser."),
             "7": ("board-2.png", "The page at the end: the tip counter on Alice's answer, the hidden post, and the audit passing in the browser.")}
    live_start = clock
    while i < len(tl) or t < hold_until:
        while i < len(tl) and tl[i][0] + offset <= t:
            vt, kind, payload = tl[i]
            if kind == "scene":
                cap = next((c for rx, c in CAPTIONS.get(payload.split(".")[0], []) if rx == "scene"), None)
            elif kind == "line":
                cap = caption_for(scene_no, payload[0], payload[1], fired)
            else:
                cap = None
            if cap and t < hold_until:
                offset += hold_until - t
                break
            i += 1
            if kind == "block":
                block = payload
            elif kind == "ff":
                ff_until = t + 1.2
            elif kind == "scene":
                if scene_no in shots:  # show the page screenshot taken at the end of that scene
                    if caption:
                        cues.append((cap_start, live_start + t, caption))
                        caption = ""
                    name, text = shots.pop(scene_no)
                    clock = live_start + t
                    emit(screen_card(OUT / "screens" / name, text), 6, text)
                    live_start = clock - t
                if payload == "end":
                    continue
                scene, scene_no = payload, payload.split(".")[0]
                left.append((-1, "", f"── {payload} ──"))
                right.append((-1, "", f"── {payload} ──"))
            else:
                pane, text = payload
                counter += 1
                fresh_until[counter] = t + 1.4
                (right if pane == "board" else left).append((counter, "" if pane == "board" else pane, text))
            if cap:
                if caption:
                    cues.append((cap_start, live_start + t, caption))
                caption, cap_start = cap, live_start + t
                fired.add((scene_no, cap))
                hold_until = t + max(2.6, len(cap.split()) / 2.9)
        fresh = {k for k, v in fresh_until.items() if v > t}
        img = frame(scene, block, t < ff_until, left, right, fresh, caption)
        ff.stdin.write(img.tobytes())
        t += 1 / FPS
        if i >= len(tl) and t >= hold_until:
            break
    clock = live_start + t
    if caption:
        cues.append((cap_start, clock, caption))
    for _ in range(int(1.5 * FPS)):
        ff.stdin.write(img.tobytes())
    clock += 1.5

    emit(card("What everyone else sees", ["Alice's first post, read from a node outside the board:"], chain_view), 10,
         "Here is Alice's first post as any other node sees it: no transparent inputs or outputs, two Orchard actions, and only the fee is public. The text, the token, the postage and both sides are encrypted.")
    emit(card("Tested", [f"{len(ok_tests)} unit tests, including every attack shown:"],
              [t.split(" (")[0] + "  ok" for t in ok_tests][:14] + [f"… {len(ok_tests) - 14} more", "OK"],
              footer="python3 -m unittest discover -s tests -t . -v"), 6,
         f"{len(ok_tests)} unit tests cover invites, the hash-chain pseudonyms, private messages, tips, postage, rate limits, moderation and the audit.")
    emit(card("Zcash Campus Board", [
        "Speak freely on campus. Nobody can forge you, nobody learns your address.",
        "Next: public testnet, blind-signed invites, end-to-end encrypted private messages, a light-wallet client.",
        "!github.com/GGRANOX/zcash-campus-board",
    ], footer="Built during Zcash Build Weekend with AI assistance (Claude), disclosed in the README"), 6,
        "Zcash Campus Board: speak freely on campus. Nobody can forge you, and nobody learns your address. The code is on GitHub.")
    ff.stdin.close()
    ff.wait()

    cues.sort()
    with open(OUT / "captions.srt", "w") as f:
        for n, (a, b, text) in enumerate(cues, 1):
            f.write(f"{n}\n{ts(a)} --> {ts(b)}\n{text}\n\n")
    with open(OUT / "narration.md", "w") as f:
        f.write("# Narration script\n\nRead along with the silent video `zcash-campus-board-demo.mp4`. "
                "Each line matches the caption on screen at that time; a calm pace of about 150 words per minute fits.\n\n")
        for a, b, text in cues:
            f.write(f"- **{ts(a, False)}–{ts(b, False)}** {text}\n")
    print(f"{dst}: {clock:.1f} s, {dst.stat().st_size / 1e6:.1f} MB, {len(cues)} cues")


if __name__ == "__main__":
    main()

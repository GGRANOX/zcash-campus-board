"""Show what an outside node sees of the first POST transaction of the demo.

Reads the txid from the public board and decodes the raw transaction on the
miner node, which holds none of the board's or the students' keys.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from board.wallet import ZcashRPC  # noqa: E402

out = Path(sys.argv[1] if len(sys.argv) > 1 else "demo-out")
state = json.loads((out / "board-state.json").read_text())
first = state["posts"][0]
txid = first["txid"]
miner = ZcashRPC("http://127.0.0.1:18472", "zboard", "regtest-only")
tx = miner.call("getrawtransaction", txid, 1, miner.call("getblockhash", first["height"]))
orchard = tx.get("orchard", {})
actions = orchard.get("actions", [])
lines = [
    f"$ zcash-cli getrawtransaction {txid[:16]}… 1   # a node outside the board",
    f'  "vin": {len(tx["vin"])} transparent inputs,  "vout": {len(tx["vout"])} transparent outputs',
    f'  "vShieldedSpend": {len(tx.get("vShieldedSpend", []))},  "vShieldedOutput": {len(tx.get("vShieldedOutput", []))}   (no Sapling)',
    f'  "orchard": {len(actions)} actions,  "valueBalance": {orchard.get("valueBalance")}   (only the network fee is public)',
]
if actions:
    a = actions[0]
    lines.append(f'  "nullifier": "{a["nullifier"][:40]}…"')
    lines.append(f'  "encCiphertext": "{a["encCiphertext"][:40]}…"')
lines.append("  Not visible on chain: the post text, the token, the postage, who sent it, that it went to the board.")
(out / "chain-view.txt").write_text("\n".join(lines) + "\n")
print("\n".join(lines))

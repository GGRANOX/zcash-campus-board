"""Create one Orchard account per wallet and fund the board and the students with regtest coins."""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from board.wallet import ZcashdWallet, ZcashRPC  # noqa: E402

NODES = {"miner": 18472, "board": 18432, "alice": 18442, "bob": 18452, "carol": 18462}
rpc = {n: ZcashRPC(f"http://127.0.0.1:{p}", "zboard", "regtest-only") for n, p in NODES.items()}

for n, r in rpc.items():
    if not r.call("z_listaccounts"):
        r.call("z_getnewaccount")
wallets = {n: ZcashdWallet(r, 0) for n, r in rpc.items()}
for n, w in wallets.items():
    print(f"{n:6} {w.address()[:28]}…")

for _ in range(60):  # wait for peers so blocks propagate
    if all(len(r.call("getpeerinfo")) >= 4 for r in rpc.values()):
        break
    time.sleep(1)

miner = rpc["miner"]
miner.call("generate", 110)
# zcashd sometimes leaves a fresh regtest node stuck at height 0 after header sync;
# restarting that container fixes it.
import subprocess  # noqa: E402
for _ in range(3):
    time.sleep(10)
    lagging = [n for n, r in rpc.items() if r.call("getblockcount") < 110]
    if not lagging:
        break
    print("restarting lagging nodes:", ", ".join(lagging))
    subprocess.run(["docker", "restart", *[f"zboard-{n}" for n in lagging]], check=True, capture_output=True)
    for n in lagging:
        while True:
            try:
                rpc[n].call("getblockcount")
                break
            except Exception:
                time.sleep(1)
op = miner.call("z_shieldcoinbase", "*", wallets["miner"].address(), None, 100, None, "AllowLinkingAccountAddresses")
while True:
    res = miner.call("z_getoperationresult", [op["opid"]])
    if res:
        assert res[0]["status"] == "success", res
        break
    time.sleep(0.5)
miner.call("generate", 1)
time.sleep(2)
# 0.5 TAZ each, shielded Orchard to Orchard.
wallets["miner"].send([(wallets[n].address(), 50_000_000, f"faucet: {n}") for n in ("board", "alice", "bob", "carol")])
miner.call("generate", 1)
time.sleep(3)
for n, w in wallets.items():
    print(f"{n:6} balance {w.balance_zat() / 1e8:.8f} TAZ, height {w.height()}")

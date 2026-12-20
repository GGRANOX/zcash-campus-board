#!/usr/bin/env bash
# Start a private Zcash regtest network with five separate zcashd nodes/wallets:
#   board  (the board host)                     RPC 127.0.0.1:18432
#   alice, bob, carol (students)                RPC 127.0.0.1:18442 / 18452 / 18462
#   miner  (produces blocks, acts as faucet)    RPC 127.0.0.1:18472
# All network upgrades up to NU6.1 are active from block 1, so Orchard works.
# Credentials below are for this throwaway local chain only.
set -euo pipefail
IMAGE=${ZCASHD_IMAGE:-electriccoinco/zcashd:v6.20.0}
ROOT=${ZBOARD_REGTEST_DIR:-$HOME/.zboard-regtest}
NET=zboard-net
NODES="board:18432 alice:18442 bob:18452 carol:18462 miner:18472"

docker network inspect $NET >/dev/null 2>&1 || docker network create $NET >/dev/null

start_node() {
  local name=$1 port=$2
  docker rm -f "zboard-$name" >/dev/null 2>&1 || true
  rm -rf "$ROOT/$name" && mkdir -p "$ROOT/$name"
  cat > "$ROOT/$name/zcash.conf" <<CONF
regtest=1
server=1
rpcuser=zboard
rpcpassword=regtest-only
rpcallowip=0.0.0.0/0
rpcbind=0.0.0.0
rpcport=18232
listen=1
experimentalfeatures=1
i-am-aware-zcashd-will-be-replaced-by-zebrad-and-zallet-in-2025=1
nuparams=5ba81b19:1
nuparams=76b809bb:1
nuparams=2bb40e60:1
nuparams=f5b9230b:1
nuparams=e9ff75a6:1
nuparams=c2d6d0b4:1
nuparams=c8e71055:1
nuparams=4dec4df0:1
CONF
  for peer in board alice bob carol miner; do
    [ "$peer" != "$name" ] && echo "addnode=zboard-$peer:18344" >> "$ROOT/$name/zcash.conf"
  done
  chown -R 2001:2001 "$ROOT/$name" 2>/dev/null || chmod -R a+rwX "$ROOT/$name"
  docker run -d --restart unless-stopped --name "zboard-$name" --network $NET -p "127.0.0.1:$port:18232" \
    -v "$ROOT/$name:/srv/zcashd/.zcash" --entrypoint zcashd "$IMAGE" -printtoconsole >/dev/null
}

for n in $NODES; do start_node "${n%%:*}" "${n##*:}"; done

for n in $NODES; do
  until docker exec "zboard-${n%%:*}" zcash-cli getblockcount >/dev/null 2>&1; do sleep 1; done
done
echo "nodes up"
python3 "$(dirname "$0")/bootstrap.py"

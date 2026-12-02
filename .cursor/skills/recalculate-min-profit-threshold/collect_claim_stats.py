#!/usr/bin/env python3
"""Cheap MIN_PROFIT_THRESHOLD_USD inputs for the prize-claimer workflows.

Stdlib only. No keys. One explorer page plus at most 12 log reads per chain.
Does not walk eth_getLogs. Public RPCs are used for eth_call / eth_gasPrice only.

Usage (from the repo root):
  python3 .cursor/skills/recalculate-min-profit-threshold/collect_claim_stats.py
  python3 .cursor/skills/recalculate-min-profit-threshold/collect_claim_stats.py --check-rule
  python3 .cursor/skills/recalculate-min-profit-threshold/collect_claim_stats.py --chains ethereum,scroll
  python3 .cursor/skills/recalculate-min-profit-threshold/collect_claim_stats.py --relayer 0xabc...
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

CLAIMED_PRIZE_TOPIC = "0x81d4e3306aa30f56dc9c3949abd8c27539b445f9ef380425f39f3f7114888e4f"
PRIZE_TOKEN_SELECTOR = "0xd0ef024a"
SYMBOL_SELECTOR = "0x95d89b41"
DECIMALS_SELECTOR = "0x313ce567"
MAX_FEE_PORTION_SELECTOR = "0xfdbadea6"
COMPUTE_MAX_FEE_SELECTOR = "0x82133458"
SAMPLE_TXS = 12
GRID = (0.01, 0.02, 0.05, 0.10, 0.25, 0.50, 1.0, 2.0)

# Public RPCs and explorers that answered eth_call / one tx page.
# Base Blockscout is often Cloudflare-blocked; the script still reads max fees via RPC.
CHAINS = [
    {
        "name": "ethereum",
        "workflow": ".github/workflows/cron.mainnet.yml",
        "deployment": "ethereum",
        "rpc": "https://ethereum-rpc.publicnode.com",
        "explorer": "https://eth.blockscout.com",
        "native": "ETH",
    },
    {
        "name": "optimism",
        "workflow": ".github/workflows/cron.optimism-mainnet.yml",
        "deployment": "optimism",
        "rpc": "https://mainnet.optimism.io",
        "explorer": "https://optimism.blockscout.com",
        "native": "ETH",
    },
    {
        "name": "gnosis",
        "workflow": ".github/workflows/cron.gnosis-mainnet.yml",
        "deployment": "gnosis",
        "rpc": "https://rpc.gnosischain.com",
        "explorer": "https://gnosis.blockscout.com",
        "native": "XDAI",
    },
    {
        "name": "world",
        "workflow": ".github/workflows/cron.world-mainnet.yml",
        "deployment": "world",
        "rpc": "https://worldchain-mainnet.g.alchemy.com/public",
        "explorer": "https://worldchain-mainnet.explorer.alchemy.com",
        "native": "ETH",
    },
    {
        "name": "base",
        "workflow": ".github/workflows/cron.base-mainnet.yml",
        "deployment": "base",
        "rpc": "https://mainnet.base.org",
        "explorer": "https://base.blockscout.com",
        "native": "ETH",
    },
    {
        "name": "arbitrum",
        "workflow": ".github/workflows/cron.arbitrum-mainnet.yml",
        "deployment": "arbitrum",
        "rpc": "https://arb1.arbitrum.io/rpc",
        "explorer": "https://arbitrum.blockscout.com",
        "native": "ETH",
    },
    {
        "name": "scroll",
        "workflow": ".github/workflows/cron.scroll-mainnet.yml",
        "deployment": "scroll",
        "rpc": "https://rpc.scroll.io",
        "explorer": "https://scroll.blockscout.com",
        "native": "ETH",
    },
]


def http_json(url: str, payload: dict | None = None, timeout: int = 30):
    data = None
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["content-type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.load(res)


def rpc(url: str, method: str, params: list):
    body = http_json(url, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    if isinstance(body, dict) and body.get("error"):
        raise RuntimeError(str(body["error"])[:240])
    return body["result"]


def median(xs: list[float]):
    return statistics.median(xs) if xs else None


def pct(xs: list[float], p: float):
    if not xs:
        return None
    s = sorted(xs)
    i = min(len(s) - 1, max(0, round((p / 100) * (len(s) - 1))))
    return s[i]


def snap(value: float) -> float:
    return min(GRID, key=lambda g: abs(g - value))


def batch_cap(chain_name: str) -> int:
    # prizeClaimer.js LOWER_TOTAL_CLAIM_COUNT_PER_TRANSACTION for Scroll and Gnosis.
    return 15 if chain_name in ("scroll", "gnosis") else 30


def suggest_threshold(chain_name: str, gas_median: float | None, net_median: float | None, tier_max_usd: list[float]) -> float | None:
    """Decision rule used for the prize-claimer workflows.

    1. Drop tiers whose computeMaxFee decoded as a gigantic uint (empty tier).
    2. If a full batch of the best live tier grosses about $0.08 or less, a
       dime-scale threshold can never pass. Use $0.01 when three prizes at that
       max fee clear a cent (Scroll, only tier ~$0.0037, cap 15). Otherwise $0.005.
    3. If median claim gas is at least $0.05 (Ethereum), sit near 1.3x that gas
       and do not go above ~65% of median historical net. Snap to the grid.
       That is $0.25 when gas is ~$0.19 and median net is ~$0.40.
    4. Otherwise gas is cheap next to a real tier. Use $0.02. That skips a
       single canary prize (max fee at or under ~$0.02) and still clears a mid
       tier (~$0.19+) or a small batch when the only tier maxes near $0.022
       (Arbitrum). Canary tiers do not pull this branch down: the ceiling uses
       the best live tier, not the smallest.
    """
    live = sorted(v for v in tier_max_usd if v and 0 < v < 1_000_000)
    if not live:
        return None
    best = live[-1]
    ceiling = batch_cap(chain_name) * best
    gas = gas_median or 0
    if ceiling <= 0.08:
        return 0.01 if (3 * best) >= 0.01 else 0.005
    # Ethereum-scale prizes with no measured gas are not an L2. Refuse to snap to $0.02.
    if gas == 0 and best >= 1 and chain_name == "ethereum":
        return None
    if gas >= 0.05:
        raw = gas * 1.3
        if net_median and net_median > gas:
            raw = min(raw, net_median * 0.65)
        picked = snap(raw)
        if picked >= ceiling:
            picked = snap(ceiling / 2)
        return picked
    return 0.02


def reference_rule_cases() -> list[dict]:
    # Rounded inputs from the run that chose the workflow values. --check-rule
    # fails if the decision rule no longer maps this sample to those values.
    return [
        {"chain": "ethereum", "gas": 0.186, "net": 0.396, "tiers": [58.43, 5.50, 0.45, 0.056], "want": 0.25},
        {"chain": "arbitrum", "gas": 0.02, "net": None, "tiers": [0.022], "want": 0.02},
        {"chain": "base", "gas": 0.001, "net": None, "tiers": [49.04, 8.50, 0.61, 0.0185], "want": 0.02},
        {"chain": "optimism", "gas": 0.00017, "net": 0.000038, "tiers": [41.25, 2.63, 0.25, 0.020, 0.0041], "want": 0.02},
        {"chain": "gnosis", "gas": 0.0, "net": None, "tiers": [11.48, 1.54, 0.19, 0.013], "want": 0.02},
        {"chain": "scroll", "gas": 0.00025, "net": 0.0014, "tiers": [0.0037], "want": 0.01},
        {"chain": "world", "gas": 0.0037, "net": -0.002, "tiers": [3.34, 0.39, 0.0126, 0.0015], "want": 0.02},
    ]


def check_rule() -> int:
    failed = 0
    for case in reference_rule_cases():
        got = suggest_threshold(case["chain"], case["gas"], case["net"], case["tiers"])
        ok = got == case["want"]
        print(f"{case['chain']}: suggested {got} reference {case['want']} {'ok' if ok else 'MISMATCH'}")
        failed += not ok
    return 1 if failed else 0


def parse_workflow(path: Path) -> dict:
    text = path.read_text()
    def grab(key: str) -> str:
        m = re.search(rf"^\s*{re.escape(key)}:\s*(.+)$", text, re.M)
        if not m:
            raise RuntimeError(f"{path} missing {key}")
        return m.group(1).strip().strip("'\"")
    threshold = grab("MIN_PROFIT_THRESHOLD_USD")
    return {
        "chain_id": int(grab("CHAIN_ID")),
        "threshold": None if threshold.startswith("${{") else float(threshold),
        "threshold_raw": threshold,
        "reward_recipient": grab("REWARD_RECIPIENT"),
        "contracts_url": grab("CONTRACT_JSON_URL"),
    }


def contracts_of(url: str) -> dict[str, str]:
    data = http_json(url)
    out = {}
    for item in data["contracts"]:
        if item["type"] in ("PrizePool", "Claimer"):
            out[item["type"]] = item["address"]
    return out


def decode_address(word: str) -> str:
    return "0x" + word[-40:]


def decode_abi_string(hexdata: str) -> str:
    raw = bytes.fromhex(hexdata[2:])
    if len(raw) <= 32:
        return raw.rstrip(b"\x00").decode(errors="replace")
    strlen = int.from_bytes(raw[32:64], "big")
    return raw[64:64 + strlen].decode(errors="replace")


def eth_call(rpc_url: str, to: str, data: str) -> str:
    return rpc(rpc_url, "eth_call", [{"to": to, "data": data}, "latest"])


def tier_max_fees(rpc_url: str, claimer: str, prize_usd: float) -> tuple[float | None, list[float]]:
    portion = None
    try:
        portion = int(eth_call(rpc_url, claimer, MAX_FEE_PORTION_SELECTOR), 16) / 1e18
    except Exception:
        portion = None
    fees = []
    for tier in range(1, 9):
        data = COMPUTE_MAX_FEE_SELECTOR + hex(tier)[2:].rjust(64, "0")
        try:
            raw = int(eth_call(rpc_url, claimer, data), 16)
        except Exception:
            break
        tokens = raw / 1e18
        usd = tokens * prize_usd
        if tokens > 1e12 or usd > 1_000_000:
            break
        fees.append(round(usd, 6))
    return portion, fees


def prize_token_meta(rpc_url: str, prize_pool: str) -> tuple[str, str, int]:
    token = decode_address(eth_call(rpc_url, prize_pool, PRIZE_TOKEN_SELECTOR))
    symbol = decode_abi_string(eth_call(rpc_url, token, SYMBOL_SELECTOR))
    decimals = int(eth_call(rpc_url, token, DECIMALS_SELECTOR), 16)
    return token, symbol, decimals


def load_prices() -> dict[str, float]:
    url = "https://coins.llama.fi/prices/current/coingecko:ethereum,coingecko:xdai,coingecko:worldcoin-wld"
    body = http_json(url)
    coins = body["coins"]
    return {
        "ETH": coins["coingecko:ethereum"]["price"],
        "XDAI": coins["coingecko:xdai"]["price"],
        "WLD": coins["coingecko:worldcoin-wld"]["price"],
        "USDC": 1.0,
        "USDT": 1.0,
        "DAI": 1.0,
        "WXDAI": coins["coingecko:xdai"]["price"],
    }


def prize_usd(symbol: str, prices: dict[str, float]) -> float:
    sym = symbol.upper()
    if sym in ("WETH", "ETH"):
        return prices["ETH"]
    if sym in prices:
        return prices[sym]
    raise RuntimeError(f"no price for prize token {symbol}; add a DefiLlama id, do not guess")


def claim_reward_usd(data_hex: str, decimals: int, usd: float) -> float:
    data = data_hex[2:] if data_hex.startswith("0x") else data_hex
    if len(data) < 64 * 5:
        return 0.0
    reward = int(data[64 * 4:64 * 5], 16)
    return reward / (10 ** decimals) * usd


def prize_count_v2(tx: dict) -> int | None:
    params = {p.get("name"): p.get("value") for p in ((tx.get("decoded_input") or {}).get("parameters") or [])}
    rows = params.get("_prizeIndices")
    if not isinstance(rows, list):
        return None
    count = 0
    for row in rows:
        count += len(row) if isinstance(row, list) else 1
    return count


def v2_claim_txs(explorer: str, claimer: str) -> list[dict]:
    url = f"{explorer}/api/v2/addresses/{claimer}/transactions?filter=to"
    data = http_json(url)
    items = data.get("items") or []
    return [tx for tx in items if tx.get("method") == "claimPrizes" and tx.get("status") == "ok"]


def v2_reward_and_count(explorer: str, tx_hash: str, decimals: int, usd: float) -> tuple[float, int]:
    data = http_json(f"{explorer}/api/v2/transactions/{tx_hash}/logs")
    reward = 0.0
    count = 0
    for log in data.get("items") or []:
        name = ((log.get("decoded") or {}).get("method_call") or "")
        topics = [t.lower() for t in (log.get("topics") or []) if isinstance(t, str)]
        if name.startswith("ClaimedPrize") or (topics and topics[0] == CLAIMED_PRIZE_TOPIC):
            count += 1
            reward += claim_reward_usd(log.get("data") or "0x", decimals, usd)
    return reward, count


def summarize_rows(rows: list[dict]) -> dict:
    gas = [r["gas_usd"] for r in rows]
    fees = [r["fee_usd"] for r in rows]
    nets = [r["fee_usd"] - r["gas_usd"] for r in rows]
    prizes = [r["prizes"] for r in rows if r["prizes"]]
    used = [r["gas_used"] for r in rows if r["gas_used"]]
    return {
        "n": len(rows),
        "newest": rows[0]["ts"] if rows else None,
        "oldest": rows[-1]["ts"] if rows else None,
        "prizes_median": median(prizes),
        "prizes_max": max(prizes) if prizes else None,
        "gas_usd_median": median(gas),
        "gas_usd_p90": pct(gas, 90),
        "gas_usd_max": max(gas) if gas else None,
        "gas_used_median": median(used),
        "gas_used_p90": pct(used, 90),
        "gas_used_max": max(used) if used else None,
        "fee_usd_median": median(fees),
        "fee_usd_p90": pct(fees, 90),
        "fee_usd_max": max(fees) if fees else None,
        "net_usd_median": median(nets),
    }


def tx_gas(tx: dict, native_px: float, gas_price: int) -> tuple[int, float, int]:
    fee = tx.get("fee") or {}
    fee_wei = int((fee.get("value") if isinstance(fee, dict) else None) or 0)
    gas_used = int(tx.get("gas_used") or 0)
    if fee_wei == 0 and gas_used and gas_price:
        fee_wei = gas_used * gas_price
    return fee_wei, fee_wei / 1e18 * native_px, gas_used


def sample_v2(explorer: str, claimer: str, decimals: int, prize_px: float, native_px: float, gas_price: int, relayer: str | None) -> tuple[list[dict], list[dict]]:
    txs = v2_claim_txs(explorer, claimer)
    if relayer:
        txs = [tx for tx in txs if (tx.get("from") or {}).get("hash", "").lower() == relayer.lower()]
    gas_rows = []
    for tx in txs:
        fee_wei, gas_usd, gas_used = tx_gas(tx, native_px, gas_price)
        gas_rows.append({
            "hash": tx["hash"],
            "ts": tx.get("timestamp"),
            "from": (tx.get("from") or {}).get("hash"),
            "prizes": prize_count_v2(tx) or 0,
            "gas_usd": gas_usd,
            "gas_used": gas_used,
            "fee_wei": fee_wei,
        })
    fee_rows = []
    for tx in txs[:SAMPLE_TXS]:
        fee_wei, gas_usd, gas_used = tx_gas(tx, native_px, gas_price)
        prizes = prize_count_v2(tx)
        try:
            reward, log_count = v2_reward_and_count(explorer, tx["hash"], decimals, prize_px)
        except Exception as exc:
            reward, log_count = 0.0, 0
            print(f"  log skip {tx['hash'][:10]} {exc}", flush=True)
        fee_rows.append({
            "hash": tx["hash"],
            "ts": tx.get("timestamp"),
            "prizes": prizes if prizes is not None else log_count,
            "fee_usd": reward,
            "gas_usd": gas_usd,
            "gas_used": gas_used,
        })
        time.sleep(0.05)
    return gas_rows, fee_rows


def newest_cluster(rows: list[dict]) -> list[dict]:
    """Keep the newest day plus the day before when the page spans more than three days."""
    dated = [r for r in rows if r.get("ts")]
    if len(dated) < 5:
        return rows
    newest = max(r["ts"] for r in dated)
    end = datetime.fromisoformat(newest.replace("Z", "+00:00"))
    start = end - timedelta(days=2)
    cluster = []
    for row in dated:
        ts = datetime.fromisoformat(row["ts"].replace("Z", "+00:00"))
        if ts >= start:
            cluster.append(row)
    span_days = (end - datetime.fromisoformat(min(r["ts"] for r in dated).replace("Z", "+00:00"))).days
    if span_days > 3 and len(cluster) >= 5:
        return cluster
    return rows


def collect_chain(chain: dict, prices: dict[str, float], relayer: str | None) -> dict:
    wf = parse_workflow(Path(chain["workflow"]))
    pinned = contracts_of(wf["contracts_url"])
    latest_url = f"https://raw.githubusercontent.com/GenerationSoftware/pt-v5-mainnet/main/deployments/{chain['deployment']}/contracts.json"
    try:
        latest = contracts_of(latest_url)
    except Exception as exc:
        latest = {}
        print(f"  latest contracts skipped: {exc}", flush=True)
    claimer = latest.get("Claimer") or pinned.get("Claimer")
    prize_pool = latest.get("PrizePool") or pinned.get("PrizePool")
    gas_price = int(rpc(chain["rpc"], "eth_gasPrice", []), 16)
    token, symbol, decimals = prize_token_meta(chain["rpc"], prize_pool)
    px = prize_usd(symbol, prices)
    native_px = prices[chain["native"]]
    portion, tiers = tier_max_fees(chain["rpc"], claimer, px)
    history_error = None
    gas_rows: list[dict] = []
    fee_rows: list[dict] = []
    try:
        gas_rows, fee_rows = sample_v2(chain["explorer"], claimer, decimals, px, native_px, gas_price, relayer)
    except Exception as exc:
        history_error = f"{type(exc).__name__}: {exc}"
    gas_for_stats = newest_cluster(gas_rows)
    fee_for_stats = newest_cluster(fee_rows)
    stats = summarize_rows(fee_for_stats)
    # Gas median/p90/max come from every claimPrizes on the explorer page (fee.value
    # is already there). Fee/net come from the 12 log reads. A page that spans more
    # than three days uses the newest two days when that cluster has at least 5 txs.
    gas_stats = summarize_rows([
        {"fee_usd": 0, "gas_usd": r["gas_usd"], "gas_used": r["gas_used"], "prizes": r.get("prizes") or 0, "ts": r.get("ts")}
        for r in gas_for_stats
    ])
    stats["n_gas"] = gas_stats["n"]
    stats["gas_usd_median"] = gas_stats["gas_usd_median"]
    stats["gas_usd_p90"] = gas_stats["gas_usd_p90"]
    stats["gas_usd_max"] = gas_stats["gas_usd_max"]
    stats["gas_used_median"] = gas_stats["gas_used_median"]
    stats["gas_used_p90"] = gas_stats["gas_used_p90"]
    stats["gas_used_max"] = gas_stats["gas_used_max"]
    stats["prizes_median"] = gas_stats["prizes_median"] or stats["prizes_median"]
    stats["prizes_max"] = gas_stats["prizes_max"] or stats["prizes_max"]
    stats["clustered"] = len(gas_for_stats) != len(gas_rows)
    # Execution-only reprice. Misses OP-stack L1 except on Arbitrum, where L1 is inside gas_used.
    if stats["gas_used_median"]:
        stats["gas_usd_repriced_median"] = stats["gas_used_median"] * gas_price / 1e18 * native_px
    suggestion = suggest_threshold(chain["name"], stats["gas_usd_median"], stats["net_usd_median"], tiers)
    return {
        "chain": chain["name"],
        "chain_id": wf["chain_id"],
        "workflow": chain["workflow"],
        "current_threshold": wf["threshold"],
        "threshold_raw": wf["threshold_raw"],
        "reward_recipient": wf["reward_recipient"],
        "pinned_claimer": pinned.get("Claimer"),
        "latest_claimer": latest.get("Claimer"),
        "claimer_queried": claimer,
        "prize_pool": prize_pool,
        "prize_token": token,
        "prize_symbol": symbol,
        "prize_decimals": decimals,
        "prize_usd": px,
        "native_usd": native_px,
        "gas_price_gwei": gas_price / 1e9,
        "max_fee_portion": portion,
        "tier_max_fee_usd": tiers,
        "batch_cap": batch_cap(chain["name"]),
        "history_error": history_error,
        "suggested": suggestion,
        **stats,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check-rule", action="store_true")
    parser.add_argument("--chains", default="", help="comma-separated chain names")
    parser.add_argument("--relayer", default="", help="optional tx sender to filter on; never a private key")
    args = parser.parse_args()
    if args.check_rule:
        return check_rule()
    wanted = {c.strip() for c in args.chains.split(",") if c.strip()}
    prices = load_prices()
    print(json.dumps({"prices": prices}, indent=2), flush=True)
    results = []
    for chain in CHAINS:
        if wanted and chain["name"] not in wanted:
            continue
        print(f"\n==== {chain['name']}", flush=True)
        try:
            row = collect_chain(chain, prices, args.relayer or None)
        except Exception as exc:
            row = {"chain": chain["name"], "error": f"{type(exc).__name__}: {exc}"}
        print(json.dumps(row, indent=2), flush=True)
        results.append(row)
    print("\n==== table")
    print(f"{'chain':<12} {'was':>8} {'suggest':>8} {'gas_med':>10} {'gas_p90':>10} {'fee_med':>10} {'net_med':>10} tiers")
    for row in results:
        if row.get("error"):
            print(f"{row['chain']:<12} ERROR {row['error']}")
            continue
        tiers = ",".join(f"{v:.4f}" for v in row.get("tier_max_fee_usd") or [])
        def fmt(v):
            return "" if v is None else f"{v:.4f}"
        print(
            f"{row['chain']:<12} {fmt(row.get('current_threshold')):>8} {fmt(row.get('suggested')):>8} "
            f"{fmt(row.get('gas_usd_median')):>10} {fmt(row.get('gas_usd_p90')):>10} "
            f"{fmt(row.get('fee_usd_median')):>10} {fmt(row.get('net_usd_median')):>10} {tiers}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

---
name: recalculate-min-profit-threshold
description: Recalculate MIN_PROFIT_THRESHOLD_USD for the PoolTogether v5 prize-claimer GitHub Actions bot on every configured chain. Use when asked to set, refresh, or justify that profit threshold from gas, batch size, and claim fees.
---

# Recalculate MIN_PROFIT_THRESHOLD_USD

Use this for the prize-claimer cron workflows in this repo. Change only the threshold literals unless the task says otherwise. Do not put private keys, RPC URLs from secrets, or API keys in the repo, the skill, or the PR.

Verified against `@generationsoftware/pt-v5-autotasks-library` **1.9.3** (`package.json`). If that version changes, re-read `dist/prizeClaimer.js` and `dist/utils/getUsd.js` before trusting the caps and the L1 rule below.

Run the collector instead of rediscovering queries:

```bash
python3 .cursor/skills/recalculate-min-profit-threshold/collect_claim_stats.py --check-rule
python3 .cursor/skills/recalculate-min-profit-threshold/collect_claim_stats.py
```

`--check-rule` confirms the decision rule still maps the reference sample to the shipped numbers. The full command prints one JSON object per chain and a table. It does not edit workflows.

## Where the threshold lives

Each file under `.github/workflows/` sets a literal:

| Workflow | Chain id |
| --- | --- |
| `cron.mainnet.yml` | 1 |
| `cron.optimism-mainnet.yml` | 10 |
| `cron.gnosis-mainnet.yml` | 100 |
| `cron.world-mainnet.yml` | 480 |
| `cron.base-mainnet.yml` | 8453 |
| `cron.arbitrum-mainnet.yml` | 42161 |
| `cron.scroll-mainnet.yml` | 534352 |

```yaml
env:
  MIN_PROFIT_THRESHOLD_USD: 0.25
```

`index.ts` does `minProfitThresholdUsd: Number(envVars.MIN_PROFIT_THRESHOLD_USD)`.

`loadEnvVars()` in the library reads `process.env.MIN_PROFIT_THRESHOLD_USD`. `loadPrizeClaimerEnvVars()` passes that through and also reads `REWARD_RECIPIENT`, `SUBGRAPH_URL`, and `EXTENDED_FLAGS`. It does not read `CLAIM_REWARDS`.

The value is a workflow literal, not `${{ vars.* }}` or `${{ secrets.* }}`. It was a secret only in the original import and has been hardcoded since 2024-04-08. A repository variable with the same name does not override a literal. If a future workflow uses `${{ secrets.MIN_PROFIT_THRESHOLD_USD }}` or `${{ vars.MIN_PROFIT_THRESHOLD_USD }}`, a PR cannot change the stored value: write the literal into the workflow env and say that in the PR. Listing Actions variables may 403; the workflow source is the check.

Do not read `CUSTOM_RELAYER_PRIVATE_KEY`.

## How the library compares it

The threshold is extra profit **after gas**, not a minimum fee.

Normal vaults, `getClaimInfo` in `dist/prizeClaimer.js`: grow the batch one prize at a time while both are true:

- net profit is still rising
- `netProfitUsd > minProfitThresholdUsd`

`netProfitUsd = nextClaimRewardUsd - totalCostUsd`. The reward is the VRGDA claim fee from `computeTotalFees`, converted with the prize token's USD price. Gas for one claim is `gasCostOneClaimUsd`. Each extra claim adds `gasCostEachFollowingClaimUsd` (gas of two claims minus gas of one).

Then `processNormalVault` sends `claimPrizes` in slices of:

- **30** prizes (`TOTAL_CLAIM_COUNT_PER_TRANSACTION`) on Ethereum, Optimism, Base, Arbitrum, World
- **15** prizes on Scroll and Gnosis (`LOWER_GAS_LIMIT_CHAINS`)

Tier **0** (grand prize) is removed before this, along with GP-booster winners. Do not size the threshold off the grand prize.

Base PT Classic vault `0xaf2b22b7155da01230d72289dcecb7c41a5a4bd8` uses the same `netProfitUsd > minProfitThresholdUsd` test per slice of 30. Those rewards are treated as native ETH (`formatEther` times the native price). `minReward` is set to 90% of the simulated reward.

### L1 data fee

`getFeesUsd` is `gasPrice * gasLimit + getL1GasFee`, times the native token price. `CHAIN_GAS_PRICE_MULTIPLIERS` does **not** apply to these mainnets (only Arbitrum Sepolia is listed).

`getL1GasFee` calls `GasPriceOracle` at `0x4200…000F` `getL1Fee(txData)` **only for Optimism** (and Optimism Sepolia). Every other chain, including Base, World, and Scroll, gets **0** in the bot's estimate.

On-chain cost is different:

- Optimism, Base, World, Scroll: the sender pays an L1 data fee. Blockscout `fee.value` includes it. The bot's estimate includes it only on Optimism.
- Arbitrum: L1 data is charged inside `gas_used`, so `gas_used * gas_price` is the full fee.
- Ethereum and Gnosis: no separate L1 data fee. Gnosis gas price is a few wei, so gas is about $0.

Prefer explorer `fee.value` for "what a tx costs". Use the bot's Optimism-only L1 rule when judging whether the bot's own estimate will clear the threshold on Base, World, or Scroll (it can look cheaper than the real tx).

## What to pull

### Relayer

`REWARD_RECIPIENT: ''` means `findRecipient` pays claim fees to the relayer derived from `CUSTOM_RELAYER_PRIVATE_KEY`. The address is not in git.

```bash
gh api repos/OWNER/REPO/actions/workflows --jq '.workflows[] | {name,path,state}'
gh api "repos/OWNER/REPO/actions/runs?per_page=1" --jq .total_count
```

If runs exist, open one log and read `setting recipient to relayer address: 0x…`. That is `tx.from` when the recipient is blank. Pass it as `--relayer 0x…` to keep only that sender. If fewer than this bot's own txs show up, drop the filter and use every `claimPrizes` to the claimer. This fork's workflows were `disabled_manually` with **0** runs, so the thresholds used all claimer txs. Logs can contain RPC URLs; do not paste them.

### One script, not a log walk

Do not binary-search `eth_getLogs` on public RPCs. PublicNode returns an empty array or `Archive requests require a personal token` once you leave the tip, and claims are often months old. Do not page Blockscout history. One tx page plus 12 receipts is enough for median, p90, and max.

`collect_claim_stats.py` does this:

1. Read `CHAIN_ID`, `MIN_PROFIT_THRESHOLD_USD`, `REWARD_RECIPIENT`, and `CONTRACT_JSON_URL` from each workflow.
2. Load `PrizePool` and `Claimer` from that pinned JSON **and** from `https://raw.githubusercontent.com/GenerationSoftware/pt-v5-mainnet/main/deployments/<chain>/contracts.json`. Query the **latest** claimer. Pinned Arb, Base, and Optimism claimers have been stale while the prize pool address stayed the same. The bot itself calls `vault.claimer()` at runtime.
3. Prices, one request: `https://coins.llama.fi/prices/current/coingecko:ethereum,coingecko:xdai,coingecko:worldcoin-wld`. WETH uses ETH. WXDAI uses xDAI. USDC/USDT/DAI are $1. Do not price World rewards as ETH.
4. `eth_gasPrice`, `prizeToken()`, `symbol()`, `decimals()`, `maxFeePortionOfPrize()`, and `computeMaxFee(uint8)` for tiers 1–8. Stop at the first absurd uint (empty tier, around `2^256`).
5. `GET {explorer}/api/v2/addresses/{claimer}/transactions?filter=to` once. Keep `method == claimPrizes` and `status == ok`. Gas USD for every tx on that page is `fee.value` (actual wei paid, L1 included) times the native price. If `fee.value` is missing, use `gas_used * eth_gasPrice`. If the page spans more than three days, gas median/p90/max use the newest two days when that cluster has at least five txs. Otherwise the whole page is the sample (Scroll's claims are months apart, so the page stays one sample).
6. Fetch logs for **12** txs only: `GET {explorer}/api/v2/transactions/{hash}/logs`. Sum `ClaimedPrize` `claimReward` (non-indexed word index 4, uint96) and divide by prize decimals. Topic `0x81d4e3306aa30f56dc9c3949abd8c27539b445f9ef380425f39f3f7114888e4f`. Blockscout topics can contain nulls; skip those. Prize count is the length of `_prizeIndices`, or the number of `ClaimedPrize` logs.

Public endpoints the script uses:

| Chain | RPC | Explorer |
| --- | --- | --- |
| Ethereum | `https://ethereum-rpc.publicnode.com` | `https://eth.blockscout.com` |
| Optimism | `https://mainnet.optimism.io` | `https://optimism.blockscout.com` |
| Gnosis | `https://rpc.gnosischain.com` | `https://gnosis.blockscout.com` |
| World | `https://worldchain-mainnet.g.alchemy.com/public` | `https://worldchain-mainnet.explorer.alchemy.com` |
| Base | `https://mainnet.base.org` | `https://base.blockscout.com` |
| Arbitrum | `https://arb1.arbitrum.io/rpc` | `https://arbitrum.blockscout.com` |
| Scroll | `https://rpc.scroll.io` | `https://scroll.blockscout.com` |

Selectors: `prizeToken()` `0xd0ef024a`, `symbol()` `0x95d89b41`, `decimals()` `0x313ce567`, `maxFeePortionOfPrize()` `0xfdbadea6`, `computeMaxFee(uint8)` `0x82133458` plus the tier as a uint256 word.

If Blockscout returns 403 or 503, do not retry in a loop. Keep the RPC max fees and gas price, and say the tx sample is missing. Base is the usual failure. Arb and Gnosis v1 `module=account&action=txlist` sometimes works when v2 does not; one try, then stop.

Report gas USD and gas used as median, p90, and max. Report fee USD as median, p90, and max, plus median net (`fee - gas`) and median prize count.

## Decision rule

Implemented as `suggest_threshold` in the collector. Snap grid: `0.01, 0.02, 0.05, 0.10, 0.25, 0.50, 1, 2`.

1. Ignore empty tiers (`computeMaxFee` above $1,000,000).
2. If `batch_cap * best live tier max fee <= $0.08`, a threshold near $0.10 can never pass. Use **$0.01** when `3 * best >= $0.01`, else **$0.005**. Scroll's only tier is about $0.0037 and the cap is 15, so a full batch grosses about $0.056 and the result is **$0.01**.
3. If median gas is at least **$0.05**, use about **1.3× median gas**, and if median historical net is higher than gas, do not exceed **65% of that net**. Snap to the grid. Ethereum at about $0.19 gas and $0.40 median net snaps to **$0.25**.
4. Otherwise use **$0.02**. Gas is under a cent, or a few cents, and a real tier is worth more than a full tiny batch. $0.02 is above one canary prize and still reachable for Base tier 3 (~$0.61), Optimism tier 3 (~$0.25), Gnosis tier 3 (~$0.19), World tier 2 (~$0.39), or a few Arbitrum prizes at ~$0.022 each.

Reference sample (`--check-rule`), which must keep producing these values:

| Chain | Gas median | Net median | Live tier max fees | Result |
| --- | ---: | ---: | --- | ---: |
| Ethereum | 0.186 | 0.396 | 58.43, 5.50, 0.45, 0.056 | 0.25 |
| Arbitrum | 0.02 |  | 0.022 | 0.02 |
| Base | 0.001 |  | 49.04, 8.50, 0.61, 0.0185 | 0.02 |
| Optimism | 0.00017 | 0.000038 | 41.25, 2.63, 0.25, 0.020, 0.0041 | 0.02 |
| Gnosis | 0 |  | 11.48, 1.54, 0.19, 0.013 | 0.02 |
| Scroll | 0.00025 | 0.0014 | 0.0037 | 0.01 |
| World | 0.0037 | -0.002 | 3.34, 0.39, 0.0126, 0.0015 | 0.02 |

Those rows are the reference sample that produced the values in the threshold PR (ETH $1,663.56, WLD $0.242). The Ethereum row is every claimer in the last draw (prize-pool `ClaimedPrize` logs, median gas about $0.19, median net about $0.40), not one claimer contract's latest page. Optimism, Scroll, and World rows are that claimer's own txs. Arbitrum, Base, and Gnosis gas figures are the stand-in used when explorer history was blocked; their tier fees were measured with `computeMaxFee`.

A fresh run of the script samples the **claimer contract's** latest page, then the newest two days. That can suggest a lower Ethereum number when this claimer's recent txs are smaller than the all-claimer last draw (a later run saw median gas about $0.06 and suggested $0.05). Use the fresh `suggested` value. Keep the reference table only as the regression check for `--check-rule`. If Ethereum has no txs, the script leaves the suggestion empty instead of emitting $0.02.

## Chain caveats

- **Actions logs.** Zero runs is normal on a fork with workflows disabled. Do not wait on them.
- **Stale draws.** `ContributePrizeTokens` can continue after `DrawAwarded` stops. Ethereum's last `DrawAwarded` in that run was 2026-08-07, and the claim sample was 7–8 Aug 2026. Old `gas_used` is still the right shape; reprice it. Fee tokens are repriced at today's price.
- **World prize token is WLD** (`0x2cfc85d8e48f8eab294be644d9e25c3030863003`, 18 decimals), not WETH. Pricing it as ETH overstates fees by about ETH/WLD. Gas on World is still ETH. Low-tier World batches in that sample cost more gas (~$0.004) than they paid in WLD.
- **Gnosis prize token is WXDAI.** Native gas is xDAI. Both are about $1. Gas is negligible.
- **Optimism and Base prize token** is WETH at `0x4200…0006`. Scroll prize token is WETH at `0x5300…0004`.
- **`maxFeePortionOfPrize` was 0.10** on every chain checked. A tier's max fee is 10% of that tier's prize.
- **Canaries.** Optimism tiers 5–7 and World/Base/Gnosis tier 4 max out at about $0.001–$0.020. One of those prizes should not clear the threshold. The rule uses the best tier for the "unreachable" test so a canary does not force Scroll's $0.01 path on Optimism.
- **Arbitrum** often has a single live tier near $0.022. $0.05 is larger than one prize's entire fee. $0.02 needs a few prizes in the batch of 30.
- **Base Blockscout** is often 403/503. Max fees via `https://mainnet.base.org` still work. Optimism's measured total fee (median about $0.00017, including L1) is the analogue for Base's OP-stack data fee, and the bot does not add that L1 fee on Base.
- **PT Classic** exists only on Base and shares this threshold. Say so if the sample did not separate classic txs.
- **Library batch vs observed batch.** Other claimers sometimes submit more than 30 prizes. This bot will not. Caps stay 30 and 15.

## PR description

One PR, workflow env only. Per-chain old to new table, then the comparison rule in a sentence, the price sources, and the gaps (missing Actions logs, missing explorer sample). No secrets.

```markdown
## Summary

`MIN_PROFIT_THRESHOLD_USD` is a literal in each workflow `env` block. `index.ts` passes it to the autotasks library as `minProfitThresholdUsd`. The library subtracts gas first, then keeps adding prizes only while net profit is still rising and `netProfitUsd > minProfitThresholdUsd`. Batches are capped at 30 prizes, or 15 on Scroll and Gnosis. Optimism is the only chain where the bot adds the L1 data fee.

## Values

| Chain | Was | Now | Why |
| --- | ---: | ---: | --- |
| Ethereum | 1 | **0.25** | Median 16 prizes, 1.63M gas, about $0.19 at the measured gas price. Median fees $0.57, median net $0.40. $0.25 is about 1.3× gas and under that net. |
| Arbitrum | 0.05 | **0.02** | Only tier max fee ~$0.022. $0.05 is larger than one prize. |
| Base | 0.010 | **0.02** | Tier 3 max ~$0.61, tier 4 max ~$0.019. Execution gas is sub-cent. |
| Optimism | 0.05 | **0.02** | Measured median gas ~$0.00017 including L1. Tier 4 max is $0.020, so $0.05 blocks it. |
| Gnosis | 0.1 | **0.02** | Gas ~$0. Tier 3 max ~$0.19, tier 4 max ~$0.013. |
| Scroll | 0.1 | **0.01** | Only tier max ~$0.0037. Cap 15 grosses ~$0.056, so $0.10 cannot pass. |
| World | 0.01 | **0.02** | Prize token WLD. Median gas ~$0.0037. Tier 2 max ~$0.39, tier 3 max ~$0.013. |

Prices: ETH $… (DefiLlama `coingecko:ethereum`), WLD $… (`coingecko:worldcoin-wld`), xDAI $…. Actions runs: none / N. Replace every figure with the fresh script output.
```

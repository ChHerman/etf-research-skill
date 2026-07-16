---
name: etf-research
description: Research equity indices and non-leveraged equity ETFs in the US, Hong Kong, or mainland China using valuation-first Buffett/Munger analysis plus Bogle/Vanguard and evidence-based indexing principles. Use for index-code analysis, index methodology and constituent look-through, recommending exact-tracking ETFs, ETF valuation, growth, dividends, fees, tracking, liquidity, risk, expected returns, price bands, peer comparison, or thesis-drift updates. Do not use for individual stocks, personal portfolio allocation, bond/commodity/crypto indices or ETFs, or leveraged/inverse products.
---

# ETF Value Research

Produce decision-ready Chinese index/ETF research reports and auditable JSON snapshots. Treat a good index, a good implementation ETF, and a good investment at the current price as three separate questions.

## Route the request

| Request | Mode |
|---|---|
| Analyze one supported ETF | `research` |
| Analyze an equity index and recommend corresponding ETFs | `index` |
| Compare 2–5 supported ETFs | `compare` |
| Refresh prior work or ask what changed | `update` |
| Check an existing snapshot | `validate` |

Support broad, sector, thematic, dividend, value, quality, and other equity indices when their rules and constituents can be verified. Reject individual stocks, personal portfolio construction, fixed-income, commodity, crypto, leveraged, and inverse indices or ETFs. Do not force the equity valuation model onto them.

## Load only the needed references

- Read [philosophy.md](references/philosophy.md) before interpreting product quality, valuation, or action thresholds.
- Read [data-sources.md](references/data-sources.md) before collecting live or official data.
- Read [methodology.md](references/methodology.md) before setting scenario assumptions or explaining scores.
- Read [snapshot-schema.md](references/snapshot-schema.md) when creating an official-data overlay, repairing JSON, or extending scripts.

## Mandatory workflow

1. Run `date` and use it as the report data cutoff.
2. Classify the identifier as an equity index, a non-leveraged equity ETF, or out of scope. For ambiguous numeric codes, verify on the index provider, exchange, or issuer website instead of guessing.
3. Collect primary evidence before making a recommendation:
   - for an index: index-provider methodology, factsheet, constituents, valuation and rebalance rules;
   - for an ETF: issuer factsheet/prospectus and full holdings;
   - exchange or regulator disclosure when available.
4. For index mode, discover listed ETFs claiming to track the index and verify each benchmark against issuer/exchange primary material. Search both the exact code and full index name; do not recommend by name similarity.
5. Cross-check market/product fields with a second independent source. Explain every difference above 1%; never fill a gap with an estimate presented as fact.
6. Create a JSON overlay following [snapshot-schema.md](references/snapshot-schema.md). Put verified candidates in `related_etfs`; set `exact_benchmark: true` only after checking the benchmark code or full legal name.
7. Set `tier: primary` only for issuer, index-provider, exchange, or regulatory material actually inspected. The URL must use HTTPS on a recognized official domain; an arbitrary hostname plus a self-declared `primary` label never satisfies a hard gate.
8. Run the relevant command from this skill directory. Install [requirements.txt](scripts/requirements.txt) into an isolated environment if imports are missing; never silently alter the user's global Python.
9. Inspect the generated snapshot and report. Rerun with corrected official data if validation reports an error.
10. Verify that every recommendation follows the confidence gates and that the report distinguishes verified facts, calculations, inferences, implementation recommendations, and investment actions.

## Commands

```bash
python scripts/etf_research.py research \
  --ticker VOO --market auto --report-currency CNY \
  --official-data /path/to/VOO.json

python scripts/etf_research.py index \
  --code 931139 --market auto --report-currency CNY \
  --official-data /path/to/931139-index-and-etfs.json

python scripts/etf_research.py compare \
  --tickers VOO SPY IVV --report-currency CNY \
  --official-data-dir /path/to/official-overlays

python scripts/etf_research.py update \
  --ticker VOO --market auto --official-data /path/to/VOO.json

python scripts/etf_research.py update \
  --ticker 931139 --instrument index --market auto \
  --official-data /path/to/931139-index-and-etfs.json

python scripts/etf_research.py validate --snapshot /path/to/snapshot.json
```

The CLI writes dated, non-overwriting ETF artifacts under `reports/` and `data/snapshots/`. Index artifacts use `reports/indices/<code>/` and `data/snapshots/indices/<code>/`. Use `--output-root` to change the repository root.

## Non-negotiable calculation rules

- Aggregate earnings as weighted earnings yield, including loss-making constituents; never average constituent P/E ratios.
- Show the actual weight covered by fundamental data. Rate `>=85%` high confidence, `60%–85%` medium, and `<60%` low.
- With low coverage or without verified primary sources, cap the action at `观察` and omit precise buy prices.
- Require explicit bear/base/bull assumptions. If target multiples or growth assumptions are absent, leave scenario valuation blank.
- Keep the fixed 100-point weights: valuation/return 30, quality/growth 25, index/diversification 15, cost/tracking/liquidity 15, dividend 10, governance/transparency/risk 5.
- Treat hard gates as dominant over total score. A high score cannot override opaque methodology, structural defects, missing primary evidence, or inadequate coverage.
- Treat a positive ETF premium above 1% as an execution hard gate: cap the action at `观察`, set the reference position to 0%, and omit precise ETF price bands until the premium contracts.
- Apply the action hurdles exactly: 10% expected annualized return; 20% margin of safety to start; above 30% to add. Reduce only when prospective return falls below 5% or price exceeds the fair-value ceiling; exit only on thesis or product invalidation.
- For index mode, score index attractiveness separately from ETF implementation quality. Rank only exact-tracking, listed, non-leveraged equity ETFs with auditable issuer/exchange sources.
- Recommend the best implementation ETF even when the index action is `观察`, but state clearly that product preference is not a buy recommendation. Do not produce an ETF price band without medium/high index valuation confidence and a qualified ETF candidate.

## Comparison and update rules

- Name a preferred ETF only when the benchmark code or verified legal benchmark name is identical. Category labels such as `Large Blend` are not enough; otherwise provide use cases instead of a fake winner.
- Show local-currency and CNY results. Keep tax results pre-tax unless the user supplies a tax assumption; use sensitivity ranges, not assumed residency.
- In update mode, compare benchmark rules, fees, holdings, concentration, valuation, growth, dividend, AUM, liquidity, tracking, premium/discount, preferred ETF, score, and expected return. Label the thesis `增强`, `未变`, `弱化`, or `失效`.

## Release checks

- Run `quick_validate.py` from the system `skill-creator` with a Python environment containing PyYAML.
- Run all tests under the repository `tests/` directory.
- Run live smoke tests for one US, one Hong Kong, and one mainland ETF when network access is available.
- Forward-test realistic index, research, comparison, and update prompts in fresh agents. Fix any case that invents data, recommends a merely similar ETF, bypasses gates, or triggers on excluded requests.

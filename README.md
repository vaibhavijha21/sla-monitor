# API Latency SLA Monitor

Command-line tool that evaluates daily API latency and error telemetry (CSV) against SLA degradation rules (JSON) and prints triggered alerts ordered by date and rule ID.

## Requirements & Setup
- **Python:** Python 3.10+ (tested on Python 3.12.6).
- **Dependencies:** None. Uses only the Python standard library (`argparse`, `csv`, `datetime`, `fractions`, `json`, `math`, `re`, `sys`, `unittest`).

## How to Run
```bash
python alerts.py telemetry.csv rules.json
```
Run the automated test suite:
```bash
python -m unittest discover -s tests -v
```

## Input Formats & Rules
- **Telemetry CSV:** Required columns `date,endpoint,p95_ms,error_rate` (`YYYY-MM-DD`, non-empty endpoint, `p95_ms >= 0`, `0 <= error_rate <= 1`). Rows may be unsorted; duplicates per `(endpoint, date)` are rejected.
- **Rules JSON:** Top-level list of rule objects with unique string `id`, `endpoint`, `type`, and rule parameters:
  1. `sla_breach`: `p95_ms > max_ms` for `consecutive_days` (not already in breach the prior day) and `>= cooldown_days` since last alert.
  2. `pct_spike`: today's `p95_ms >= baseline * (1 + increase_pct / 100)` where `baseline` is the mean of the prior `window_days` (excluding today) and `baseline >= min_baseline_ms`.
  3. `error_budget_burn`: trailing `window_days` mean `error_rate` (including today) `> max_avg_error_rate`.
  4. `p95_volatility`: trailing `window_days` latency range `max(p95_ms) - min(p95_ms)` (including today) `> max_range_ms`.

## Key Design Decisions & Assumptions
- **Missing Dates & Cooldown (Implementation Assumptions):** The brief requires full windows without specifying missing-date behavior. I chose a conservative rule: a window is valid only when all required calendar days are consecutive with no gaps; any gap breaks `sla_breach` streaks and resets prior-condition state in windowed rules so episodes cannot bridge missing data. For `sla_breach` cooldown, "at least `cooldown_days` elapsed" uses `(current_date - last_alert_date).days >= cooldown_days` (e.g., firing on Day 2 with `cooldown_days: 3` allows a new recovered episode on Day 5).
- **Exact Boundary Arithmetic:** Rule comparisons use `fractions.Fraction` (via string decimal representation) to avoid IEEE-754 binary float rounding errors on exact thresholds (e.g., `300 * 1.1` or `(0.1 + 0.2) / 2`).
- **Alert Ordering & Output:** Sorted by `date` ascending, then `rule_id` ascending (numeric string IDs compared numerically before lexicographic fallback for non-numeric IDs). Prints nothing to stdout if no alerts fire; errors exit non-zero on stderr; rules referencing endpoints absent from telemetry emit a warning to stderr and are skipped. Header-only CSVs produce zero alerts rather than failing.

## AI Assistant Usage & Corrections
- **Prompts Used:** Asked the assistant to analyze the assessment brief and build guide, write `unittest` tests covering boundaries/missing dates/validation before implementation, implement `alerts.py` using only the standard library, and review floating-point and edge-case behavior.
- **What Was Caught & Changed:** During test verification, the initial integration test fixture used error rates `0.01` and `0.03` over a 2-day window against `max_avg_error_rate: 0.02`, expecting an alert—which failed hand-verification because the mean (`0.02`) only equals the strict `>` threshold. I updated the test case (`0.035`) to test a true crossing, and added `utf-8-sig` file decoding plus `Fraction`-based comparisons after reviewing boundary precision risks. *(Note: Review this section after your own code walkthrough to add anything else you adjusted.)*

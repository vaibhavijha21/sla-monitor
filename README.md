# API Latency SLA Monitor

A command-line tool that checks daily API performance data against SLA (Service Level Agreement) rules and reports every alert that should fire.

You give it two files:
- a **telemetry CSV** (daily latency and error numbers per endpoint)
- a **rules JSON** (the conditions that should trigger an alert)

It prints the triggered alerts, sorted by date and then by rule ID.

---

## Table of Contents
1. [Requirements](#requirements)
2. [How to Run](#how-to-run)
3. [Input Formats](#input-formats)
4. [Alert Rules](#alert-rules)
5. [Design Decisions](#design-decisions)
6. [Output Behavior](#output-behavior)
7. [AI Assistant Usage](#ai-assistant-usage)

---

## Requirements

- **Python 3.10 or newer** (tested on Python 3.12.6)
- **No external libraries needed.** The tool uses only Python's standard library.

## How to Run

Run the monitor:

```bash
python alerts.py telemetry.csv rules.json
```

Run the automated tests:

```bash
python -m unittest discover -s tests -v
```

---

## Input Formats

### Telemetry CSV

The file must contain these columns:

| Column       | Description                         | Valid values                |
|--------------|-------------------------------------|-----------------------------|
| `date`       | Day of the measurement              | `YYYY-MM-DD`                |
| `endpoint`   | Name of the API endpoint            | Any non-empty text          |
| `p95_ms`     | 95th percentile latency (ms)        | `0` or greater              |
| `error_rate` | Share of requests that failed       | Between `0` and `1`         |

Notes:
- Rows can be in any order.
- Each `(endpoint, date)` pair may appear only once. Duplicates are rejected.
- A file with only a header row is valid and produces no alerts.

### Rules JSON

A list of rule objects. Every rule needs:
- a unique text `id`
- an `endpoint`
- a `type` (see below)
- the parameters for that type

Example:

```json
[
  {
    "id": "1",
    "endpoint": "/checkout",
    "type": "sla_breach",
    "max_ms": 500,
    "consecutive_days": 3,
    "cooldown_days": 5
  },
  {
    "id": "2",
    "endpoint": "/checkout",
    "type": "error_budget_burn",
    "window_days": 7,
    "max_avg_error_rate": 0.02
  }
]
```

---

## Alert Rules

| Rule type           | Parameters                                          | Alert fires when...                                                                                                                                                  |
|---------------------|-----------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `sla_breach`        | `max_ms`, `consecutive_days`, `cooldown_days`       | `p95_ms` stays above `max_ms` for `consecutive_days` in a row, the endpoint was not already in breach the day before, and at least `cooldown_days` have passed since the last alert. |
| `pct_spike`         | `increase_pct`, `window_days`, `min_baseline_ms`    | Today's `p95_ms` is at least `baseline × (1 + increase_pct / 100)`. The baseline is the average of the previous `window_days` (not including today) and must be at least `min_baseline_ms`. |
| `error_budget_burn` | `window_days`, `max_avg_error_rate`                 | The average `error_rate` over the last `window_days` (including today) is **above** `max_avg_error_rate`.                                                            |
| `p95_volatility`    | `window_days`, `max_range_ms`                       | Over the last `window_days` (including today), the gap between the highest and lowest `p95_ms` is **above** `max_range_ms`.                                          |

---

## Design Decisions

The assessment brief did not cover a few situations, so these were my choices.

### Missing dates
A window counts only if every calendar day in it is present, with no gaps. If a day is missing:
- any `sla_breach` streak is broken
- the "previous state" of windowed rules is reset

This means an alert episode can never be stretched across missing data.

### Cooldown for `sla_breach`
Cooldown is checked with:

```
(current_date - last_alert_date).days >= cooldown_days
```

Example: if an alert fires on Day 2 and `cooldown_days` is 3, a new alert is allowed from Day 5, provided the endpoint recovered and breached again.

### Exact number comparisons
Comparisons use Python's `fractions.Fraction` instead of regular floating-point numbers. This avoids tiny rounding errors on values that sit exactly on a threshold, such as `300 * 1.1` or `(0.1 + 0.2) / 2`.

---

## Output Behavior

| Situation                                        | What happens                                  |
|--------------------------------------------------|-----------------------------------------------|
| Alerts fire                                      | Printed to stdout, sorted by date, then rule ID |
| No alerts fire                                   | Nothing is printed                            |
| Invalid input or other error                     | Message on stderr, non-zero exit code         |
| Rule refers to an endpoint not in the telemetry  | Warning on stderr, that rule is skipped       |

**Rule ID sorting:** IDs that are numbers are compared numerically (so `2` comes before `10`). Non-numeric IDs are sorted alphabetically.

---

## AI Assistant Usage

I used an AI assistant throughout the project:
- to analyze the assessment brief and plan the build
- to write `unittest` tests first, covering boundaries, missing dates, and input validation
- to implement `alerts.py` using only the standard library
- to review floating-point and edge-case behavior

### What I verified and corrected
- **Wrong test case:** One integration test used error rates `0.01` and `0.03` over 2 days with `max_avg_error_rate: 0.02` and expected an alert. Checking by hand showed the average is exactly `0.02`, which only *equals* the limit and does not exceed it. I changed the values (to `0.035`) so the test shows a real crossing.
- **File encoding:** I added `utf-8-sig` decoding so CSV files with a byte-order mark are read correctly.
- **Precision:** After reviewing boundary risks, I switched comparisons to `Fraction`-based arithmetic.
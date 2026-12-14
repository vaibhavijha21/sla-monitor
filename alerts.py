"""Command-line tool to evaluate SLA degradation rules on daily API telemetry."""

from __future__ import annotations

import argparse
import csv
from datetime import date, datetime, timedelta
from fractions import Fraction
import json
import math
import re
import sys
from typing import Any


REQUIRED_CSV_COLUMNS = ("date", "endpoint", "p95_ms", "error_rate")
SUPPORTED_RULE_TYPES = (
    "sla_breach",
    "pct_spike",
    "error_budget_burn",
    "p95_volatility",
)
DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ValidationError(Exception):
    """Raised when telemetry CSV or rules JSON fails input validation."""


def _is_valid_number(value: Any) -> bool:
    """Return True if value is a finite int or float (excluding booleans)."""
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(value)
    )


def _is_valid_int(value: Any) -> bool:
    """Return True if value is an integer (excluding booleans)."""
    return not isinstance(value, bool) and isinstance(value, int)


def _to_fraction(value: int | float | Fraction | str) -> Fraction:
    """Convert a numeric value to an exact Fraction via its decimal representation."""
    if isinstance(value, Fraction):
        return value
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Non-finite numeric value: {value}")
        return Fraction(str(value))
    return Fraction(value)


def _format_number(value: int | float) -> str:
    """Format numeric rule thresholds cleanly without trailing '.0' for whole integers."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _parse_date(raw_date: str, row_num: int) -> date:
    """Parse a strict YYYY-MM-DD date string into a datetime.date object."""
    cleaned = raw_date.strip()
    if not DATE_PATTERN.match(cleaned):
        raise ValidationError(
            f"Invalid date '{raw_date}' on CSV row {row_num}; expected YYYY-MM-DD."
        )
    try:
        return datetime.strptime(cleaned, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValidationError(
            f"Invalid calendar date '{raw_date}' on CSV row {row_num}."
        ) from exc


def _parse_csv_float(raw_value: str, field_name: str, row_num: int) -> float:
    """Parse a finite numeric CSV field."""
    cleaned = raw_value.strip()
    if not cleaned:
        raise ValidationError(
            f"Missing numeric value for '{field_name}' on CSV row {row_num}."
        )
    try:
        parsed = float(cleaned)
    except ValueError as exc:
        raise ValidationError(
            f"Invalid numeric value '{raw_value}' for '{field_name}' on CSV row {row_num}."
        ) from exc
    if not math.isfinite(parsed):
        raise ValidationError(
            f"Non-finite value '{raw_value}' for '{field_name}' on CSV row {row_num}."
        )
    return parsed


def load_telemetry(csv_file: str) -> dict[str, list[dict[str, Any]]]:
    """Load, validate, group by endpoint, and chronologically sort telemetry CSV rows."""
    try:
        with open(csv_file, mode="r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames is None:
                raise ValidationError(f"Telemetry CSV file '{csv_file}' is empty.")

            cleaned_headers = [
                col.strip() if col is not None else "" for col in reader.fieldnames
            ]
            reader.fieldnames = cleaned_headers

            missing_cols = [
                col for col in REQUIRED_CSV_COLUMNS if col not in cleaned_headers
            ]
            if missing_cols:
                raise ValidationError(
                    f"Telemetry CSV missing required column(s): {', '.join(missing_cols)}."
                )

            for req_col in REQUIRED_CSV_COLUMNS:
                if cleaned_headers.count(req_col) > 1:
                    raise ValidationError(
                        f"Telemetry CSV contains duplicate column '{req_col}'."
                    )

            grouped: dict[str, list[dict[str, Any]]] = {}
            seen_keys: set[tuple[str, date]] = set()

            for row_num, row in enumerate(reader, start=2):
                if None in row or any(row[col] is None for col in REQUIRED_CSV_COLUMNS):
                    raise ValidationError(
                        f"Malformed CSV row {row_num}: column count does not match header."
                    )

                parsed_date = _parse_date(row["date"], row_num)
                endpoint = row["endpoint"].strip()
                if not endpoint:
                    raise ValidationError(f"Empty endpoint on CSV row {row_num}.")

                p95_ms = _parse_csv_float(row["p95_ms"], "p95_ms", row_num)
                if p95_ms < 0:
                    raise ValidationError(
                        f"Negative p95_ms ({p95_ms}) on CSV row {row_num}."
                    )

                error_rate = _parse_csv_float(row["error_rate"], "error_rate", row_num)
                if error_rate < 0 or error_rate > 1:
                    raise ValidationError(
                        f"error_rate ({error_rate}) must be between 0 and 1 on CSV row {row_num}."
                    )

                dedup_key = (endpoint, parsed_date)
                if dedup_key in seen_keys:
                    raise ValidationError(
                        f"Duplicate telemetry record for endpoint '{endpoint}' on {parsed_date.isoformat()} (CSV row {row_num})."
                    )
                seen_keys.add(dedup_key)

                grouped.setdefault(endpoint, []).append(
                    {
                        "date": parsed_date,
                        "p95_ms": p95_ms,
                        "error_rate": error_rate,
                    }
                )
    except ValidationError:
        raise
    except (FileNotFoundError, IsADirectoryError, PermissionError, OSError) as exc:
        raise ValidationError(
            f"Unable to read telemetry CSV '{csv_file}': {exc}"
        ) from exc
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValidationError(
            f"Malformed telemetry CSV '{csv_file}': {exc}"
        ) from exc

    for endpoint_records in grouped.values():
        endpoint_records.sort(key=lambda rec: rec["date"])

    return grouped


def _reject_non_finite_constant(constant: str) -> None:
    """Reject JSON NaN, Infinity, and -Infinity constants during parsing."""
    raise ValidationError(f"Non-finite JSON numeric constant '{constant}' is not allowed.")


def _validate_required_fields(rule: dict[str, Any], required: tuple[str, ...], rule_id: str) -> None:
    """Ensure all required parameters for a rule type are present."""
    missing = [field for field in required if field not in rule]
    if missing:
        raise ValidationError(
            f"Rule '{rule_id}' ({rule['type']}) is missing required parameter(s): {', '.join(missing)}."
        )


def _validate_positive_int(rule: dict[str, Any], field: str, rule_id: str) -> None:
    """Validate that a rule parameter is a positive integer (>= 1)."""
    val = rule[field]
    if not _is_valid_int(val) or val < 1:
        raise ValidationError(
            f"Rule '{rule_id}' field '{field}' must be a positive integer."
        )


def _validate_non_negative_number(rule: dict[str, Any], field: str, rule_id: str) -> None:
    """Validate that a rule parameter is a finite non-negative number."""
    val = rule[field]
    if not _is_valid_number(val) or val < 0:
        raise ValidationError(
            f"Rule '{rule_id}' field '{field}' must be a finite non-negative number."
        )


def _validate_rule(raw_rule: Any, index: int, seen_ids: set[str]) -> dict[str, Any]:
    """Validate a single rule dictionary and return a normalized copy."""
    if not isinstance(raw_rule, dict):
        raise ValidationError(f"Rule at index {index} must be a JSON object.")

    if "id" not in raw_rule or not isinstance(raw_rule["id"], str) or not raw_rule["id"].strip():
        raise ValidationError(f"Rule at index {index} must have a non-empty string 'id'.")
    rule_id = raw_rule["id"].strip()

    if rule_id in seen_ids:
        raise ValidationError(f"Duplicate rule ID '{rule_id}' in rules file.")
    seen_ids.add(rule_id)

    if "endpoint" not in raw_rule or not isinstance(raw_rule["endpoint"], str) or not raw_rule["endpoint"].strip():
        raise ValidationError(f"Rule '{rule_id}' must have a non-empty string 'endpoint'.")
    endpoint = raw_rule["endpoint"].strip()

    rule_type = raw_rule.get("type")
    if not isinstance(rule_type, str) or rule_type not in SUPPORTED_RULE_TYPES:
        raise ValidationError(
            f"Rule '{rule_id}' has unsupported type '{rule_type}'. "
            f"Supported types: {', '.join(SUPPORTED_RULE_TYPES)}."
        )

    rule = dict(raw_rule)
    rule["id"] = rule_id
    rule["endpoint"] = endpoint

    if rule_type == "sla_breach":
        _validate_required_fields(rule, ("max_ms", "consecutive_days", "cooldown_days"), rule_id)
        _validate_non_negative_number(rule, "max_ms", rule_id)
        _validate_positive_int(rule, "consecutive_days", rule_id)
        if not _is_valid_int(rule["cooldown_days"]) or rule["cooldown_days"] < 0:
            raise ValidationError(
                f"Rule '{rule_id}' field 'cooldown_days' must be a non-negative integer."
            )
    elif rule_type == "pct_spike":
        _validate_required_fields(rule, ("window_days", "increase_pct", "min_baseline_ms"), rule_id)
        _validate_positive_int(rule, "window_days", rule_id)
        _validate_non_negative_number(rule, "increase_pct", rule_id)
        _validate_non_negative_number(rule, "min_baseline_ms", rule_id)
    elif rule_type == "error_budget_burn":
        _validate_required_fields(rule, ("window_days", "max_avg_error_rate"), rule_id)
        _validate_positive_int(rule, "window_days", rule_id)
        max_err = rule["max_avg_error_rate"]
        if not _is_valid_number(max_err) or max_err < 0 or max_err > 1:
            raise ValidationError(
                f"Rule '{rule_id}' field 'max_avg_error_rate' must be a finite number between 0 and 1."
            )
    elif rule_type == "p95_volatility":
        _validate_required_fields(rule, ("window_days", "max_range_ms"), rule_id)
        _validate_positive_int(rule, "window_days", rule_id)
        _validate_non_negative_number(rule, "max_range_ms", rule_id)

    return rule


def load_rules(json_file: str) -> list[dict[str, Any]]:
    """Load and validate monitoring rules from a JSON file."""
    try:
        with open(json_file, mode="r", encoding="utf-8-sig") as handle:
            data = json.load(handle, parse_constant=_reject_non_finite_constant)
    except ValidationError:
        raise
    except (FileNotFoundError, IsADirectoryError, PermissionError, OSError) as exc:
        raise ValidationError(
            f"Unable to read rules JSON '{json_file}': {exc}"
        ) from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValidationError(
            f"Invalid JSON syntax in '{json_file}': {exc}"
        ) from exc

    if not isinstance(data, list):
        raise ValidationError("Rules JSON top-level structure must be a list of rule objects.")

    seen_ids: set[str] = set()
    return [_validate_rule(raw_rule, idx, seen_ids) for idx, raw_rule in enumerate(data)]


def validate_inputs(
    telemetry: dict[str, list[dict[str, Any]]],
    rules: list[dict[str, Any]],
) -> list[str]:
    """Check cross-input consistency and return non-fatal warnings."""
    warnings: list[str] = []
    for rule in rules:
        if rule["endpoint"] not in telemetry:
            warnings.append(
                f"Warning: Rule '{rule['id']}' references endpoint '{rule['endpoint']}' "
                "which is absent from telemetry; skipping rule."
            )
    return warnings


def is_complete_window(records: list[dict[str, Any]]) -> bool:
    """Return True if records form a non-empty sequence of consecutive calendar days."""
    if not records:
        return False
    one_day = timedelta(days=1)
    return all(
        records[idx]["date"] - records[idx - 1]["date"] == one_day
        for idx in range(1, len(records))
    )


def _make_alert(alert_date: date, rule: dict[str, Any], message: str) -> dict[str, Any]:
    """Create an alert dictionary in the shared format."""
    return {
        "date": alert_date,
        "rule_id": rule["id"],
        "endpoint": rule["endpoint"],
        "type": rule["type"],
        "message": message,
    }


def check_sla_breach(records: list[dict[str, Any]], rule: dict[str, Any]) -> list[dict[str, Any]]:
    """Evaluate sla_breach rule on chronologically sorted records for one endpoint."""
    max_ms = _to_fraction(rule["max_ms"])
    consecutive_days = rule["consecutive_days"]
    cooldown_days = rule["cooldown_days"]
    message = f"sla_breach > {_format_number(rule['max_ms'])}ms ({consecutive_days}d)"

    alerts: list[dict[str, Any]] = []
    streak = 0
    prev_date: date | None = None
    prev_in_breach = False
    last_alert_date: date | None = None

    for record in records:
        current_date = record["date"]
        if prev_date is None or (current_date - prev_date).days != 1:
            # Missing calendar days break any ongoing consecutive-day streak.
            streak = 0
            prev_in_breach = False

        if _to_fraction(record["p95_ms"]) > max_ms:
            streak += 1
            currently_in_breach = streak >= consecutive_days
            if currently_in_breach and not prev_in_breach:
                cooldown_ok = (
                    last_alert_date is None
                    or (current_date - last_alert_date).days >= cooldown_days
                )
                if cooldown_ok:
                    alerts.append(_make_alert(current_date, rule, message))
                    last_alert_date = current_date
            # Mark breach episode active even if suppressed by cooldown so cooldown
            # expiry mid-breach does not fire a delayed alert without recovery.
            prev_in_breach = currently_in_breach
        else:
            streak = 0
            prev_in_breach = False

        prev_date = current_date

    return alerts


def check_pct_spike(records: list[dict[str, Any]], rule: dict[str, Any]) -> list[dict[str, Any]]:
    """Evaluate pct_spike rule against the trailing window excluding today."""
    window_days = rule["window_days"]
    increase_pct = _to_fraction(rule["increase_pct"])
    min_baseline_ms = _to_fraction(rule["min_baseline_ms"])
    multiplier = Fraction(1) + increase_pct / Fraction(100)
    message = f"pct_spike >= {_format_number(rule['increase_pct'])}% ({window_days}d)"

    alerts: list[dict[str, Any]] = []
    prev_condition = False

    for idx in range(len(records)):
        if idx < window_days:
            prev_condition = False
            continue

        # Require both the prior window and the transition into today to be consecutive.
        window_with_today = records[idx - window_days : idx + 1]
        if not is_complete_window(window_with_today):
            prev_condition = False
            continue

        prior_window = window_with_today[:-1]
        baseline = sum(_to_fraction(r["p95_ms"]) for r in prior_window) / window_days
        required_latency = baseline * multiplier
        today_p95 = _to_fraction(records[idx]["p95_ms"])

        condition = baseline >= min_baseline_ms and today_p95 >= required_latency
        if condition and not prev_condition:
            alerts.append(_make_alert(records[idx]["date"], rule, message))
        prev_condition = condition

    return alerts


def check_error_budget(records: list[dict[str, Any]], rule: dict[str, Any]) -> list[dict[str, Any]]:
    """Evaluate error_budget_burn rule across the trailing window including today."""
    window_days = rule["window_days"]
    max_avg_error_rate = _to_fraction(rule["max_avg_error_rate"])
    message = f"error_budget_burn > {_format_number(rule['max_avg_error_rate'])} ({window_days}d)"

    alerts: list[dict[str, Any]] = []
    prev_condition = False

    for idx in range(len(records)):
        if idx < window_days - 1:
            prev_condition = False
            continue

        window = records[idx - window_days + 1 : idx + 1]
        if not is_complete_window(window):
            prev_condition = False
            continue

        avg_error_rate = sum(_to_fraction(r["error_rate"]) for r in window) / window_days
        condition = avg_error_rate > max_avg_error_rate
        if condition and not prev_condition:
            alerts.append(_make_alert(records[idx]["date"], rule, message))
        prev_condition = condition

    return alerts


def check_volatility(records: list[dict[str, Any]], rule: dict[str, Any]) -> list[dict[str, Any]]:
    """Evaluate p95_volatility rule across the trailing window including today."""
    window_days = rule["window_days"]
    max_range_ms = _to_fraction(rule["max_range_ms"])
    message = f"p95_volatility > {_format_number(rule['max_range_ms'])}ms ({window_days}d)"

    alerts: list[dict[str, Any]] = []
    prev_condition = False

    for idx in range(len(records)):
        if idx < window_days - 1:
            prev_condition = False
            continue

        window = records[idx - window_days + 1 : idx + 1]
        if not is_complete_window(window):
            prev_condition = False
            continue

        p95_values = [_to_fraction(r["p95_ms"]) for r in window]
        latency_range = max(p95_values) - min(p95_values)
        condition = latency_range > max_range_ms
        if condition and not prev_condition:
            alerts.append(_make_alert(records[idx]["date"], rule, message))
        prev_condition = condition

    return alerts


RULE_EVALUATORS = {
    "sla_breach": check_sla_breach,
    "pct_spike": check_pct_spike,
    "error_budget_burn": check_error_budget,
    "p95_volatility": check_volatility,
}


def evaluate_rules(
    telemetry: dict[str, list[dict[str, Any]]],
    rules: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Evaluate all configured rules against telemetry grouped by endpoint."""
    alerts: list[dict[str, Any]] = []
    for rule in rules:
        records = telemetry.get(rule["endpoint"])
        if not records:
            continue
        evaluator = RULE_EVALUATORS[rule["type"]]
        alerts.extend(evaluator(records, rule))
    return alerts


def _rule_id_sort_key(rule_id: str) -> tuple[int, int, str]:
    """Order numeric string IDs numerically before non-numeric string IDs."""
    if rule_id.isascii() and rule_id.isdigit():
        return (0, int(rule_id), rule_id)
    return (1, 0, rule_id)


def sort_alerts(alerts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return alerts sorted by date ascending, then rule ID ascending."""
    return sorted(
        alerts,
        key=lambda alert: (alert["date"], _rule_id_sort_key(alert["rule_id"])),
    )


def format_alert(alert: dict[str, Any]) -> str:
    """Format a single alert dictionary into its output line."""
    return (
        f"{alert['date'].isoformat()} "
        f"{alert['rule_id']} "
        f"{alert['endpoint']} "
        f"{alert['message']}"
    )


def format_and_print_alerts(alerts: list[dict[str, Any]]) -> None:
    """Print one line per alert to standard output; print nothing when empty."""
    for alert in alerts:
        print(format_alert(alert))


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Evaluate SLA degradation rules on daily API latency and error telemetry."
    )
    parser.add_argument("telemetry_csv", help="Path to the daily telemetry CSV file.")
    parser.add_argument("rules_json", help="Path to the SLA rules JSON file.")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    try:
        telemetry = load_telemetry(args.telemetry_csv)
        rules = load_rules(args.rules_json)
    except ValidationError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    for warning in validate_inputs(telemetry, rules):
        print(warning, file=sys.stderr)

    alerts = evaluate_rules(telemetry, rules)
    sorted_alerts = sort_alerts(alerts)
    format_and_print_alerts(sorted_alerts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

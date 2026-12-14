import json
from pathlib import Path
import tempfile
import unittest

from alerts import ValidationError, load_rules, load_telemetry, validate_inputs


class TestValidation(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def write_csv(self, content: str, name: str = "telemetry.csv") -> str:
        path = self.root / name
        path.write_text(content, encoding="utf-8")
        return str(path)

    def write_json(self, content: str, name: str = "rules.json") -> str:
        path = self.root / name
        path.write_text(content, encoding="utf-8")
        return str(path)

    def test_missing_csv_file(self):
        with self.assertRaises(ValidationError):
            load_telemetry(str(self.root / "nonexistent.csv"))

    def test_missing_json_file(self):
        with self.assertRaises(ValidationError):
            load_rules(str(self.root / "nonexistent.json"))

    def test_invalid_csv_date(self):
        csv_path = self.write_csv(
            "date,endpoint,p95_ms,error_rate\n"
            "2026-13-01,/v1/payments,180,0.004\n"
        )
        with self.assertRaises(ValidationError):
            load_telemetry(csv_path)

    def test_non_padded_csv_date_rejected(self):
        csv_path = self.write_csv(
            "date,endpoint,p95_ms,error_rate\n"
            "2026-9-1,/v1/payments,180,0.004\n"
        )
        with self.assertRaises(ValidationError):
            load_telemetry(csv_path)

    def test_missing_csv_column(self):
        csv_path = self.write_csv(
            "date,endpoint,p95_ms\n"
            "2026-09-01,/v1/payments,180\n"
        )
        with self.assertRaises(ValidationError):
            load_telemetry(csv_path)

    def test_invalid_numeric_value_in_csv(self):
        csv_path = self.write_csv(
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/payments,fast,0.004\n"
        )
        with self.assertRaises(ValidationError):
            load_telemetry(csv_path)

    def test_nan_and_infinity_in_csv_rejected(self):
        for bad_val in ("NaN", "inf", "-Infinity"):
            csv_path = self.write_csv(
                "date,endpoint,p95_ms,error_rate\n"
                f"2026-09-01,/v1/payments,{bad_val},0.004\n"
            )
            with self.assertRaises(ValidationError):
                load_telemetry(csv_path)

    def test_negative_latency_rejected(self):
        csv_path = self.write_csv(
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/payments,-1,0.004\n"
        )
        with self.assertRaises(ValidationError):
            load_telemetry(csv_path)

    def test_error_rate_below_zero_rejected(self):
        csv_path = self.write_csv(
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/payments,180,-0.01\n"
        )
        with self.assertRaises(ValidationError):
            load_telemetry(csv_path)

    def test_error_rate_above_one_rejected(self):
        csv_path = self.write_csv(
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/payments,180,1.01\n"
        )
        with self.assertRaises(ValidationError):
            load_telemetry(csv_path)

    def test_duplicate_endpoint_date_rejected(self):
        csv_path = self.write_csv(
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/payments,180,0.004\n"
            "2026-09-01,/v1/payments,200,0.005\n"
        )
        with self.assertRaises(ValidationError):
            load_telemetry(csv_path)

    def test_empty_endpoint_in_csv_rejected(self):
        csv_path = self.write_csv(
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,   ,180,0.004\n"
        )
        with self.assertRaises(ValidationError):
            load_telemetry(csv_path)

    def test_empty_csv_file_rejected(self):
        csv_path = self.write_csv("")
        with self.assertRaises(ValidationError):
            load_telemetry(csv_path)

    def test_header_only_csv_returns_empty_telemetry(self):
        csv_path = self.write_csv("date,endpoint,p95_ms,error_rate\n")
        telemetry = load_telemetry(csv_path)
        self.assertEqual(telemetry, {})

    def test_invalid_json_syntax_rejected(self):
        json_path = self.write_json("[{bad json")
        with self.assertRaises(ValidationError):
            load_rules(json_path)

    def test_incorrect_top_level_json_structure_rejected(self):
        json_path = self.write_json('{"id": "1"}')
        with self.assertRaises(ValidationError):
            load_rules(json_path)

    def test_missing_rule_id_rejected(self):
        json_path = self.write_json(json.dumps([
            {"endpoint": "/v1/payments", "type": "sla_breach", "max_ms": 300, "consecutive_days": 2, "cooldown_days": 3}
        ]))
        with self.assertRaises(ValidationError):
            load_rules(json_path)

    def test_duplicate_rule_ids_rejected(self):
        json_path = self.write_json(json.dumps([
            {"id": "1", "endpoint": "/v1/payments", "type": "sla_breach", "max_ms": 300, "consecutive_days": 2, "cooldown_days": 3},
            {"id": "1", "endpoint": "/v1/orders", "type": "p95_volatility", "window_days": 4, "max_range_ms": 120},
        ]))
        with self.assertRaises(ValidationError):
            load_rules(json_path)

    def test_unknown_rule_type_rejected(self):
        json_path = self.write_json(json.dumps([
            {"id": "1", "endpoint": "/v1/payments", "type": "unknown_rule"}
        ]))
        with self.assertRaises(ValidationError):
            load_rules(json_path)

    def test_missing_rule_specific_parameters_rejected(self):
        json_path = self.write_json(json.dumps([
            {"id": "1", "endpoint": "/v1/payments", "type": "sla_breach", "max_ms": 300}
        ]))
        with self.assertRaises(ValidationError):
            load_rules(json_path)

    def test_negative_or_zero_window_sizes_rejected(self):
        for bad_window in (0, -3):
            json_path = self.write_json(json.dumps([
                {"id": "2", "endpoint": "/v1/orders", "type": "pct_spike", "window_days": bad_window, "increase_pct": 25, "min_baseline_ms": 200}
            ]))
            with self.assertRaises(ValidationError):
                load_rules(json_path)

    def test_invalid_threshold_types_and_booleans_rejected(self):
        bad_rules = [
            {"id": "1", "endpoint": "/v1/payments", "type": "sla_breach", "max_ms": "300", "consecutive_days": 2, "cooldown_days": 3},
            {"id": "1", "endpoint": "/v1/payments", "type": "sla_breach", "max_ms": True, "consecutive_days": 2, "cooldown_days": 3},
            {"id": "1", "endpoint": "/v1/payments", "type": "sla_breach", "max_ms": 300, "consecutive_days": True, "cooldown_days": 3},
            {"id": "3", "endpoint": "/v1/payments", "type": "error_budget_burn", "window_days": 5, "max_avg_error_rate": 1.5},
        ]
        for rule in bad_rules:
            json_path = self.write_json(json.dumps([rule]))
            with self.assertRaises(ValidationError):
                load_rules(json_path)

    def test_nan_and_infinity_in_json_rejected(self):
        for bad_literal in ("NaN", "Infinity", "-Infinity"):
            json_path = self.write_json(
                f'[{{"id": "1", "endpoint": "/v1/payments", "type": "sla_breach", "max_ms": {bad_literal}, "consecutive_days": 2, "cooldown_days": 3}}]'
            )
            with self.assertRaises(ValidationError):
                load_rules(json_path)

    def test_rule_endpoint_absent_from_telemetry_produces_warning_not_error(self):
        csv_path = self.write_csv(
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/payments,180,0.004\n"
        )
        json_path = self.write_json(json.dumps([
            {"id": "1", "endpoint": "/v1/missing", "type": "sla_breach", "max_ms": 300, "consecutive_days": 2, "cooldown_days": 3}
        ]))
        telemetry = load_telemetry(csv_path)
        rules = load_rules(json_path)
        warnings = validate_inputs(telemetry, rules)
        self.assertEqual(len(warnings), 1)
        self.assertIn("/v1/missing", warnings[0])


if __name__ == "__main__":
    unittest.main()

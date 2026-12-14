import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = PROJECT_ROOT / "alerts.py"


class TestApplicationIntegration(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def run_cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(SCRIPT_PATH), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def write_files(self, csv_text: str, rules_obj) -> tuple[str, str]:
        csv_path = self.root / "telemetry.csv"
        rules_path = self.root / "rules.json"
        csv_path.write_text(csv_text, encoding="utf-8")
        rules_path.write_text(json.dumps(rules_obj), encoding="utf-8")
        return str(csv_path), str(rules_path)

    def test_unsorted_dates_multiple_endpoints_multiple_rules_and_ordering(self):
        # Deliberately out of order dates and rule IDs "10", "2", "alpha" on the same date
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-10-03,/v1/checkout,450,0.03\n"
            "2026-10-01,/v1/checkout,200,0.01\n"
            "2026-10-02,/v1/auth,150,0.005\n"
            "2026-10-02,/v1/checkout,420,0.035\n"
            "2026-10-01,/v1/auth,100,0.005\n"
            "2026-10-03,/v1/auth,260,0.005\n"
        )
        rules = [
            {"id": "10", "endpoint": "/v1/checkout", "type": "sla_breach", "max_ms": 400, "consecutive_days": 2, "cooldown_days": 3},
            {"id": "2", "endpoint": "/v1/checkout", "type": "error_budget_burn", "window_days": 2, "max_avg_error_rate": 0.02},
            {"id": "alpha", "endpoint": "/v1/checkout", "type": "p95_volatility", "window_days": 2, "max_range_ms": 100},
            {"id": "3", "endpoint": "/v1/auth", "type": "pct_spike", "window_days": 2, "increase_pct": 50, "min_baseline_ms": 100},
        ]
        csv_path, rules_path = self.write_files(csv_text, rules)
        proc = self.run_cli(csv_path, rules_path)

        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertEqual(proc.stderr, "")
        # On 2026-10-02: id "2" (error_budget_burn) and "alpha" (volatility: 420-200=220>100)
        # Numeric ID "2" sorts before non-numeric "alpha"
        # On 2026-10-03: id "3" (auth pct_spike: baseline 125, +50%=187.5 <= 260) and "10" (checkout sla_breach)
        # Numeric ID "3" sorts before numeric ID "10"
        expected_lines = [
            "2026-10-02 2 /v1/checkout error_budget_burn > 0.02 (2d)",
            "2026-10-02 alpha /v1/checkout p95_volatility > 100ms (2d)",
            "2026-10-03 3 /v1/auth pct_spike >= 50% (2d)",
            "2026-10-03 10 /v1/checkout sla_breach > 400ms (2d)",
        ]
        self.assertEqual(proc.stdout.splitlines(), expected_lines)

    def test_no_alerts_prints_nothing_to_stdout(self):
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-11-01,/v1/health,50,0.001\n"
            "2026-11-02,/v1/health,55,0.001\n"
        )
        rules = [
            {"id": "1", "endpoint": "/v1/health", "type": "sla_breach", "max_ms": 100, "consecutive_days": 2, "cooldown_days": 1},
        ]
        csv_path, rules_path = self.write_files(csv_text, rules)
        proc = self.run_cli(csv_path, rules_path)

        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(proc.stderr, "")

    def test_missing_endpoint_logs_warning_to_stderr_and_exits_zero(self):
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-11-01,/v1/health,50,0.001\n"
        )
        rules = [
            {"id": "1", "endpoint": "/v1/unknown", "type": "sla_breach", "max_ms": 100, "consecutive_days": 2, "cooldown_days": 1},
        ]
        csv_path, rules_path = self.write_files(csv_text, rules)
        proc = self.run_cli(csv_path, rules_path)

        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        self.assertIn("/v1/unknown", proc.stderr)

    def test_cli_wrong_argument_count_exits_nonzero(self):
        proc = self.run_cli("only_one_arg.csv")
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        self.assertNotEqual(proc.stderr, "")

    def test_invalid_input_prints_clear_error_and_exits_nonzero(self):
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-11-01,/v1/health,-5,0.001\n"
        )
        rules = [
            {"id": "1", "endpoint": "/v1/health", "type": "sla_breach", "max_ms": 100, "consecutive_days": 2, "cooldown_days": 1},
        ]
        csv_path, rules_path = self.write_files(csv_text, rules)
        proc = self.run_cli(csv_path, rules_path)

        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        self.assertIn("p95_ms", proc.stderr)

    def test_completely_different_valid_configuration(self):
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-01-10,/api/search,120,0.005\n"
            "2026-01-11,/api/search,130,0.005\n"
            "2026-01-12,/api/search,140,0.005\n"
            "2026-01-13,/api/search,260,0.025\n"
            "2026-01-14,/api/search,270,0.030\n"
        )
        rules = [
            {"id": "101", "endpoint": "/api/search", "type": "sla_breach", "max_ms": 250, "consecutive_days": 2, "cooldown_days": 5},
            {"id": "102", "endpoint": "/api/search", "type": "pct_spike", "window_days": 3, "increase_pct": 100, "min_baseline_ms": 120},
            {"id": "103", "endpoint": "/api/search", "type": "error_budget_burn", "window_days": 2, "max_avg_error_rate": 0.02},
            {"id": "104", "endpoint": "/api/search", "type": "p95_volatility", "window_days": 3, "max_range_ms": 125},
        ]
        csv_path, rules_path = self.write_files(csv_text, rules)
        proc = self.run_cli(csv_path, rules_path)

        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        expected = [
            "2026-01-13 102 /api/search pct_spike >= 100% (3d)",
            "2026-01-13 104 /api/search p95_volatility > 125ms (3d)",
            "2026-01-14 101 /api/search sla_breach > 250ms (2d)",
            "2026-01-14 103 /api/search error_budget_burn > 0.02 (2d)",
        ]
        self.assertEqual(proc.stdout.splitlines(), expected)

    def test_csv_whitespace_reverse_dates_extra_endpoint_and_numeric_id_tiebreak(self):
        # Reverse-chronological rows, whitespace around commas, endpoint with no rules (/v1/metrics),
        # and rules "1", "2", "10" all firing on 2026-09-02
        csv_text = (
            " date , endpoint , p95_ms , error_rate \n"
            " 2026-09-02 , /v1/metrics , 999 , 0.9 \n"
            " 2026-09-02 , /v1/orders , 260 , 0.01 \n"
            " 2026-09-02 , /v1/payments , 320 , 0.03 \n"
            " 2026-09-01 , /v1/orders , 120 , 0.01 \n"
            " 2026-09-01 , /v1/payments , 310 , 0.03 \n"
        )
        rules = [
            {"id": "10", "endpoint": "/v1/orders", "type": "p95_volatility", "window_days": 2, "max_range_ms": 100},
            {"id": "2", "endpoint": "/v1/payments", "type": "error_budget_burn", "window_days": 2, "max_avg_error_rate": 0.02},
            {"id": "1", "endpoint": "/v1/payments", "type": "sla_breach", "max_ms": 300, "consecutive_days": 2, "cooldown_days": 3},
        ]
        csv_path, rules_path = self.write_files(csv_text, rules)
        proc = self.run_cli(csv_path, rules_path)

        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertEqual(proc.stderr, "")
        expected = [
            "2026-09-02 1 /v1/payments sla_breach > 300ms (2d)",
            "2026-09-02 2 /v1/payments error_budget_burn > 0.02 (2d)",
            "2026-09-02 10 /v1/orders p95_volatility > 100ms (2d)",
        ]
        self.assertEqual(proc.stdout.splitlines(), expected)


if __name__ == "__main__":
    unittest.main()

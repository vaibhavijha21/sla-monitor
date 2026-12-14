from datetime import date
import unittest

from alerts import check_error_budget


def make_records(entries):
    return [
        {"date": date(2026, 9, day), "p95_ms": 100, "error_rate": err}
        for day, err in entries
    ]


def make_rule(rule_id="3", endpoint="/v1/payments", window_days=4, max_avg_error_rate=0.015):
    return {
        "id": rule_id,
        "endpoint": endpoint,
        "type": "error_budget_burn",
        "window_days": window_days,
        "max_avg_error_rate": max_avg_error_rate,
    }


class TestErrorBudgetBurn(unittest.TestCase):
    def test_insufficient_window_no_alert(self):
        records = make_records([(1, 0.05), (2, 0.05), (3, 0.05)])
        alerts = check_error_budget(records, make_rule(window_days=4))
        self.assertEqual(alerts, [])

    def test_average_below_threshold_no_alert(self):
        records = make_records([(1, 0.010), (2, 0.012), (3, 0.014), (4, 0.014)])
        alerts = check_error_budget(records, make_rule(window_days=4, max_avg_error_rate=0.015))
        self.assertEqual(alerts, [])

    def test_average_exactly_equal_to_threshold_no_alert(self):
        # Exact 0.015 boundary and [0.1, 0.2] whose float avg is 0.15000000000000002
        records_015 = make_records([(1, 0.010), (2, 0.020), (3, 0.015), (4, 0.015)])
        self.assertEqual(check_error_budget(records_015, make_rule(window_days=4, max_avg_error_rate=0.015)), [])

        records_float_edge = make_records([(1, 0.1), (2, 0.2)])
        self.assertEqual(check_error_budget(records_float_edge, make_rule(window_days=2, max_avg_error_rate=0.15)), [])

    def test_average_above_threshold_alerts(self):
        records = make_records([(1, 0.010), (2, 0.015), (3, 0.015), (4, 0.021)])
        alerts = check_error_budget(records, make_rule(window_days=4, max_avg_error_rate=0.015))
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["date"], date(2026, 9, 4))
        self.assertEqual(alerts[0]["message"], "error_budget_burn > 0.015 (4d)")

    def test_condition_remains_true_fires_only_once(self):
        records = make_records([(1, 0.02), (2, 0.02), (3, 0.02), (4, 0.03), (5, 0.04)])
        alerts = check_error_budget(records, make_rule(window_days=3, max_avg_error_rate=0.015))
        self.assertEqual([a["date"] for a in alerts], [date(2026, 9, 3)])

    def test_average_falls_below_then_crosses_above_fires_new_alert(self):
        records = make_records([
            (1, 0.02),
            (2, 0.02),  # avg=0.02 > 0.015 -> alert 1
            (3, 0.00),  # avg=0.01 <= 0.015 -> resets
            (4, 0.02),  # avg=0.01 <= 0.015
            (5, 0.02),  # avg=0.02 > 0.015 -> alert 2
        ])
        alerts = check_error_budget(records, make_rule(window_days=2, max_avg_error_rate=0.015))
        self.assertEqual([a["date"] for a in alerts], [date(2026, 9, 2), date(2026, 9, 5)])

    def test_todays_error_rate_included_in_calculation(self):
        records = make_records([(1, 0.01), (2, 0.01), (3, 0.03)])
        # Average of [0.01, 0.01, 0.03] is 0.01667 > 0.015 only because today is included
        alerts = check_error_budget(records, make_rule(window_days=3, max_avg_error_rate=0.015))
        self.assertEqual([a["date"] for a in alerts], [date(2026, 9, 3)])

    def test_missing_dates_invalidate_window_and_reset_state(self):
        records = make_records([
            (1, 0.02),
            (2, 0.02),  # valid [1,2] -> alert 1
            # Sep 3 missing
            (4, 0.02),  # [2,4] has gap -> invalid, resets state
            (5, 0.02),  # valid [4,5] -> alert 2
        ])
        alerts = check_error_budget(records, make_rule(window_days=2, max_avg_error_rate=0.015))
        self.assertEqual([a["date"] for a in alerts], [date(2026, 9, 2), date(2026, 9, 5)])


if __name__ == "__main__":
    unittest.main()

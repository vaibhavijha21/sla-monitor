from datetime import date
import unittest

from alerts import check_volatility


def make_records(entries):
    return [
        {"date": date(2026, 9, day), "p95_ms": p95, "error_rate": 0.0}
        for day, p95 in entries
    ]


def make_rule(rule_id="4", endpoint="/v1/orders", window_days=4, max_range_ms=120):
    return {
        "id": rule_id,
        "endpoint": endpoint,
        "type": "p95_volatility",
        "window_days": window_days,
        "max_range_ms": max_range_ms,
    }


class TestP95Volatility(unittest.TestCase):
    def test_insufficient_window_no_alert(self):
        records = make_records([(1, 100), (2, 300), (3, 100)])
        alerts = check_volatility(records, make_rule(window_days=4, max_range_ms=120))
        self.assertEqual(alerts, [])

    def test_range_below_threshold_no_alert(self):
        records = make_records([(1, 100), (2, 150), (3, 180), (4, 210)])
        alerts = check_volatility(records, make_rule(window_days=4, max_range_ms=120))
        self.assertEqual(alerts, [])

    def test_range_exactly_equal_to_threshold_no_alert(self):
        records = make_records([(1, 100), (2, 150), (3, 220), (4, 180)])
        alerts = check_volatility(records, make_rule(window_days=4, max_range_ms=120))
        self.assertEqual(alerts, [])

    def test_range_exactly_equal_decimal_avoids_float_bug(self):
        # 0.4 - 0.1 in binary float is 0.30000000000000004 > 0.3
        records = make_records([(1, 0.1), (2, 0.4)])
        alerts = check_volatility(records, make_rule(window_days=2, max_range_ms=0.3))
        self.assertEqual(alerts, [])

    def test_range_above_threshold_alerts(self):
        records = make_records([(1, 100), (2, 150), (3, 180), (4, 221)])
        alerts = check_volatility(records, make_rule(window_days=4, max_range_ms=120))
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["date"], date(2026, 9, 4))
        self.assertEqual(alerts[0]["message"], "p95_volatility > 120ms (4d)")

    def test_condition_remains_true_no_repeated_alerts(self):
        records = make_records([(1, 100), (2, 250), (3, 240), (4, 230), (5, 220)])
        alerts = check_volatility(records, make_rule(window_days=3, max_range_ms=120))
        self.assertEqual([a["date"] for a in alerts], [date(2026, 9, 3)])

    def test_range_becomes_acceptable_then_exceeds_fires_new_alert(self):
        records = make_records([
            (1, 100),
            (2, 230),  # range 130 > 120 -> alert 1
            (3, 220),  # range [2,3] = 10 <= 120 -> resets
            (4, 90),   # range [3,4] = 130 > 120 -> alert 2
        ])
        alerts = check_volatility(records, make_rule(window_days=2, max_range_ms=120))
        self.assertEqual([a["date"] for a in alerts], [date(2026, 9, 2), date(2026, 9, 4)])

    def test_todays_measurement_included_in_window(self):
        records = make_records([(1, 100), (2, 100), (3, 100), (4, 225)])
        alerts = check_volatility(records, make_rule(window_days=4, max_range_ms=120))
        self.assertEqual([a["date"] for a in alerts], [date(2026, 9, 4)])

    def test_missing_dates_invalidate_window_and_reset_state(self):
        records = make_records([
            (1, 100),
            (2, 230),  # valid [1,2] -> alert 1
            # Sep 3 missing
            (4, 100),  # [2,4] gap -> invalid, resets state
            (5, 250),  # valid [4,5] -> alert 2
        ])
        alerts = check_volatility(records, make_rule(window_days=2, max_range_ms=120))
        self.assertEqual([a["date"] for a in alerts], [date(2026, 9, 2), date(2026, 9, 5)])


if __name__ == "__main__":
    unittest.main()

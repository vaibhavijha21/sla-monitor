from datetime import date
import unittest

from alerts import check_pct_spike


def make_records(entries):
    return [
        {"date": date(2026, 9, day), "p95_ms": p95, "error_rate": 0.0}
        for day, p95 in entries
    ]


def make_rule(rule_id="2", endpoint="/v1/orders", window_days=5, increase_pct=25, min_baseline_ms=200):
    return {
        "id": rule_id,
        "endpoint": endpoint,
        "type": "pct_spike",
        "window_days": window_days,
        "increase_pct": increase_pct,
        "min_baseline_ms": min_baseline_ms,
    }


class TestPctSpike(unittest.TestCase):
    def test_insufficient_previous_records_no_alert(self):
        records = make_records([(1, 200), (2, 200), (3, 200), (4, 200), (5, 10000)])
        alerts = check_pct_spike(records, make_rule(window_days=5))
        self.assertEqual(alerts, [])

    def test_baseline_below_min_baseline_ms_no_alert(self):
        # Mean of previous 5 days is 199.9 < 200, today spikes to 500
        records = make_records([(1, 199.9), (2, 199.9), (3, 199.9), (4, 199.9), (5, 199.9), (6, 500)])
        alerts = check_pct_spike(records, make_rule(window_days=5, min_baseline_ms=200))
        self.assertEqual(alerts, [])

    def test_current_p95_below_required_increase_no_alert(self):
        # Baseline 200, +25% => 250 required; 249 must not trigger
        records = make_records([(1, 200), (2, 200), (3, 200), (4, 200), (5, 200), (6, 249)])
        alerts = check_pct_spike(records, make_rule(window_days=5, increase_pct=25))
        self.assertEqual(alerts, [])

    def test_current_p95_exactly_at_required_percentage_alerts(self):
        records = make_records([(1, 200), (2, 200), (3, 200), (4, 200), (5, 200), (6, 250)])
        alerts = check_pct_spike(records, make_rule(window_days=5, increase_pct=25))
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["date"], date(2026, 9, 6))
        self.assertEqual(alerts[0]["message"], "pct_spike >= 25% (5d)")

    def test_exact_boundary_avoids_float_rounding_bug(self):
        # 300 * (1 + 10/100) in binary float is 330.00000000000006 > 330
        records = make_records([(1, 300), (2, 300), (3, 300), (4, 330)])
        alerts = check_pct_spike(records, make_rule(window_days=3, increase_pct=10, min_baseline_ms=200))
        self.assertEqual([a["date"] for a in alerts], [date(2026, 9, 4)])

    def test_current_p95_above_required_percentage_alerts(self):
        records = make_records([(1, 200), (2, 200), (3, 200), (4, 200), (5, 200), (6, 260)])
        alerts = check_pct_spike(records, make_rule(window_days=5, increase_pct=25))
        self.assertEqual([a["date"] for a in alerts], [date(2026, 9, 6)])

    def test_continuous_spike_fires_only_once(self):
        # Day 4: baseline(1..3)=200, today=260 (>=250) -> fires
        # Day 5: baseline(2..4)=220, required=275, today=300 (>=275) -> still true, no repeat
        records = make_records([(1, 200), (2, 200), (3, 200), (4, 260), (5, 300)])
        alerts = check_pct_spike(records, make_rule(window_days=3, increase_pct=25))
        self.assertEqual([a["date"] for a in alerts], [date(2026, 9, 4)])

    def test_condition_becomes_false_and_later_true_fires_again(self):
        # Day 3: baseline(1..2)=200, today=250 -> fires
        # Day 4: baseline(2..3)=225, required=281.25, today=200 -> false
        # Day 5: baseline(3..4)=225, required=281.25, today=200 -> false
        # Day 6: baseline(4..5)=200, required=250, today=260 -> fires again
        records = make_records([(1, 200), (2, 200), (3, 250), (4, 200), (5, 200), (6, 260)])
        alerts = check_pct_spike(records, make_rule(window_days=2, increase_pct=25))
        self.assertEqual([a["date"] for a in alerts], [date(2026, 9, 3), date(2026, 9, 6)])

    def test_todays_p95_not_included_in_baseline(self):
        # Previous 3 days average 100 (< min_baseline_ms 200).
        # If today's 1000 were included, mean would be (300+1000)/4 = 325 >= 200.
        records = make_records([(1, 100), (2, 100), (3, 100), (4, 1000)])
        alerts = check_pct_spike(records, make_rule(window_days=3, increase_pct=25, min_baseline_ms=200))
        self.assertEqual(alerts, [])

    def test_missing_dates_invalidate_window_and_reset_state(self):
        # Day 3 fires on [1, 2] -> 3
        # Day 4 missing!
        # Day 5 has [2, 3] before it, but Day 4 is missing so invalid; resets state
        # Day 6 has [3, 5] -> Day 4 missing so invalid
        # Day 7 has [5, 6] -> valid consecutive window; fires even though Day 3 had fired
        records = make_records([
            (1, 200),
            (2, 200),
            (3, 250),  # fires
            # Sep 4 missing
            (5, 200),
            (6, 200),
            (7, 260),  # fires after gap
        ])
        alerts = check_pct_spike(records, make_rule(window_days=2, increase_pct=25))
        self.assertEqual([a["date"] for a in alerts], [date(2026, 9, 3), date(2026, 9, 7)])

    def test_baseline_exactly_equal_to_min_baseline_ms_is_valid(self):
        records = make_records([(1, 200), (2, 200), (3, 250)])
        alerts = check_pct_spike(records, make_rule(window_days=2, increase_pct=25, min_baseline_ms=200))
        self.assertEqual([a["date"] for a in alerts], [date(2026, 9, 3)])


if __name__ == "__main__":
    unittest.main()

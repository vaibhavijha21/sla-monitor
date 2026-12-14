from datetime import date
import unittest

from alerts import check_sla_breach


def make_records(entries):
    """Build sorted telemetry records from (day_of_month, p95_ms) tuples."""
    return [
        {"date": date(2026, 9, day), "p95_ms": p95, "error_rate": 0.0}
        for day, p95 in entries
    ]


def make_rule(rule_id="1", endpoint="/v1/payments", max_ms=300, consecutive_days=2, cooldown_days=3):
    return {
        "id": rule_id,
        "endpoint": endpoint,
        "type": "sla_breach",
        "max_ms": max_ms,
        "consecutive_days": consecutive_days,
        "cooldown_days": cooldown_days,
    }


class TestSlaBreach(unittest.TestCase):
    def test_all_below_threshold_no_alert(self):
        records = make_records([(1, 100), (2, 200), (3, 299)])
        alerts = check_sla_breach(records, make_rule())
        self.assertEqual(alerts, [])

    def test_one_breach_day_when_two_required_no_alert(self):
        records = make_records([(1, 180), (2, 310), (3, 250)])
        alerts = check_sla_breach(records, make_rule(consecutive_days=2))
        self.assertEqual(alerts, [])

    def test_exact_consecutive_breach_days_fires_once(self):
        records = make_records([(1, 180), (2, 310), (3, 325)])
        alerts = check_sla_breach(records, make_rule())
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["date"], date(2026, 9, 3))
        self.assertEqual(alerts[0]["rule_id"], "1")
        self.assertEqual(alerts[0]["message"], "sla_breach > 300ms (2d)")

    def test_three_or_more_continuous_breach_days_fires_only_once(self):
        records = make_records([(1, 180), (2, 310), (3, 325), (4, 340), (5, 360)])
        alerts = check_sla_breach(records, make_rule())
        self.assertEqual([a["date"] for a in alerts], [date(2026, 9, 3)])

    def test_recovery_followed_by_new_breach_fires_after_cooldown(self):
        records = make_records([
            (1, 180),
            (2, 310),
            (3, 325),  # alert 1
            (4, 340),
            (5, 250),  # recovery
            (6, 320),
            (7, 330),  # 7 - 3 = 4 >= 3 -> alert 2
        ])
        alerts = check_sla_breach(records, make_rule(cooldown_days=3))
        self.assertEqual([a["date"] for a in alerts], [date(2026, 9, 3), date(2026, 9, 7)])

    def test_missing_calendar_date_resets_streak(self):
        records = make_records([
            (1, 310),
            # Sep 2 missing
            (3, 320),
            (4, 330),
        ])
        alerts = check_sla_breach(records, make_rule(consecutive_days=2))
        self.assertEqual([a["date"] for a in alerts], [date(2026, 9, 4)])

    def test_p95_exactly_equal_to_max_ms_is_not_breach(self):
        records = make_records([(1, 300), (2, 300), (3, 300)])
        alerts = check_sla_breach(records, make_rule(max_ms=300, consecutive_days=2))
        self.assertEqual(alerts, [])

    def test_cooldown_not_elapsed_suppresses_new_episode(self):
        records = make_records([
            (1, 310),
            (2, 320),  # alert 1 on Sep 2
            (3, 200),  # recovery
            (4, 310),
            (5, 320),  # 5 - 2 = 3 < 4 -> suppressed
        ])
        alerts = check_sla_breach(records, make_rule(cooldown_days=4))
        self.assertEqual([a["date"] for a in alerts], [date(2026, 9, 2)])

    def test_cooldown_just_elapsed_allows_new_episode(self):
        records = make_records([
            (1, 310),
            (2, 320),  # alert 1 on Sep 2
            (3, 200),  # recovery
            (4, 310),
            (5, 320),  # 5 - 2 = 3 == cooldown_days -> fires
        ])
        alerts = check_sla_breach(records, make_rule(cooldown_days=3))
        self.assertEqual([a["date"] for a in alerts], [date(2026, 9, 2), date(2026, 9, 5)])

    def test_cooldown_expiration_during_ongoing_breach_does_not_trigger_delayed_alert(self):
        records = make_records([
            (1, 310),
            (2, 320),  # alert 1 on Sep 2
            (3, 200),  # recovery
            (4, 310),
            (5, 320),  # 5 - 2 = 3 < 5 -> suppressed
            (6, 330),  # ongoing breach
            (7, 340),  # 7 - 2 = 5 == cooldown_days, but still ongoing -> must NOT fire
            (8, 350),
        ])
        alerts = check_sla_breach(records, make_rule(cooldown_days=5))
        self.assertEqual([a["date"] for a in alerts], [date(2026, 9, 2)])

    def test_different_rule_ids_maintain_independent_cooldown_state(self):
        records = make_records([
            (1, 310),
            (2, 320),
            (3, 200),
            (4, 310),
            (5, 320),
        ])
        rule_a = make_rule(rule_id="1", cooldown_days=10)
        rule_b = make_rule(rule_id="2", cooldown_days=3)

        alerts_a = check_sla_breach(records, rule_a)
        alerts_b = check_sla_breach(records, rule_b)

        self.assertEqual([a["date"] for a in alerts_a], [date(2026, 9, 2)])
        self.assertEqual([a["date"] for a in alerts_b], [date(2026, 9, 2), date(2026, 9, 5)])

    def test_quick_relapse_cooldown_boundary_case_b(self):
        # Fires on Day 2 (cooldown=3), recovers Day 3, breaches Days 4 & 5 (5 - 2 = 3 >= 3 -> allowed)
        records = make_records([
            (1, 310),
            (2, 320),  # alert 1 on Sep 2
            (3, 300),  # recovery (p95_ms == max_ms)
            (4, 310),
            (5, 320),  # 5 - 2 = 3
        ])
        allowed = check_sla_breach(records, make_rule(consecutive_days=2, cooldown_days=3))
        blocked = check_sla_breach(records, make_rule(consecutive_days=2, cooldown_days=4))
        self.assertEqual([a["date"] for a in allowed], [date(2026, 9, 2), date(2026, 9, 5)])
        self.assertEqual([a["date"] for a in blocked], [date(2026, 9, 2)])

    def test_consecutive_days_one_with_cooldown(self):
        records = make_records([
            (1, 310),  # alert 1
            (2, 320),  # ongoing -> no alert
            (3, 200),  # recovery
            (4, 310),  # 4 - 1 = 3 >= 2 -> alert 2
        ])
        alerts = check_sla_breach(records, make_rule(consecutive_days=1, cooldown_days=2))
        self.assertEqual([a["date"] for a in alerts], [date(2026, 9, 1), date(2026, 9, 4)])


if __name__ == "__main__":
    unittest.main()

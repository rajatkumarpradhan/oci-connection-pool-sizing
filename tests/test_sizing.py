import unittest
from pathlib import Path

from poolsize.inventory import Application, Database, Inventory, load_inventory
from poolsize.sizing import TARGET_UTILIZATION, analyse, rightsize

HERE = Path(__file__).resolve().parent.parent


def inventory(max_sessions=1000, reserved=100, idle=300, apps=None):
    database = Database("orders-db", max_sessions, reserved, idle)
    if apps is None:
        apps = [Application("checkout-api", "orders-db", 4, 25, 5, 120, 10)]
    return Inventory((database,), tuple(apps))


def app(name="checkout-api", database="orders-db", instances=4, max_pool=25, min_pool=5,
        idle=120, checkout=10):
    return Application(name, database, instances, max_pool, min_pool, idle, checkout)


def codes(sizing):
    return sorted({finding.code for finding in sizing.findings})


class DemandTests(unittest.TestCase):
    def test_demand_sums_every_pool_on_the_database(self):
        sizing = analyse(inventory(apps=[app(instances=4, max_pool=25), app(name="b", instances=2, max_pool=10)]))
        self.assertEqual(sizing.reports[0].demand, 120)

    def test_utilization_is_demand_over_usable_sessions(self):
        sizing = analyse(inventory(max_sessions=1000, reserved=100, apps=[app(instances=4, max_pool=25)]))
        self.assertAlmostEqual(sizing.reports[0].utilization, 100 / 900)

    def test_headroom_is_negative_when_over_committed(self):
        sizing = analyse(inventory(max_sessions=200, reserved=20, apps=[app(instances=4, max_pool=50)]))
        self.assertEqual(sizing.reports[0].headroom, -20)

    def test_over_committed_lists_the_database(self):
        sizing = analyse(inventory(max_sessions=200, reserved=20, apps=[app(instances=4, max_pool=50)]))
        self.assertEqual([report.database.name for report in sizing.over_committed], ["orders-db"])

    def test_a_database_with_no_applications_has_no_demand(self):
        sizing = analyse(inventory(apps=[app(database="elsewhere")]))
        self.assertEqual(sizing.reports[0].demand, 0)
        self.assertEqual(sizing.reports[0].utilization, 0.0)

    def test_total_demand_adds_up_across_databases(self):
        both = Inventory(
            (Database("a", 100, 0, 0), Database("b", 100, 0, 0)),
            (app(name="x", database="a", instances=2, max_pool=5), app(name="y", database="b", instances=2, max_pool=5)),
        )
        self.assertEqual(analyse(both).total_demand, 20)


class RuleTests(unittest.TestCase):
    def test_a_fitting_inventory_has_no_findings(self):
        sizing = analyse(inventory(max_sessions=4000, apps=[app(instances=2, max_pool=10)]))
        self.assertEqual(sizing.findings, ())
        self.assertEqual(sizing.counts, {"low": 0, "medium": 0, "high": 0})

    def test_over_commitment_is_a_high_finding(self):
        sizing = analyse(inventory(max_sessions=200, reserved=20, apps=[app(instances=4, max_pool=50)]))
        self.assertIn("CPS001", codes(sizing))
        self.assertEqual([item.severity for item in sizing.findings if item.code == "CPS001"], ["high"])

    def test_high_utilization_under_the_limit_is_a_medium_finding(self):
        sizing = analyse(inventory(max_sessions=1000, reserved=100, apps=[app(instances=4, max_pool=200)]))
        self.assertIn("CPS005", codes(sizing))

    def test_an_over_committed_database_does_not_also_report_utilization(self):
        sizing = analyse(inventory(max_sessions=200, reserved=20, apps=[app(instances=4, max_pool=50)]))
        self.assertNotIn("CPS005", codes(sizing))

    def test_an_orphan_application_is_a_high_finding(self):
        sizing = analyse(inventory(apps=[app(database="crm-db")]))
        self.assertIn("CPS002", codes(sizing))
        self.assertEqual([item.subject for item in sizing.findings if item.code == "CPS002"], ["checkout-api"])

    def test_an_orphan_application_is_listed(self):
        sizing = analyse(inventory(apps=[app(database="crm-db")]))
        self.assertEqual([item.name for item in sizing.orphans], ["checkout-api"])

    def test_a_pool_that_outlives_the_database_idle_timeout_is_flagged(self):
        sizing = analyse(inventory(idle=300, apps=[app(idle=600)]))
        self.assertIn("CPS003", codes(sizing))

    def test_a_pool_at_exactly_the_database_idle_timeout_is_flagged(self):
        sizing = analyse(inventory(idle=300, apps=[app(idle=300)]))
        self.assertIn("CPS003", codes(sizing))

    def test_a_database_without_an_idle_timeout_never_flags_one(self):
        sizing = analyse(inventory(idle=0, apps=[app(idle=600)]))
        self.assertNotIn("CPS003", codes(sizing))

    def test_a_short_pool_idle_timeout_is_fine(self):
        sizing = analyse(inventory(idle=300, apps=[app(idle=60)]))
        self.assertNotIn("CPS003", codes(sizing))

    def test_a_checkout_timeout_of_zero_is_a_medium_finding(self):
        sizing = analyse(inventory(apps=[app(checkout=0)]))
        self.assertIn("CPS004", codes(sizing))

    def test_a_checkout_timeout_above_thirty_seconds_is_flagged(self):
        sizing = analyse(inventory(apps=[app(checkout=31)]))
        self.assertIn("CPS004", codes(sizing))

    def test_a_checkout_timeout_of_exactly_thirty_seconds_is_fine(self):
        sizing = analyse(inventory(apps=[app(checkout=30)]))
        self.assertNotIn("CPS004", codes(sizing))

    def test_a_pool_that_starts_empty_is_a_low_finding(self):
        sizing = analyse(inventory(apps=[app(min_pool=0, max_pool=25)]))
        self.assertIn("CPS006", codes(sizing))

    def test_a_pool_of_one_that_starts_empty_is_not_flagged(self):
        sizing = analyse(inventory(apps=[app(min_pool=0, max_pool=1)]))
        self.assertNotIn("CPS006", codes(sizing))

    def test_one_application_holding_over_half_the_sessions_is_flagged(self):
        sizing = analyse(inventory(max_sessions=1000, reserved=100, apps=[app(instances=4, max_pool=130)]))
        self.assertIn("CPS007", codes(sizing))

    def test_one_application_holding_exactly_half_is_fine(self):
        sizing = analyse(inventory(max_sessions=1000, reserved=100, apps=[app(instances=2, max_pool=225)]))
        self.assertNotIn("CPS007", codes(sizing))

    def test_counts_group_the_findings(self):
        sizing = analyse(inventory(max_sessions=200, reserved=20, apps=[app(instances=4, max_pool=50, checkout=0)]))
        self.assertEqual(sizing.counts["high"], 1)
        self.assertGreaterEqual(sizing.counts["medium"], 1)

    def test_at_or_above_keeps_the_floor(self):
        sizing = analyse(inventory(max_sessions=200, reserved=20, apps=[app(instances=4, max_pool=50, checkout=0)]))
        self.assertTrue(all(item.severity == "high" for item in sizing.at_or_above("high")))

    def test_findings_are_sorted_by_severity_then_code(self):
        sizing = analyse(inventory(max_sessions=200, reserved=20, apps=[app(instances=4, max_pool=50, checkout=0)]))
        order = [item.severity for item in sizing.findings]
        self.assertEqual(order, sorted(order, key=lambda name: {"high": 0, "medium": 1, "low": 2}[name]))

    def test_a_target_of_one_is_refused(self):
        with self.assertRaises(ValueError):
            analyse(inventory(), target=1.0)

    def test_a_negative_target_is_refused(self):
        with self.assertRaises(ValueError):
            analyse(inventory(), target=-0.1)

    def test_the_dictionary_carries_the_findings(self):
        payload = analyse(inventory(max_sessions=200, reserved=20, apps=[app(instances=4, max_pool=50)])).as_dict()
        self.assertEqual(payload["databases"][0]["database"], "orders-db")
        self.assertEqual(payload["counts"]["high"], 1)
        self.assertTrue(payload["findings"])

    def test_the_sample_reports_the_expected_findings(self):
        sizing = analyse(load_inventory(HERE / "samples" / "pools.json"))
        self.assertEqual(codes(sizing), ["CPS001", "CPS002", "CPS003", "CPS004", "CPS006", "CPS007"])
        self.assertEqual(sizing.counts, {"low": 1, "medium": 3, "high": 2})


class RightsizeTests(unittest.TestCase):
    def test_an_over_committed_database_gets_suggestions(self):
        sizing = analyse(inventory(max_sessions=200, reserved=20, apps=[app(instances=4, max_pool=50)]))
        self.assertTrue(sizing.suggestions)

    def test_a_fitting_database_gets_no_suggestions(self):
        sizing = analyse(inventory(max_sessions=4000, apps=[app(instances=2, max_pool=10)]))
        self.assertEqual(sizing.suggestions, ())

    def test_suggestions_bring_the_peak_under_the_target(self):
        sizing = analyse(inventory(max_sessions=1000, reserved=100, apps=[
            app(name="a", instances=12, max_pool=50),
            app(name="b", instances=8, max_pool=40),
            app(name="c", instances=6, max_pool=30),
        ]))
        allowed = int(900 * TARGET_UTILIZATION)
        self.assertLessEqual(sum(item.suggested_peak for item in sizing.suggestions), allowed)

    def test_suggestions_never_go_below_one_connection(self):
        sizing = analyse(inventory(max_sessions=200, reserved=20, apps=[
            app(name="a", instances=50, max_pool=20),
            app(name="b", instances=50, max_pool=20),
        ]))
        self.assertTrue(all(item.suggested_max_pool >= 1 for item in sizing.suggestions))

    def test_the_largest_pool_gives_up_the_most(self):
        sizing = analyse(inventory(max_sessions=1000, reserved=100, apps=[
            app(name="big", instances=12, max_pool=60),
            app(name="small", instances=2, max_pool=10),
        ]))
        self.assertEqual(sizing.suggestions[0].application, "big")

    def test_a_suggestion_records_what_it_saves(self):
        sizing = analyse(inventory(max_sessions=200, reserved=20, apps=[app(instances=4, max_pool=50)]))
        item = sizing.suggestions[0]
        self.assertEqual(item.saved, item.current_peak - item.suggested_peak)

    def test_rightsize_needs_a_sane_target(self):
        reports = analyse(inventory(max_sessions=200, reserved=20, apps=[app(max_pool=50)])).reports
        with self.assertRaises(ValueError):
            rightsize(inventory(), reports, 0)


if __name__ == "__main__":
    unittest.main()

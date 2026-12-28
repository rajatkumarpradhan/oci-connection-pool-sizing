import json
import tempfile
import unittest
from pathlib import Path

from poolsize.inventory import Application, Database, Inventory, InventoryError, load_inventory

HERE = Path(__file__).resolve().parent.parent


def write(payload):
    handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    json.dump(payload, handle)
    handle.close()
    return handle.name


def base():
    return {
        "databases": [
            {"name": "orders-db", "max_sessions": 1000, "reserved_sessions": 100, "idle_timeout_seconds": 300}
        ],
        "applications": [
            {
                "name": "checkout-api",
                "database": "orders-db",
                "instances": 4,
                "max_pool": 25,
                "min_pool": 5,
                "idle_timeout_seconds": 120,
                "checkout_timeout_seconds": 10,
            }
        ],
    }


class SampleTests(unittest.TestCase):
    def test_reads_the_sample(self):
        inventory = load_inventory(HERE / "samples" / "pools.json")
        self.assertEqual(len(inventory.databases), 2)
        self.assertEqual(len(inventory.applications), 6)
        self.assertEqual(inventory.database("orders-db").max_sessions, 1200)

    def test_the_sample_has_one_orphan(self):
        inventory = load_inventory(HERE / "samples" / "pools.json")
        self.assertIsNone(inventory.database("crm-db"))


class DerivedTests(unittest.TestCase):
    def test_usable_sessions_leave_the_reserved_ones(self):
        self.assertEqual(Database("d", 1000, 100, 0).usable_sessions, 900)

    def test_peak_connections_multiply_instances(self):
        app = Application("a", "d", 4, 25, 5, 0, 0)
        self.assertEqual(app.peak_connections, 100)

    def test_floor_connections_multiply_instances(self):
        app = Application("a", "d", 4, 25, 5, 0, 0)
        self.assertEqual(app.floor_connections, 20)

    def test_database_lookup_finds_a_known_name(self):
        inventory = load_inventory(write(base()))
        self.assertEqual(inventory.database("orders-db").usable_sessions, 900)

    def test_database_lookup_returns_none_for_an_unknown_name(self):
        inventory = load_inventory(write(base()))
        self.assertIsNone(inventory.database("nothing-here"))

    def test_apps_on_filters_by_database(self):
        payload = base()
        payload["applications"].append(
            {"name": "other", "database": "elsewhere", "instances": 1, "max_pool": 2}
        )
        inventory = load_inventory(write(payload))
        self.assertEqual([app.name for app in inventory.apps_on("orders-db")], ["checkout-api"])
        self.assertEqual(inventory.apps_on("elsewhere")[0].name, "other")

    def test_a_name_is_stripped(self):
        payload = base()
        payload["databases"][0]["name"] = "  orders-db  "
        self.assertEqual(load_inventory(write(payload)).databases[0].name, "orders-db")


class RefusalTests(unittest.TestCase):
    def assert_refused(self, payload, fragment):
        with self.assertRaises(InventoryError) as caught:
            load_inventory(write(payload))
        self.assertIn(fragment, str(caught.exception))

    def test_a_missing_databases_key_is_refused(self):
        payload = base()
        del payload["databases"]
        self.assert_refused(payload, "databases")

    def test_a_missing_applications_key_is_refused(self):
        payload = base()
        del payload["applications"]
        self.assert_refused(payload, "applications")

    def test_an_empty_database_list_is_refused(self):
        payload = base()
        payload["databases"] = []
        self.assert_refused(payload, "non-empty databases")

    def test_an_empty_application_list_is_refused(self):
        payload = base()
        payload["applications"] = []
        self.assert_refused(payload, "non-empty applications")

    def test_a_duplicate_database_name_is_refused(self):
        payload = base()
        payload["databases"].append(dict(payload["databases"][0]))
        self.assert_refused(payload, "appears twice")

    def test_a_duplicate_application_name_is_refused(self):
        payload = base()
        payload["applications"].append(dict(payload["applications"][0]))
        self.assert_refused(payload, "appears twice")

    def test_a_reservation_that_leaves_nothing_is_refused(self):
        payload = base()
        payload["databases"][0]["reserved_sessions"] = 1000
        self.assert_refused(payload, "leaves nothing")

    def test_a_zero_session_database_is_refused(self):
        payload = base()
        payload["databases"][0]["max_sessions"] = 0
        self.assert_refused(payload, "at least 1")

    def test_a_negative_reservation_is_refused(self):
        payload = base()
        payload["databases"][0]["reserved_sessions"] = -5
        self.assert_refused(payload, "at least 0")

    def test_a_fractional_session_count_is_refused(self):
        payload = base()
        payload["databases"][0]["max_sessions"] = 1000.5
        self.assert_refused(payload, "whole number")

    def test_a_text_session_count_is_refused(self):
        payload = base()
        payload["databases"][0]["max_sessions"] = "1000"
        self.assert_refused(payload, "not a number")

    def test_an_application_without_a_name_is_refused(self):
        payload = base()
        del payload["applications"][0]["name"]
        self.assert_refused(payload, "name")

    def test_a_blank_application_name_is_refused(self):
        payload = base()
        payload["applications"][0]["name"] = "   "
        self.assert_refused(payload, "non-empty string")

    def test_a_pool_of_zero_is_refused(self):
        payload = base()
        payload["applications"][0]["max_pool"] = 0
        self.assert_refused(payload, "at least 1")

    def test_a_pool_above_a_thousand_is_refused(self):
        payload = base()
        payload["applications"][0]["max_pool"] = 1001
        self.assert_refused(payload, "not a pool")

    def test_more_than_a_thousand_instances_is_refused(self):
        payload = base()
        payload["applications"][0]["instances"] = 1001
        self.assert_refused(payload, "inventory mistake")

    def test_a_floor_above_the_ceiling_is_refused(self):
        payload = base()
        payload["applications"][0]["min_pool"] = 30
        self.assert_refused(payload, "allows only")

    def test_a_checkout_timeout_above_five_minutes_is_refused(self):
        payload = base()
        payload["applications"][0]["checkout_timeout_seconds"] = 301
        self.assert_refused(payload, "not a timeout")

    def test_an_unknown_database_is_not_a_load_error(self):
        payload = base()
        payload["applications"][0]["database"] = "crm-db"
        inventory = load_inventory(write(payload))
        self.assertEqual(inventory.applications[0].database, "crm-db")

    def test_a_top_level_list_is_refused(self):
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        handle.write("[1, 2, 3]")
        handle.close()
        with self.assertRaises(InventoryError):
            load_inventory(handle.name)

    def test_invalid_json_is_refused(self):
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        handle.write("{not json")
        handle.close()
        with self.assertRaises(InventoryError):
            load_inventory(handle.name)

    def test_a_database_entry_that_is_not_an_object_is_refused(self):
        payload = base()
        payload["databases"] = ["orders-db"]
        self.assert_refused(payload, "must be a JSON object")

    def test_a_missing_inventory_file_raises(self):
        with self.assertRaises(FileNotFoundError):
            load_inventory("/tmp/definitely-not-here-pools.json")

    def test_the_loaded_inventory_is_a_tuple_of_records(self):
        inventory = load_inventory(write(base()))
        self.assertIsInstance(inventory, Inventory)
        self.assertIsInstance(inventory.databases[0], Database)


if __name__ == "__main__":
    unittest.main()

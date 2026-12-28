import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from poolsize.cli import EXIT_CLEAN, EXIT_FINDINGS, EXIT_INPUT_ERROR, main

HERE = Path(__file__).resolve().parent.parent
SAMPLE = str(HERE / "samples" / "pools.json")


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


def clean_inventory():
    handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    json.dump(
        {
            "databases": [{"name": "db", "max_sessions": 5000, "reserved_sessions": 100}],
            "applications": [
                {
                    "name": "api",
                    "database": "db",
                    "instances": 2,
                    "max_pool": 10,
                    "min_pool": 2,
                    "idle_timeout_seconds": 60,
                    "checkout_timeout_seconds": 5,
                }
            ],
        },
        handle,
    )
    handle.close()
    return handle.name


class SampleRunTests(unittest.TestCase):
    def test_the_sample_exits_two_on_high(self):
        code, out, _ = run(SAMPLE, "--fail-on", "high")
        self.assertEqual(code, EXIT_FINDINGS)
        self.assertIn("CPS001", out)

    def test_the_sample_exits_zero_without_a_gate(self):
        code, out, _ = run(SAMPLE)
        self.assertEqual(code, EXIT_CLEAN)
        self.assertIn("6 finding(s)", out)

    def test_the_table_names_the_rightsizing(self):
        _, out, _ = run(SAMPLE)
        self.assertIn("rightsizing for a 70% target", out)
        self.assertIn("checkout-api", out)

    def test_the_table_lists_the_orphan(self):
        _, out, _ = run(SAMPLE)
        self.assertIn("legacy-crm -> crm-db", out)

    def test_json_output_parses(self):
        _, out, _ = run(SAMPLE, "--json")
        payload = json.loads(out)
        self.assertEqual(payload["counts"]["high"], 2)
        self.assertEqual(payload["databases"][0]["database"], "orders-db")

    def test_a_clean_inventory_exits_zero_even_with_a_gate(self):
        code, out, _ = run(clean_inventory(), "--fail-on", "low")
        self.assertEqual(code, EXIT_CLEAN)
        self.assertIn("no findings", out)

    def test_a_target_can_be_changed_from_the_command_line(self):
        _, out, _ = run(SAMPLE, "--target", "0.5")
        self.assertIn("rightsizing for a 50% target", out)


class ErrorTests(unittest.TestCase):
    def test_a_missing_file_exits_one(self):
        code, _, err = run("/tmp/definitely-not-here-pools.json")
        self.assertEqual(code, EXIT_INPUT_ERROR)
        self.assertIn("error:", err)

    def test_invalid_json_exits_one(self):
        handle = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        handle.write("{not json")
        handle.close()
        code, _, err = run(handle.name)
        self.assertEqual(code, EXIT_INPUT_ERROR)
        self.assertIn("not valid JSON", err)

    def test_a_bad_target_exits_one(self):
        code, _, err = run(SAMPLE, "--target", "2")
        self.assertEqual(code, EXIT_INPUT_ERROR)
        self.assertIn("fraction", err)


if __name__ == "__main__":
    unittest.main()

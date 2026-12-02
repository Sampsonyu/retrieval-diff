import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from test_comparison import hit, raw, snapshot

from retrieval_diff import RunRecorder, Snapshot, ValidationError, compare
from retrieval_diff.cli import main
from retrieval_diff.report import html_report


class BugRegressionTests(unittest.TestCase):
    def test_invalid_api_policy_returns_validation_error(self):
        for value in (None, 10**1000):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                compare(snapshot(), snapshot(), max_recall_drop=value)

    def test_snapshot_configuration_does_not_change_with_caller_state(self):
        config = {"filter": {"enabled": False}}
        recorder = RunRecorder("run", dataset_id="set", corpus_fingerprint="hash", config=config)
        recorder.query("q", "Question").stage("context", [])
        baseline = recorder.snapshot()
        config["filter"]["enabled"] = True
        self.assertFalse(baseline.config["filter"]["enabled"])

    def test_oversized_json_integer_is_a_clean_cli_input_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "oversized.json"
            path.write_text('{"schema_version":' + "9" * 5000 + "}")
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(["validate", str(path)]), 2)

    def test_report_cannot_overwrite_snapshot_through_a_hard_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, output = Path(tmp) / "run.json", Path(tmp) / "alias.html"
            snapshot().save(source)
            original = source.read_bytes()
            os.link(source, output)
            with (
                contextlib.redirect_stderr(io.StringIO()),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                code = main(["compare", str(source), str(source), "--html", str(output)])
            self.assertEqual(code, 2)
            self.assertEqual(source.read_bytes(), original)

    def test_mixed_label_coverage_is_visible_in_cli_and_markdown(self):
        baseline = raw()
        baseline["queries"].append(
            {
                "query_id": "unlabeled",
                "query": "A question without relevance labels",
                "stages": [{"name": "context", "hits": [hit("unscored-source")]}],
            }
        )
        candidate = Snapshot.from_dict(baseline).to_dict()
        candidate["queries"][1]["stages"][0]["hits"] = []
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            before, after = root / "before.json", root / "after.json"
            markdown, report = root / "report.md", root / "report.json"
            Snapshot.from_dict(baseline).save(before)
            Snapshot.from_dict(candidate).save(after)
            stdout = io.StringIO()
            args = ["compare", str(before), str(after)]
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
                code = main([*args, "--markdown", str(markdown), "--json", str(report)])
                strict_code = main([*args, "--require-labels"])
            self.assertEqual(code, 0)
            self.assertEqual(strict_code, 2)
            summary = json.loads(report.read_text(encoding="utf-8"))["summary"]
            self.assertEqual(
                (summary["gate"], summary["labeled"], summary["queries"]), ("pass", 1, 2)
            )
            with self.subTest(output="CLI"):
                self.assertIn("Gate: PARTIAL PASS", stdout.getvalue())
            with self.subTest(output="Markdown"):
                self.assertIn("Gate: **PARTIAL PASS**", markdown.read_text(encoding="utf-8"))

    def test_markdown_explains_a_reciprocal_rank_gate_with_unchanged_recall(self):
        before = raw(hits=[hit("a"), hit("b")])
        before["queries"].append(
            {
                **raw(gold=None)["queries"][0],
                "query_id": "unlabeled",
            }
        )
        after = Snapshot.from_dict(before).to_dict()
        after["queries"][0]["stages"][0]["hits"].reverse()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline, candidate = root / "before.json", root / "after.json"
            markdown = root / "report.md"
            Snapshot.from_dict(before).save(baseline)
            Snapshot.from_dict(after).save(candidate)
            args = [
                "compare",
                str(baseline),
                str(candidate),
                "--k",
                "2",
                "--markdown",
                str(markdown),
            ]

            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(main(args), 0)
                self.assertNotIn("Reciprocal rank before", markdown.read_text(encoding="utf-8"))
                self.assertEqual(main([*args, "--max-mrr-drop", "0"]), 1)
                failed_report = markdown.read_text(encoding="utf-8")
                self.assertEqual(main([*args, "--max-mrr-drop", "0.5"]), 0)
                allowed_report = markdown.read_text(encoding="utf-8")

            self.assertIn(
                "Reciprocal rank before | Reciprocal rank after | Violations", failed_report
            )
            self.assertIn("Maximum per-query reciprocal-rank drop: 0.0", failed_report)
            self.assertIn(
                "| q1 | regressed | 1.000 | 1.000 |  | 1.000 | 0.500 | reciprocal_rank |",
                failed_report,
            )
            self.assertIn(
                "| unlabeled | unlabeled | unlabeled | unlabeled |  | unlabeled | unlabeled | unlabeled |",
                failed_report,
            )
            self.assertIn(
                "| q1 | declined_within_policy | 1.000 | 1.000 |  | 1.000 | 0.500 | none |",
                allowed_report,
            )
            self.assertIn("Maximum per-query reciprocal-rank drop: 0.5", allowed_report)

    def test_optional_report_navigation_is_escaped_and_cannot_inject_script_urls(self):
        report = compare(snapshot(), snapshot())
        html = html_report(report, navigation=[("Home <safe>", "../index.html")])
        self.assertIn('href="../index.html"', html)
        self.assertIn("Home &lt;safe&gt;", html)
        for href in ("javascript:alert(1)", "//example.com", "data:text/html,x"):
            with self.subTest(href=href), self.assertRaises(ValueError):
                html_report(report, navigation=[("Unsafe", href)])


if __name__ == "__main__":
    unittest.main()

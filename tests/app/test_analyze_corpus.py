import unittest

from aaspect.app.analyze_corpus import AnalyzeCorpus
from aaspect.domain.blocks import Table
from aaspect.domain.corpus import AasDocument, Corpus, DocumentFormat, Upload
from aaspect.domain.report import Report, Section, SectionStatus, ShownError
from aaspect.domain.version_selection import AutoOrder
from tests.app.fakes import BrokenValidator, FakeReader, FakeValidator
from tests.app.graph_fakes import (
    BrokenStore,
    FailingCleanupStore,
    FakeParser,
    FakeStore,
    RecordingGraph,
)

UPLOADS = (Upload("a.json", b"{}"), Upload("b.txt", b""))
CORPUS = Corpus((AasDocument("a.json", DocumentFormat.JSON, b"{}"),))
AUTO = AutoOrder.OLDEST_FIRST
_KEYS = ("schema", "lint", "constraints", "templates", "analytics")


def _section(report: Report, key: str) -> Section:
    return next(section for section in report.sections if section.key == key)


class TestAnalyzeCorpus(unittest.TestCase):
    def test_problems_come_before_statistics(self) -> None:
        report = AnalyzeCorpus(FakeReader(CORPUS), FakeValidator({}), "0.1.0").run(UPLOADS, AUTO)
        self.assertEqual(tuple(section.key for section in report.sections), _KEYS)

    def test_report_lists_uploads_and_schema_section(self) -> None:
        report = AnalyzeCorpus(FakeReader(CORPUS), FakeValidator({}), "0.1.0").run(UPLOADS, AUTO)
        self.assertEqual(report.aaspect_version, "0.1.0")
        self.assertEqual(report.files, ("a.json", "b.txt"))
        section = _section(report, "schema")
        self.assertEqual(section.status, SectionStatus.COMPLETED)

    def test_failing_analysis_gives_failed_section(self) -> None:
        report = AnalyzeCorpus(FakeReader(CORPUS), BrokenValidator(), "0.1.0").run(UPLOADS, AUTO)
        section = _section(report, "schema")
        self.assertEqual(section.status, SectionStatus.FAILED)
        self.assertEqual(
            section.reason, "Internal error (RuntimeError); the server log has the details."
        )

    def test_time_limit_reaches_the_schema_check(self) -> None:
        analyze = AnalyzeCorpus(
            FakeReader(CORPUS), FakeValidator({}), "0.1.0", time_limit_seconds=0
        )
        section = _section(analyze.run(UPLOADS, AUTO), "schema")
        self.assertIn("analysis-time-limit", [getattr(b, "rule_id", "") for b in section.blocks])

    def test_graph_steps_are_not_configured_without_a_database(self) -> None:
        report = AnalyzeCorpus(FakeReader(CORPUS), FakeValidator({}), "0.1.0").run(UPLOADS, AUTO)
        self.assertEqual(_section(report, "lint").status, SectionStatus.NOT_CONFIGURED)
        self.assertEqual(_section(report, "constraints").status, SectionStatus.NOT_CONFIGURED)

    def test_import_and_lint_run_in_a_graph_of_their_own(self) -> None:
        store = FakeStore()
        analyze = AnalyzeCorpus(
            FakeReader(CORPUS),
            FakeValidator({}),
            "0.1.0",
            graph_store=store,
            parser=FakeParser({"a.json": {"submodels": []}}),
        )
        section = _section(analyze.run(UPLOADS, AUTO), "lint")
        self.assertEqual(section.status, SectionStatus.COMPLETED)
        self.assertEqual(
            [call for call, _ in store.graph.calls],
            ["upload", "link", "occurrences", "restore", "constraints"],
        )
        self.assertTrue(store.closed)

    def test_unreachable_database_gives_failed_section(self) -> None:
        analyze = AnalyzeCorpus(
            FakeReader(CORPUS),
            FakeValidator({}),
            "0.1.0",
            graph_store=BrokenStore(),
            parser=FakeParser({}),
        )
        report = analyze.run(UPLOADS, AUTO)
        self.assertEqual(_section(report, "schema").status, SectionStatus.COMPLETED)
        self.assertEqual(
            _section(report, "lint").reason,
            "Internal error (ConnectionError); the server log has the details.",
        )
        self.assertEqual(_section(report, "constraints").reason, "The graph import failed.")
        self.assertEqual(_section(report, "analytics").reason, "The graph import failed.")

    def test_only_errors_written_for_the_report_show_their_text(self) -> None:
        graph = RecordingGraph(ShownError("The graph database failed."))
        analyze = AnalyzeCorpus(
            FakeReader(CORPUS),
            FakeValidator({}),
            "0.1.0",
            graph_store=FakeStore(graph),
            parser=FakeParser({"a.json": {"submodels": []}}),
        )
        with self.assertNoLogs("aaspect.app.analyze_corpus"):
            report = analyze.run(UPLOADS, AUTO)
        self.assertEqual(_section(report, "constraints").reason, "The graph database failed.")

    def test_failed_schema_check_is_named_in_the_constraint_check(self) -> None:
        analyze = AnalyzeCorpus(
            FakeReader(CORPUS),
            BrokenValidator(),
            "0.1.0",
            graph_store=FakeStore(),
            parser=FakeParser({"a.json": {"submodels": []}}),
        )
        summary = _section(analyze.run(UPLOADS, AUTO), "constraints").blocks[0]
        assert isinstance(summary, Table)
        self.assertEqual(summary.rows[0][1], "schema check failed, newest used")

    def test_the_log_leaves_out_error_messages(self) -> None:
        quoted = "-".join(["value", "from", "a", "file"])

        class Quoting:
            def validate(self, document: AasDocument, version: object) -> list:
                raise ValueError(quoted)

        analyze = AnalyzeCorpus(FakeReader(CORPUS), Quoting(), "0.1.0")
        with self.assertLogs("aaspect.app.analyze_corpus", "ERROR") as logs:
            analyze.run(UPLOADS, AUTO)
        self.assertIn("ValueError", logs.output[0])
        self.assertNotIn(quoted, "".join(logs.output))

    def test_the_graph_gets_the_time_left(self) -> None:
        store = FakeStore()
        analyze = AnalyzeCorpus(
            FakeReader(CORPUS),
            FakeValidator({}),
            "0.1.0",
            time_limit_seconds=60,
            graph_store=store,
            parser=FakeParser({"a.json": {"submodels": []}}),
        )
        analyze.run(UPLOADS, AUTO)
        assert store.seconds is not None
        self.assertTrue(0 < store.seconds <= 60)

    def test_failed_cleanup_keeps_the_finished_check(self) -> None:
        analyze = AnalyzeCorpus(
            FakeReader(CORPUS),
            FakeValidator({}),
            "0.1.0",
            graph_store=FailingCleanupStore(),
            parser=FakeParser({"a.json": {"submodels": []}}),
        )
        report = analyze.run(UPLOADS, AUTO)
        self.assertEqual(
            [_section(report, key).status for key in ("lint", "constraints", "analytics")],
            [SectionStatus.COMPLETED] * 3,
        )

    def test_failing_constraint_check_keeps_the_import(self) -> None:
        store = FakeStore(RecordingGraph(RuntimeError("checker broke")))
        analyze = AnalyzeCorpus(
            FakeReader(CORPUS),
            FakeValidator({}),
            "0.1.0",
            graph_store=store,
            parser=FakeParser({"a.json": {"submodels": []}}),
        )
        report = analyze.run(UPLOADS, AUTO)
        self.assertEqual(
            [_section(report, key).status for key in ("lint", "constraints", "analytics")],
            [SectionStatus.COMPLETED, SectionStatus.FAILED, SectionStatus.COMPLETED],
        )
        self.assertEqual(
            _section(report, "constraints").reason,
            "Internal error (RuntimeError); the server log has the details.",
        )
        self.assertTrue(store.closed)

    def test_failing_analytics_keeps_the_constraint_check(self) -> None:
        class BrokenStatistics(RecordingGraph):
            def __getattribute__(self, name: str) -> object:
                if name in ("sizes", "tally", "submodel_kinds", "element_types", "attribute_use"):
                    raise RuntimeError("query broke")
                return super().__getattribute__(name)

        analyze = AnalyzeCorpus(
            FakeReader(CORPUS),
            FakeValidator({}),
            "0.1.0",
            graph_store=FakeStore(BrokenStatistics()),
            parser=FakeParser({"a.json": {"submodels": []}}),
        )
        report = analyze.run(UPLOADS, AUTO)
        self.assertEqual(
            [_section(report, key).status for key in ("lint", "constraints", "analytics")],
            [SectionStatus.COMPLETED, SectionStatus.COMPLETED, SectionStatus.FAILED],
        )

    def test_progress_shows_each_step_starting_and_finishing(self) -> None:
        states: list[tuple[str, ...]] = []
        analyze = AnalyzeCorpus(
            FakeReader(CORPUS),
            FakeValidator({}),
            "0.1.0",
            graph_store=FakeStore(),
            parser=FakeParser({"a.json": {"submodels": []}}),
        )

        report = analyze.run(
            UPLOADS,
            AUTO,
            lambda r: states.append(tuple(_section(r, key).status.value for key in _KEYS)),
        )

        self.assertEqual(
            states,
            [
                ("waiting", "waiting", "waiting", "not_configured", "waiting"),
                ("running", "waiting", "waiting", "not_configured", "waiting"),
                ("completed", "running", "waiting", "not_configured", "waiting"),
                ("completed", "running", "waiting", "not_configured", "waiting"),
                ("completed", "completed", "waiting", "not_configured", "waiting"),
                ("completed", "completed", "waiting", "not_configured", "running"),
                ("completed", "completed", "waiting", "not_configured", "completed"),
                ("completed", "completed", "running", "not_configured", "completed"),
                ("completed", "completed", "completed", "not_configured", "completed"),
            ],
        )
        self.assertTrue(report.finished)

    def test_unconfigured_lint_shows_from_the_start(self) -> None:
        states: list[str] = []
        AnalyzeCorpus(FakeReader(CORPUS), FakeValidator({}), "0.1.0").run(
            UPLOADS, AUTO, lambda r: states.append(_section(r, "lint").status.value)
        )
        self.assertEqual(states, ["not_configured"] * 3)

    def test_time_limit_reaches_the_import(self) -> None:
        analyze = AnalyzeCorpus(
            FakeReader(CORPUS),
            FakeValidator({}),
            "0.1.0",
            time_limit_seconds=0,
            graph_store=FakeStore(),
            parser=FakeParser({"a.json": {"submodels": []}}),
        )
        section = _section(analyze.run(UPLOADS, AUTO), "lint")
        self.assertIn("time limit", str(section.blocks))


if __name__ == "__main__":
    unittest.main()

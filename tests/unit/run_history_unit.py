"""Verify shared history through real import and reporting operations."""

from contextlib import redirect_stdout
from datetime import datetime, timezone
import hashlib
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import re
import shlex
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import unquote
from zipfile import ZipFile

import main
from core.run_history import record_run
from core.submission_importer import SubmissionImporter
from core.teacher_importer import TeacherImporter
from core.workspace import create_workspace
from core.workspace_reporter import WorkspaceReporter


def create_example_scenario(workspace: Path) -> None:
    """Generate two import/report cycles using fictional submissions and real commands.

    :param workspace: New workspace location; an existing workspace is rejected.
    :raises FileExistsError: If the workspace has already been initialized.
    :raises OSError: If example inputs or command results cannot be written.
    """
    create_workspace(workspace)
    batches = (("alice_101", "bob_102"), ("carol_103",))
    for number, identifiers in enumerate(batches, start=1):
        archive_path = workspace / "raw" / f"batch-{number}.zip"
        with ZipFile(archive_path, "w") as archive:
            for identifier in identifiers:
                archive.writestr(
                    f"{identifier}_201_submission.cpp",
                    f"// Fictional submission by {identifier}\nint main() {{ return 0; }}\n",
                )
            if number == 1:
                archive.writestr("bob_102_201_extra.txt", "An unexpected attachment.\n")
        main.main([
            "import-student-canvas-submissions", "--workspace", str(workspace),
            "--student-canvas-submissions", str(archive_path),
            "--required-file", "submission.cpp", "--optional-file", "README.md",
            *[token for name in identifiers for token in ("--submission", name)],
        ])
        report_arguments = [
            "report", "--workspace", str(workspace), "--skip-code-analyzer",
        ]
        if number == 2:
            report_arguments.extend(["--submission", "carol_103"])
        main.main(report_arguments)


class RunHistoryTests(unittest.TestCase):
    """Check historical evidence, compatibility, and command execution outcomes."""

    def test_empty_import_is_recorded_with_warning(self) -> None:
        """Retain evidence of an empty archive without implying any students were imported."""
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            create_workspace(workspace)
            archive_path = workspace / "raw/empty.zip"
            with ZipFile(archive_path, "w"):
                pass
            SubmissionImporter(archive_path, workspace, "submission.cpp").import_submissions()
            record = json.loads(next((workspace / "runs").glob("*/run.json")).read_text())
            self.assertEqual(record["status"], "completed")
            self.assertEqual(record["submissions"], [])
            self.assertTrue(record["warnings"])

    def test_interactive_import_and_cli_alias_record_same_settings(self) -> None:
        """Record equivalent import choices across interactive and aliased commands."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first, second = root / "interactive workspace", root / "scripted workspace"
            create_workspace(first)
            create_workspace(second)
            archive_path = root / "canvas batch.zip"
            with ZipFile(archive_path, "w") as archive:
                archive.writestr("alice_101_201_submission.cpp", "int main() {}")
            output = StringIO()
            with redirect_stdout(output), \
                    patch("main._select_workspace_interactively", return_value=str(first)):
                self.assertEqual(main.main([
                    "import-student-canvas-submissions", "--archive", str(archive_path),
                    "--required-file", "submission.cpp", "--optional-file", "README.md",
                    "--submission", "alice_101",
                ]), 0)
            equivalent = next(line.removeprefix("Equivalent command: ")
                              for line in output.getvalue().splitlines()
                              if line.startswith("Equivalent command: "))
            tokens = shlex.split(equivalent)[2:]
            tokens[0] = "import-submissions"
            tokens[tokens.index("--workspace") + 1] = str(second)
            with redirect_stdout(StringIO()):
                self.assertEqual(main.main(tokens), 0)
            records = [json.loads(next((path / "runs").glob("*/run.json")).read_text())
                       for path in (first, second)]
            self.assertEqual(records[0]["options"], records[1]["options"])
            self.assertEqual(records[0]["command"], records[1]["command"])
            self.assertEqual(records[0]["submissions"], records[1]["submissions"])

    def test_consolidated_bulk_import_records_canonical_operation_name(self) -> None:
        """Record the consolidated import path in the run history."""
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(StringIO()):
            root = Path(directory)
            workspace = root / "workspace"
            create_workspace(workspace)
            archive_path = root / "bulk.zip"
            with ZipFile(archive_path, "w") as archive:
                archive.writestr("alice_101_201_submission.cpp", "int main() {}")

            status = main.main([
                "import",
                "student-submissions",
                "multiple-canvas-submissions",
                "--workspace",
                str(workspace),
                "--archive",
                str(archive_path),
                "--required-file",
                "submission.cpp",
            ])

            self.assertEqual(status, 0)
            record_path = next((workspace / "runs").glob("*/run.json"))
            record = json.loads(record_path.read_text())
            self.assertEqual(
                record["command"],
                "import-student-submissions-multiple-canvas-submissions",
            )

    def test_disabled_analyzer_is_skipped_even_when_configured(self) -> None:
        """Keep recorded skip settings consistent with execution in configured workspaces."""
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(StringIO()):
            workspace = Path(directory)
            create_workspace(workspace)
            metadata_path = workspace / "workspace.json"
            metadata = json.loads(metadata_path.read_text())
            metadata["code_analyzer"] = "configured/analyzer.cpp"
            metadata_path.write_text(json.dumps(metadata))
            with patch("core.workspace_reporter.SimilarityAnalyzer.run") as analyzer:
                main.main(["report", "--workspace", str(workspace), "--skip-code-analyzer"])
            analyzer.assert_not_called()
            record = json.loads(next((workspace / "runs").glob("*/run.json")).read_text())
            self.assertIsNone(record["options"]["code_analyzer"])
            self.assertTrue(record["options"]["skip_code_analyzer"])
            self.assertIn("Status: not run", (workspace / "similarity-report.txt").read_text())

    def test_four_run_scenario_retains_each_scope_and_portable_links(self) -> None:
        """Keep each batch distinct while accumulating the latest reporting rows."""
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(StringIO()):
            workspace = Path(directory) / "workspace with spaces"
            create_example_scenario(workspace)
            manifests = sorted((workspace / "runs").glob("*/run.json"))
            records = [json.loads(path.read_text()) for path in manifests]
            self.assertEqual([record["command"] for record in records], [
                "import-student-canvas-submissions", "report",
                "import-student-canvas-submissions", "report",
            ])
            self.assertEqual([record["submissions"] for record in records], [
                ["alice_101", "bob_102"], ["alice_101", "bob_102"],
                ["carol_103"], ["carol_103"],
            ])
            self.assertTrue(all(record["status"] == "completed" for record in records))
            version = (Path(__file__).resolve().parents[2] / "VERSION").read_text().strip()
            self.assertTrue(all(record["application_version"] == version for record in records))
            self.assertTrue(records[0]["warnings"])
            self.assertTrue(all(record["inputs"] for record in records))
            self.assertEqual(records[0]["inputs"][0]["sha256"], hashlib.sha256(
                (workspace / "raw/batch-1.zip").read_bytes()
            ).hexdigest())
            self.assertEqual(records[1]["options"]["skip_code_analyzer"], True)
            self.assertIn("bob_102", (manifests[0].parent / "summary.md").read_text())
            import_summary = (workspace / "import-summary.md").read_text()
            self.assertIn("alice_101", import_summary)
            self.assertIn("bob_102", import_summary)
            self.assertIn("carol_103", import_summary)
            import_state = json.loads((workspace / "import-state.json").read_text())
            self.assertEqual(
                [row["submission"] for row in import_state["rows"]],
                ["alice_101", "bob_102", "carol_103"],
            )
            self.assertEqual(len(import_state["history"]), 2)
            state = json.loads((workspace / "report-state.json").read_text())
            self.assertEqual([row["submission"] for row in state["rows"]], [
                "alice_101", "bob_102", "carol_103",
            ])
            self.assertEqual(len(state["history"]), 2)
            self.assertFalse((workspace / "runs/summary-state.json").exists())
            archived = manifests[1].parent / "students/alice_101/report.txt"
            archived_text = archived.read_text()
            (workspace / "students/alice_101/report.txt").write_text("replaced later")
            self.assertEqual(archived.read_text(), archived_text)
            for manifest, record in zip(manifests, records):
                for artifact in record["artifacts"]:
                    self.assertTrue((manifest.parent / artifact).is_file())
            for markdown in [workspace / "report-summary.md", workspace / "import-summary.md",
                             *(workspace / "runs").rglob("*.md")]:
                contents = markdown.read_text()
                self.assertNotIn("\x1b[", contents)
                for link in re.findall(r"\]\(([^)]+)\)", contents):
                    target = unquote(link.split("#", 1)[0]) or markdown.name
                    self.assertTrue((markdown.parent / target).exists(), (markdown, link))

    def test_existing_import_cancels_before_writes(self) -> None:
        """Cancel a conflicting import before creating partial student output."""
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            create_workspace(workspace)
            (workspace / "students/bob_102").mkdir()
            archive_path = workspace / "raw/batch.zip"
            with ZipFile(archive_path, "w") as archive:
                archive.writestr("alice_101_1_submission.cpp", "int main() {}")
                archive.writestr("bob_102_1_submission.cpp", "int main() {}")
            with self.assertRaisesRegex(FileExistsError, "no files were changed"):
                SubmissionImporter(archive_path, workspace, "submission.cpp").import_submissions()
            self.assertFalse((workspace / "students/alice_101").exists())
            self.assertTrue((workspace / "students/bob_102").is_dir())
            self.assertFalse(list((workspace / "runs").glob("*/run.json")))

    def test_override_archives_replaced_submission_files(self) -> None:
        """Archive existing student files before replacing their workspace."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "workspace"
            create_workspace(workspace)
            existing_file = workspace / "students/alice_101/src-files/submission.cpp"
            existing_file.parent.mkdir(parents=True)
            existing_file.write_text("old", encoding="utf-8")
            old_archive = workspace / "raw/submissions.zip"
            old_archive.write_bytes(b"old archive")
            archive_path = root / "submissions.zip"
            with ZipFile(archive_path, "w") as archive:
                archive.writestr("alice_101_1_submission.cpp", "new")

            result = SubmissionImporter(
                archive_path,
                workspace,
                "submission.cpp",
                existing_policy="override",
            ).import_submissions()

            self.assertEqual(
                existing_file.read_text(encoding="utf-8"), "new"
            )
            self.assertEqual(result.skipped_submissions, [])
            run = next((workspace / "runs").glob("*/run.json"))
            record = json.loads(run.read_text())
            self.assertIn(
                "overridden/students/alice_101/src-files/submission.cpp",
                record["artifacts"],
            )
            self.assertIn("overridden/raw/submissions.zip", record["artifacts"])
            archived = run.parent / "overridden/students/alice_101/src-files/submission.cpp"
            self.assertEqual(archived.read_text(encoding="utf-8"), "old")
            self.assertEqual(
                (run.parent / "overridden/raw/submissions.zip").read_bytes(),
                b"old archive",
            )

    def test_new_policy_skips_existing_and_preserves_raw_archive(self) -> None:
        """Import only new submissions and rename a conflicting raw archive."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "workspace"
            create_workspace(workspace)
            existing_file = workspace / "students/alice_101/src-files/submission.cpp"
            existing_file.parent.mkdir(parents=True)
            existing_file.write_text("old", encoding="utf-8")
            old_archive = workspace / "raw/submissions.zip"
            old_archive.write_bytes(b"old archive")
            archive_path = root / "submissions.zip"
            with ZipFile(archive_path, "w") as archive:
                archive.writestr("alice_101_1_submission.cpp", "new")
                archive.writestr("bob_102_1_submission.cpp", "new")

            result = SubmissionImporter(
                archive_path,
                workspace,
                "submission.cpp",
                existing_policy="new",
            ).import_submissions()

            self.assertEqual(result.skipped_submissions, ["alice_101"])
            self.assertEqual(existing_file.read_text(encoding="utf-8"), "old")
            self.assertTrue((workspace / "students/bob_102").is_dir())
            self.assertEqual(result.raw_archive, workspace / "raw/submissions-2.zip")
            self.assertEqual(old_archive.read_bytes(), b"old archive")

    def test_legacy_state_and_history_survive_first_new_report(self) -> None:
        """Upgrade older workspaces while retaining their existing history files."""
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(StringIO()):
            workspace = Path(directory)
            (workspace / "workspace.json").write_text('{"workspace_version": 2, "milestone": "example"}')
            runs = workspace / "runs"
            runs.mkdir()
            legacy_summary = runs / "20261001-120000-all.md"
            legacy_summary.write_text("# Previous report\n")
            legacy_state = runs / "summary-state.json"
            legacy_state.write_text(json.dumps({"rows": [], "history": [{
                "path": "<workspace-path>/runs/20261001-120000-all.md",
                "ran_at": "2026-10-01", "submissions": [],
            }]}))
            before = legacy_state.read_bytes()
            reporter = WorkspaceReporter(workspace)
            reporter.disable_code_analyzer = True
            reporter.report()
            state = json.loads((workspace / "report-state.json").read_text())
            self.assertEqual(len(state["history"]), 2)
            self.assertEqual(legacy_state.read_bytes(), before)
            self.assertEqual(json.loads((workspace / "workspace.json").read_text())["workspace_version"], 3)
            self.assertIn(legacy_summary.name, (workspace / "runs/index.md").read_text())
            self.assertIn(legacy_summary.name, (workspace / "report-summary.md").read_text())

    def test_corrupt_reporting_state_is_not_discarded(self) -> None:
        """Fail visibly when existing cumulative results cannot be recovered."""
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            create_workspace(workspace)
            state = workspace / "report-state.json"
            state.write_text("{broken")
            reporter = WorkspaceReporter(workspace)
            reporter.disable_code_analyzer = True
            with self.assertRaisesRegex(ValueError, "Invalid reporting state"):
                reporter.report()
            self.assertEqual(state.read_text(), "{broken")
            record = json.loads(next((workspace / "runs").glob("*/run.json")).read_text())
            self.assertEqual(record["status"], "failed")

    def test_same_timestamp_and_cancellation_keep_distinct_records(self) -> None:
        """Keep both operations even if their timestamps match and one is interrupted."""
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            fixed = datetime(2026, 10, 19, tzinfo=timezone.utc)
            with patch("core.run_history.datetime", wraps=datetime) as clock:
                clock.now.return_value = fixed
                with record_run(workspace, "report", {}):
                    pass
                with self.assertRaises(KeyboardInterrupt):
                    with record_run(workspace, "report", {}):
                        raise KeyboardInterrupt()
            records = [json.loads(path.read_text()) for path in (workspace / "runs").glob("*/run.json")]
            self.assertEqual(len(records), 2)
            self.assertEqual({record["status"] for record in records}, {"completed", "cancelled"})

    def test_teacher_import_preserves_metadata_and_records_invalid_archive(self) -> None:
        """Keep teacher provenance and record failures using the shared history format."""
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            create_workspace(workspace)
            template = BytesIO()
            with ZipFile(template, "w") as archive:
                archive.writestr("CMakeLists.txt", "project(student)")
                archive.writestr("main.cpp", "int main() {}")
            archive_path = workspace / "raw/teacher.zip"
            cmake_file = workspace / "CMakeLists.txt"
            cmake_file.write_text("project(student)", encoding="utf-8")
            with ZipFile(archive_path, "w") as archive:
                archive.writestr("template.zip", template.getvalue())
            TeacherImporter(archive_path, workspace, "template.zip", cmake_file).import_teacher_archive()
            with self.assertRaisesRegex(ValueError, "was not found"):
                TeacherImporter(archive_path, workspace, "missing.zip", cmake_file).import_teacher_archive()
            manifests = sorted((workspace / "runs").glob("*/run.json"))
            self.assertEqual([json.loads(path.read_text())["status"] for path in manifests], ["completed", "failed"])
            self.assertEqual(json.loads((manifests[0].parent / "teacher_metadata.json").read_text())["template_member"], "template.zip")

    def test_interactive_report_equivalent_records_same_options_without_ansi(self) -> None:
        """Match interactive and scripted history while honoring terminal color settings."""
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "workspace with spaces"
            create_workspace(workspace)
            for no_color in (False, True):
                with self.subTest(no_color=no_color):
                    output = StringIO()
                    environment = dict(os.environ)
                    environment.pop("NO_COLOR", None)
                    if no_color:
                        environment["NO_COLOR"] = "1"
                    with redirect_stdout(output), patch.object(output, "isatty", return_value=True), \
                            patch.dict(os.environ, environment, clear=True), \
                            patch("main._select_workspace_interactively", return_value=str(workspace)), \
                            patch("main._select_overlay_workspaces_interactively", return_value=[]), \
                            patch("main._select_submission_interactively", return_value=None), \
                            patch("main._select_code_analyzer_interactively", return_value=None):
                        self.assertEqual(main.main(["report"]), 0)
                    text = output.getvalue()
                    self.assertEqual("\x1b[" in text, not no_color)
                    plain = re.sub(r"\x1b\[[0-9;]*m", "", text)
                    command = next(line.removeprefix("Equivalent command: ") for line in plain.splitlines()
                                   if line.startswith("Equivalent command: "))
                    redirected = StringIO()
                    with redirect_stdout(redirected):
                        self.assertEqual(main.main(shlex.split(command)[2:]), 0)
                    self.assertNotIn("\x1b[", redirected.getvalue())
                    self.assertNotIn("Equivalent command:", redirected.getvalue())
                    paths = sorted((workspace / "runs").glob("*/run.json"))[-2:]
                    records = [json.loads(path.read_text()) for path in paths]
                    self.assertEqual(records[0]["options"], records[1]["options"])
                    for path in paths:
                        self.assertNotIn("\x1b", path.read_text())
                        self.assertNotIn("\x1b", (path.parent / "summary.md").read_text())

    def test_failed_interactive_report_has_no_equivalent_command(self) -> None:
        """Avoid suggesting a successful replay after a report has failed."""
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            create_workspace(workspace)
            output = StringIO()
            with redirect_stdout(output), \
                    patch("main._select_workspace_interactively", return_value=str(workspace)), \
                    patch("main._select_overlay_workspaces_interactively", return_value=[]), \
                    patch("main._select_submission_interactively", return_value=["missing"]):
                with self.assertRaises(ValueError):
                    main.main(["report", "--skip-code-analyzer"])
            self.assertNotIn("Equivalent command:", output.getvalue())

    def test_standalone_similarity_success_and_failure_are_recorded(self) -> None:
        """Archive standalone analysis output and retain subsequent execution errors."""
        def analyze_fixture(input_root: Path, output_path: Path) -> str:
            """Supply a deterministic analyzer result for a prepared input directory.

            :param input_root: Existing source-only input directory.
            :param output_path: Analyzer report destination.
            :return: Minimal analyzer output used to verify history integration.
            """
            self.assertTrue(input_root.is_dir())
            output_path.write_text("No matching submissions.\n")
            return "No matching submissions.\n"

        with tempfile.TemporaryDirectory() as directory, redirect_stdout(StringIO()):
            workspace = Path(directory)
            create_workspace(workspace)
            arguments = ["analyze-similarity", "--workspace", str(workspace),
                         "--code-analyzer", str(workspace / "analyzer.cpp")]
            with patch("main.SimilarityAnalyzer.run", side_effect=analyze_fixture):
                self.assertEqual(main.main(arguments), 0)
            with patch("main.SimilarityAnalyzer.run", side_effect=RuntimeError("analysis failed")):
                with self.assertRaisesRegex(RuntimeError, "analysis failed"):
                    main.main(arguments)
            paths = sorted((workspace / "runs").glob("*/run.json"))
            self.assertEqual([json.loads(path.read_text())["status"] for path in paths], ["completed", "failed"])
            self.assertIn("No matching submissions.", (paths[0].parent / "similarity-report.txt").read_text())


if __name__ == "__main__":
    unittest.main()

"""Tests for the command-line orchestration layer."""

from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
import json
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

import main
from core.report_index import ReportIndexResult
from core.submission_importer import ExistingImportConflict
from core.teacher_importer import TeacherImporter


class CommandOutputPolicyTests(unittest.TestCase):
    """Verify shared command reconstruction and terminal color behavior."""

    def test_workspace_selection_uses_relative_paths_and_shows_alias(self) -> None:
        """Keep workspace choices compact while documenting their display alias."""
        with tempfile.TemporaryDirectory() as directory:
            current = Path(directory)
            workspace = current / "grading-workspaces" / "milestone2"
            workspace.mkdir(parents=True)
            output = StringIO()
            with patch("main.Path.cwd", return_value=current), \
                    patch("builtins.input", return_value="1"), \
                    redirect_stdout(output):
                selected = main._select_workspace_numbered([workspace])

        self.assertEqual(selected, str(workspace))
        prompt = output.getvalue()
        self.assertIn("<grading-workspaces/milestone2>", prompt)
        self.assertIn("<workspace-path>/", prompt)
        self.assertNotIn(str(workspace), prompt)

    def test_equivalent_command_shell_quotes_values(self) -> None:
        """Ensure interactive command output remains safe to paste in a shell."""
        output = StringIO()
        with redirect_stdout(output):
            main._print_equivalent_command([
                main._python_executable(), "main.py", "report", "--workspace", "workspace with spaces",
            ])
        self.assertEqual(
            output.getvalue().strip(),
            f"Equivalent command: {main._python_executable()} main.py report "
            "--workspace 'workspace with spaces'",
        )

    def test_equivalent_command_uses_active_python_executable(self) -> None:
        """Ensure virtual-environment interpreter paths are preserved in output."""
        output = StringIO()
        with patch("main.sys.executable", "/tmp/venv/bin/python"), \
                redirect_stdout(output):
            main._print_analyze_command("workspace", [], None)
        self.assertTrue(
            output.getvalue().startswith(
                "Equivalent command: /tmp/venv/bin/python main.py analyze-similarity"
            )
        )

    def test_colorization_respects_no_color(self) -> None:
        """Ensure terminal color can be disabled without changing text content."""
        with patch("main.sys.stdout.isatty", return_value=True):
            with patch.dict(os.environ, {"NO_COLOR": "1"}):
                self.assertEqual(main._colorize("warning", "yellow"), "warning")

    def test_analyze_equivalent_command_includes_overlay_workspaces(self) -> None:
        """Ensure resubmission overlays remain in the copyable command."""
        output = StringIO()
        with redirect_stdout(output):
            main._print_analyze_command(
                "original workspace",
                ["resubmissions", "additional submissions"],
                Path("CodeAnalyzer/CodeAnalyzer.cpp"),
            )
        self.assertEqual(
            output.getvalue().strip(),
            f"Equivalent command: {main._python_executable()} main.py analyze-similarity "
            "--workspace 'original workspace' --overlay-workspace resubmissions "
            "--overlay-workspace 'additional submissions' "
            "--code-analyzer CodeAnalyzer/CodeAnalyzer.cpp",
        )

    def test_analyze_parser_accepts_repeated_overlay_workspaces(self) -> None:
        """Parse multiple overlay workspaces in their precedence order."""
        args = main._analyze_parser().parse_args([
            "--workspace", "original",
            "--overlay-workspace", "resubmissions",
            "--overlay-workspace", "additional",
        ])
        self.assertEqual(args.overlay_workspaces, ["resubmissions", "additional"])

    @patch("main._existing_workspaces", return_value=[Path("resubmissions"), Path("additional")])
    @patch("builtins.input", return_value="1,2")
    def test_interactive_overlay_selection_preserves_precedence(
        self, input_mock, existing_workspaces_mock
    ) -> None:
        """Collect comma-separated overlay workspaces in entered order."""
        self.assertEqual(
            main._select_overlay_workspaces_interactively("original"),
            ["resubmissions", "additional"],
        )
        input_mock.assert_called_once_with(
            "Overlay workspace numbers (blank for none): "
        )

    def test_main_without_arguments_uses_interactive_legacy_workflow(self) -> None:
        """Ensure the legacy workflow has a no-argument interactive entry point."""
        with patch("main.sys.stdin.isatty", return_value=True), \
                patch("main.sys.stdout.isatty", return_value=True), \
                patch("builtins.input", side_effect=["milestone2-hugh", "fetch"]), \
                patch("main._run_legacy_workflow", return_value=0) as run_workflow:
            self.assertEqual(main.main([]), 0)
        run_workflow.assert_called_once_with(
            ["milestone2-hugh", "--fetch"], interactive=True
        )


class CreateWorkspaceTests(unittest.TestCase):
    """Verify the public workspace-creation command delegates correctly."""

    @patch("builtins.input", return_value="")
    def test_create_workspace_creates_empty_layout(self, input_mock) -> None:
        """Ensure initialization creates directories and workspace metadata."""
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "workspace"
            with patch("main._select_identifier_file_interactively", return_value=None):
                status = main.create_workspace(["--output", str(output)])
            self.assertEqual(status, 0)
            for name in ("raw", "students", "build-workspaces", "runs", "references"):
                self.assertTrue((output / name).is_dir())
            metadata = json.loads((output / "workspace.json").read_text(encoding="utf-8"))
            self.assertIsNone(metadata["milestone"])

    @patch("builtins.input", return_value="")
    def test_create_workspace_records_identifier_file_without_copying(self, input_mock) -> None:
        """Ensure a supplied identifier mapping is recorded without copying it."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "workspace"
            identifier_file = root / "students.csv"
            identifier_file.write_text(
                "submission_identifier,human_readable_name\n"
                "Doe_123,Doe Jane\n",
                encoding="utf-8",
            )

            self.assertEqual(
                main.create_workspace([
                    "--output", str(output),
                    "--identifier-file", str(identifier_file),
                ]),
                0,
            )

            metadata = json.loads((output / "workspace.json").read_text(encoding="utf-8"))
            self.assertEqual(metadata["identifier_file"], str(identifier_file.resolve()))
            self.assertFalse((output / "submission-identifiers.csv").exists())
            self.assertEqual(main.load_submission_names(output), {"Doe_123": "Doe Jane"})

    def test_load_submission_names_falls_back_to_parent_workspace_mapping(self) -> None:
        """Ensure sibling workspaces can share a parent identifier mapping."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "grading-workspaces" / "m2-revision"
            workspace.mkdir(parents=True)
            (workspace / "workspace.json").write_text("{}", encoding="utf-8")
            (workspace.parent / "submission-identifiers.csv").write_text(
                "submission_identifier,human_readable_name\n"
                "student_123,Student Example\n",
                encoding="utf-8",
            )

            self.assertEqual(
                main.load_submission_names(workspace),
                {"student_123": "Student Example"},
            )

    @patch("main.create_workspace", return_value=0)
    def test_main_dispatches_create_workspace(self, create_workspace) -> None:
        """Ensure the new command does not enter the legacy parser."""
        self.assertEqual(main.main(["create-workspace"]), 0)
        create_workspace.assert_called_once_with([])


class TeacherImportTests(unittest.TestCase):
    """Verify teacher ZIP contents are imported into workspace references."""

    def test_import_teacher_zip_extracts_template_and_references(self) -> None:
        """Ensure the nested template and other teacher files are preserved."""
        from zipfile import ZipFile

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "workspace"
            workspace.mkdir()
            (workspace / "workspace.json").write_text("{}", encoding="utf-8")
            teacher_zip = root / "teacher.zip"
            template_bytes = root / "template.zip"
            cmake_file = root / "CMakeLists.txt"
            cmake_file.write_text("project(test)", encoding="utf-8")
            with ZipFile(template_bytes, "w") as template:
                template.writestr("CMakeLists.txt", "project(test)")
                template.writestr("notes.grader-ignore", "ignored")
            with ZipFile(teacher_zip, "w") as teacher:
                teacher.write(template_bytes, "student-template.zip")
                teacher.writestr("solution.cpp", "int main() {}")

            result = TeacherImporter(
                teacher_zip, workspace, "student-template.zip", cmake_file
            ).import_teacher_archive()
            self.assertEqual(result.template_files, ("CMakeLists.txt",))
            self.assertEqual(result.reference_files, ("solution.cpp",))
            self.assertTrue((workspace / "raw" / "teacher.zip").is_file())
            self.assertTrue((workspace / "references/template/CMakeLists.txt").is_file())
            self.assertTrue((workspace / "references/teacher/solution.cpp").is_file())

    def test_import_teacher_zip_accepts_template_without_cmake(self) -> None:
        """Import the teacher template even when its fixed format omits CMake."""
        from zipfile import ZipFile

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "workspace"
            workspace.mkdir()
            (workspace / "workspace.json").write_text("{}", encoding="utf-8")
            teacher_zip = root / "teacher.zip"
            template_bytes = root / "template.zip"
            cmake_file = root / "CMakeLists.txt"
            cmake_file.write_text("project(test)", encoding="utf-8")
            with ZipFile(template_bytes, "w") as template:
                template.writestr("README.md", "template")
            with ZipFile(teacher_zip, "w") as teacher:
                teacher.write(template_bytes, "student-template.zip")

            result = TeacherImporter(
                teacher_zip, workspace, "student-template.zip", cmake_file
            ).import_teacher_archive()
            self.assertEqual(result.template_files, ("README.md", "CMakeLists.txt"))
            self.assertTrue((workspace / "references/template/README.md").is_file())
            self.assertEqual(
                (workspace / "references/template/CMakeLists.txt").read_text(encoding="utf-8"),
                "project(test)",
            )

    @patch("main.import_teacher_zip", return_value=0)
    def test_main_dispatches_teacher_import(self, import_teacher_zip) -> None:
        """Ensure the teacher import command reaches its command handler."""
        self.assertEqual(main.main(["import-teacher-zip"]), 0)
        import_teacher_zip.assert_called_once_with([])


class ConsolidatedImportCommandTests(unittest.TestCase):
    """Verify the consolidated import command tree and pending workflow."""

    @patch("main.import_teacher_zip", return_value=0)
    def test_main_dispatches_instructor_files_import(self, import_teacher_zip) -> None:
        """Route instructor-files to the existing teacher importer handler."""
        self.assertEqual(main.main(["import", "instructor-files"]), 0)
        import_teacher_zip.assert_called_once_with(
            [],
            command_path=("import", "instructor-files"),
            operation_name="import-instructor-files",
        )

    @patch("main.import_submissions", return_value=0)
    def test_main_dispatches_multiple_canvas_submissions_import(
        self, import_submissions
    ) -> None:
        """Route the bulk Canvas source to the submission importer handler."""
        self.assertEqual(
            main.main([
                "import",
                "student-submissions",
                "multiple-canvas-submissions",
            ]),
            0,
        )
        import_submissions.assert_called_once_with(
            [],
            command_path=(
                "import",
                "student-submissions",
                "multiple-canvas-submissions",
            ),
            operation_name="import-student-submissions-multiple-canvas-submissions",
        )

    def test_single_canvas_submission_is_visible_but_not_implemented(self) -> None:
        """Expose the planned single-submission source with an actionable status."""
        output = StringIO()
        with redirect_stderr(output):
            status = main.main([
                "import",
                "student-submissions",
                "single-canvas-submission",
            ])
        self.assertEqual(status, 2)
        self.assertIn("not implemented yet", output.getvalue())

    @patch("main.sys.stdin.isatty", return_value=False)
    @patch("main.sys.stdout.isatty", return_value=False)
    @patch("builtins.input", return_value="2")
    def test_import_object_menu_has_numbered_non_tty_fallback(
        self, input_mock, _stdout_isatty, _stdin_isatty
    ) -> None:
        """Keep the import object selector usable without questionary."""
        self.assertEqual(
            main._select_import_object_interactively(), "student-submissions"
        )
        input_mock.assert_called_once_with("Selection number: ")

    def test_import_parser_exposes_nested_submission_sources(self) -> None:
        """Describe both planned and implemented student import sources."""
        parsed = main._import_parser().parse_args([
            "student-submissions",
            "single-canvas-submission",
        ])
        self.assertEqual(parsed.object_type, "student-submissions")
        self.assertEqual(parsed.submission_type, "single-canvas-submission")

    def test_import_parser_accepts_existing_submission_policy(self) -> None:
        """Expose the non-interactive collision policy option."""
        parsed = main._import_submissions_parser().parse_args([
            "--existing", "new", "--cmake-file", "BuildLists.txt",
        ])
        self.assertEqual(parsed.existing_policy, "new")
        self.assertEqual(parsed.cmake_file, "BuildLists.txt")

    def test_student_import_treats_teacher_template_cmake_as_instructor_file(self) -> None:
        """Keep teacher CMake support separate from student required files."""
        from zipfile import ZipFile

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "workspace"
            (workspace / "references/template").mkdir(parents=True)
            (workspace / "workspace.json").write_text("{}", encoding="utf-8")
            (workspace / "references/template/CMakeLists.txt").write_text(
                "project(template)", encoding="utf-8"
            )
            archive_path = root / "submissions.zip"
            with ZipFile(archive_path, "w") as archive:
                archive.writestr("alice_101_submission.cpp", "student")
                archive.writestr("alice_101_CMakeLists.txt", "student copy")

            with redirect_stdout(StringIO()):
                status = main.import_submissions([
                    "--workspace", str(workspace),
                    "--student-canvas-submissions", str(archive_path),
                    "--required-file", "submission.cpp",
                    "--optional-file", "README.md",
                ])

            self.assertEqual(status, 0)
            metadata = json.loads(
                (workspace / "students/alice_101/submission_metadata.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(metadata["student_files"], ["submission.cpp"])
            self.assertEqual(
                metadata["ignored_instructor_files"],
                ["alice_101_CMakeLists.txt"],
            )

    @patch("main.sys.stdin.isatty", return_value=False)
    @patch("main.sys.stdout.isatty", return_value=False)
    @patch("builtins.input", return_value="3")
    def test_existing_import_menu_explains_affected_files(
        self, _input_mock, _stdout_isatty, _stdin_isatty
    ) -> None:
        """Show implications and files before selecting add-new behavior."""
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            student = workspace / "students/alice_101"
            existing_file = student / "src-files/submission.cpp"
            existing_file.parent.mkdir(parents=True)
            existing_file.write_text("old", encoding="utf-8")
            conflict = ExistingImportConflict(
                "alice_101", student, (existing_file,)
            )
            output = StringIO()
            with redirect_stdout(output):
                policy = main._select_existing_import_policy(
                    workspace, [conflict], workspace / "raw/submissions.zip"
                )
        self.assertEqual(policy, "new")
        self.assertIn("Override replaces", output.getvalue())
        self.assertIn("students/alice_101/src-files/submission.cpp", output.getvalue())

    def test_import_equivalent_command_uses_canonical_nested_path(self) -> None:
        """Reconstruct the new bulk-import command with shell-safe values."""
        output = StringIO()
        with redirect_stdout(output):
            main._print_import_command(
                "workspace with spaces",
                "bulk submissions.zip",
                ["submission.cpp"],
                ["README.md"],
                ["student_123"],
                (
                    "import",
                    "student-submissions",
                    "multiple-canvas-submissions",
                ),
            )
        self.assertEqual(
            output.getvalue().strip(),
            f"Equivalent command: {main._python_executable()} main.py import "
            "student-submissions multiple-canvas-submissions --workspace "
            "'workspace with spaces' --student-canvas-submissions "
            "'bulk submissions.zip' --required-file submission.cpp "
            "--optional-file README.md "
            "--submission student_123",
        )

    def test_import_object_menu_uses_keyboard_selector_in_a_tty(self) -> None:
        """Use questionary's arrow selector when an interactive terminal exists."""
        class FakeQuestionary:
            @staticmethod
            def Choice(label, value):
                return (label, value)

            @staticmethod
            def select(prompt, choices):
                self.assertEqual(prompt, "What would you like to import?")
                self.assertEqual(choices[1][1], "student-submissions")
                return type("Prompt", (), {"ask": lambda _self: "student-submissions"})()

        with patch.dict(sys.modules, {"questionary": FakeQuestionary}), \
                patch("main.sys.stdin.isatty", return_value=True), \
                patch("main.sys.stdout.isatty", return_value=True):
            self.assertEqual(
                main._select_import_object_interactively(), "student-submissions"
            )

    @patch("main.report", return_value=0)
    def test_main_dispatches_report_command(self, report) -> None:
        """Ensure the explicit report command bypasses legacy flag parsing."""
        self.assertEqual(main.main(["report", "milestone2-hugh"]), 0)
        report.assert_called_once_with(["milestone2-hugh"])

    @patch("main.analyze", return_value=0)
    def test_main_dispatches_analyze_command(self, analyze) -> None:
        """Ensure the standalone analyzer command bypasses legacy parsing."""
        self.assertEqual(
            main.main(["analyze-similarity", "--workspace", "workspace"]), 0
        )
        analyze.assert_called_once_with(["--workspace", "workspace"])

    @patch("main.report_index", return_value=0)
    def test_main_dispatches_generate_index_report_command(self, report_index) -> None:
        """Ensure the generate-index-report command reaches its handler."""
        self.assertEqual(
            main.main(["generate-index-report", "--workspace", "workspace"]), 0
        )
        report_index.assert_called_once_with(["--workspace", "workspace"])

    @patch("main.create_report_index", return_value=ReportIndexResult(Path("index"), ()))
    @patch("main._select_workspace_interactively", return_value="selected-workspace")
    def test_report_index_selects_workspace_interactively(
        self, select_workspace, create_index
    ) -> None:
        """Ensure the index command prompts when no workspace is supplied."""
        self.assertEqual(main.report_index([]), 0)
        select_workspace.assert_called_once_with()
        create_index.assert_called_once_with("selected-workspace", None)

    @patch("main.runtime_log_index", return_value=0)
    def test_main_dispatches_runtime_log_index_command(self, runtime_log_index) -> None:
        """Ensure the runtime log index command reaches its handler."""
        self.assertEqual(main.main(["generate-index-runtime-log"]), 0)
        runtime_log_index.assert_called_once_with([])

    @patch("main.buildtime_log_index", return_value=0)
    def test_main_dispatches_buildtime_log_index_command(self, buildtime_log_index) -> None:
        """Ensure the buildtime log index command reaches its handler."""
        self.assertEqual(main.main(["generate-index-buildtime"]), 0)
        buildtime_log_index.assert_called_once_with([])

    @patch("main.create_file_index", return_value=ReportIndexResult(Path("index"), ()))
    def test_generate_index_accepts_filepath(self, create_index) -> None:
        """Ensure the general index command passes through a requested path."""
        self.assertEqual(
            main.generate_index(["--workspace", "workspace", "--file", "notes.md"]), 0
        )
        create_index.assert_called_once_with("workspace", "notes.md", None)

    @patch("main.create_file_index", return_value=ReportIndexResult(Path("index"), ()))
    def test_generate_index_accepts_multiple_filepaths(self, create_index) -> None:
        """Ensure repeated file options are passed to the index creator together."""
        self.assertEqual(
            main.generate_index([
                "--workspace", "workspace", "--file", "notes.md",
                "--file", "overrides.json",
            ]), 0
        )
        create_index.assert_called_once_with(
            "workspace", ["notes.md", "overrides.json"], None
        )

    @patch("main.create_file_index", return_value=ReportIndexResult(Path("index"), ()))
    def test_generate_index_accepts_grouped_multiple_filepaths(self, create_index) -> None:
        """Ensure grouped multi-file indexing reaches the index creator."""
        self.assertEqual(
            main.generate_index([
                "--workspace", "workspace", "--file", "notes.md",
                "--file", "overrides.json", "--group-by-submission",
            ]), 0
        )
        create_index.assert_called_once_with(
            "workspace", ["notes.md", "overrides.json"], None,
            "identifier", False, True,
        )

    def test_index_file_choices_include_student_comments(self) -> None:
        """Offer generated student comments in the interactive index choices."""
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "workspace"
            (workspace / "students" / "student01").mkdir(parents=True)
            (workspace / "workspace.json").write_text("{}", encoding="utf-8")

            choices = main._index_file_choices(workspace)

            self.assertIn("comments.md", choices)


class RubricCommandTests(unittest.TestCase):
    """Verify checklist generation and aggregate comment compilation commands."""

    def test_legacy_checklist_notes_are_migrated_once(self) -> None:
        """Copy legacy checklist notes into notes.txt without overwriting it."""
        with tempfile.TemporaryDirectory() as directory:
            student_root = Path(directory) / "student01"
            student_root.mkdir()
            checklist = student_root / "rubric-checklist.md"
            checklist.write_text(
                "# Rubric Checklist\n\n"
                "## Overall TA Notes\n\n"
                "Legacy overall note.\n",
                encoding="utf-8",
            )

            notes_path = main._ensure_student_notes_file(student_root, checklist)

            self.assertEqual(notes_path.read_text(encoding="utf-8"), "Legacy overall note.\n")
            notes_path.write_text("New note.\n", encoding="utf-8")
            self.assertEqual(
                main._ensure_student_notes_file(student_root, checklist),
                notes_path,
            )
            self.assertEqual(notes_path.read_text(encoding="utf-8"), "New note.\n")

    def test_overwriting_checklist_preserves_independent_notes(self) -> None:
        """Keep manual notes unchanged when the rubric checklist is regenerated."""
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "workspace"
            references = workspace / "references"
            student_root = workspace / "students" / "student01"
            references.mkdir(parents=True)
            student_root.mkdir(parents=True)
            (workspace / "workspace.json").write_text("{}", encoding="utf-8")
            (student_root / "submission_metadata.json").write_text(
                json.dumps({"identifier": "student01"}), encoding="utf-8"
            )
            rubric = references / "rubric.txt"
            rubric.write_text(
                "group: Root | sum\n"
                "  rule: R-01 | Missing requirement | deduction=2\n"
                "    comment_if: applied\n"
                "      > Missing requirement.\n",
                encoding="utf-8",
            )
            notes_path = student_root / "notes.txt"
            notes_path.write_text("Manual notes must survive.\n", encoding="utf-8")

            self.assertEqual(
                main.main([
                    "generate-rubric-checklists",
                    "--workspace", str(workspace),
                    "--rubric", str(rubric),
                    "--overwrite",
                ]),
                0,
            )

            self.assertEqual(
                notes_path.read_text(encoding="utf-8"),
                "Manual notes must survive.\n",
            )

    def test_create_notes_override_replaces_existing_notes(self) -> None:
        """Replace an existing notes file only when explicitly requested."""
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "workspace"
            references = workspace / "references"
            student_root = workspace / "students" / "student01"
            references.mkdir(parents=True)
            student_root.mkdir(parents=True)
            (workspace / "workspace.json").write_text("{}", encoding="utf-8")
            (student_root / "submission_metadata.json").write_text(
                json.dumps({"identifier": "student01"}), encoding="utf-8"
            )
            rubric = references / "rubric.txt"
            rubric.write_text(
                "group: Root | sum\n"
                "  rule: R-01 | Missing requirement | deduction=2\n"
                "    comment_if: applied\n"
                "      > Missing requirement.\n",
                encoding="utf-8",
            )
            notes_path = student_root / "notes.txt"
            notes_path.write_text("Manual notes.\n", encoding="utf-8")

            self.assertEqual(
                main.main([
                    "generate-rubric-checklists",
                    "--workspace", str(workspace),
                    "--rubric", str(rubric),
                    "--create-notes",
                    "--existing", "override",
                ]),
                0,
            )

            self.assertEqual(notes_path.read_text(encoding="utf-8"), "")

    def test_checklist_parser_exposes_notes_and_existing_options(self) -> None:
        """Expose explicit notes creation and importer-style conflict policy."""
        parsed = main._checklist_parser().parse_args([
            "--create-notes", "--existing", "new",
        ])

        self.assertTrue(parsed.create_notes)
        self.assertEqual(parsed.existing_policy, "new")

    @patch("builtins.input", return_value="y")
    def test_interactive_notes_selection_can_enable_generation(self, input_mock) -> None:
        """Allow the terminal prompt to enable notes-file generation."""
        self.assertTrue(main._select_create_notes_interactively())
        input_mock.assert_called_once_with("Create notes.txt files? [y/N]: ")

    @patch("builtins.input", return_value="y")
    def test_interactive_comments_selection_can_include_incomplete_checklists(
        self, input_mock
    ) -> None:
        """Allow interactive comment compilation to include unfinished work."""
        self.assertTrue(
            main._confirm_incomplete_checklists_interactively(["student01"])
        )
        input_mock.assert_called_once_with(
            "Compile comments with incomplete checklists? [y/N]: "
        )

    def test_comments_parser_has_no_custom_output_path(self) -> None:
        """Keep comment generation anchored to the workspace summary layout."""
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            main._comments_parser().parse_args(["--output", "custom.md"])

    def test_generate_checklists_and_comments(self) -> None:
        """Create an editable checklist and compile its completed comments."""
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "workspace"
            references = workspace / "references"
            student_root = workspace / "students" / "student01"
            references.mkdir(parents=True)
            student_root.mkdir(parents=True)
            (workspace / "workspace.json").write_text("{}", encoding="utf-8")
            (student_root / "submission_metadata.json").write_text(
                json.dumps({"identifier": "student01"}), encoding="utf-8"
            )
            rubric = references / "rubric.txt"
            rubric.write_text(
                "rubric: root | Root\n"
                "  rubric-section: requirements | Requirements | sum\n"
                "    rule: R-01 | Missing requirement | deduction=2\n"
                "      comment_if: applied\n"
                "        > Please address the missing requirement.\n",
                encoding="utf-8",
            )

            self.assertEqual(
                main.main([
                    "generate-rubric-checklists",
                    "--workspace", str(workspace),
                    "--rubric", str(rubric),
                    "--create-notes",
                ]),
                0,
            )
            checklist = student_root / "rubric-checklist.md"
            self.assertTrue(checklist.is_file())
            checklist_text = checklist.read_text(encoding="utf-8")
            self.assertIn(
                f"> [Source rubric]({rubric.resolve()})", checklist_text
            )
            self.assertIn("[**root.requirements.R-01**]", checklist_text)
            self.assertFalse((references / "rubric-comments.md").exists())
            self.assertIn("Overall notes: [notes.txt](notes.txt)", checklist_text)
            self.assertTrue((student_root / "notes.txt").is_file())
            self.assertNotIn("## Overall TA Notes", checklist_text)
            (student_root / "notes.txt").write_text(
                "Final review complete.\n", encoding="utf-8"
            )
            checklist.write_text(
                checklist_text
                .replace("- [ ] Section complete", "- [x] Section complete")
                .replace("[ ] [**root.requirements.R-01**]", "[x] [**root.requirements.R-01**]"),
                encoding="utf-8",
            )
            (workspace / "comments.md").write_text(
                "# Compiled Rubric Comments\n\nLegacy output.\n",
                encoding="utf-8",
            )
            self.assertEqual(
                main.main([
                    "generate-comments",
                    "--workspace", str(workspace),
                    "--rubric", str(rubric),
                ]),
                0,
            )
            summary = (workspace / "comments-summary.md").read_text(encoding="utf-8")
            self.assertIn("student01", summary)
            self.assertIn("-2", summary)
            self.assertIn(
                "[Open comments](students/student01/comments.md)",
                summary,
            )
            comments = (student_root / "comments.md").read_text(encoding="utf-8")
            self.assertIn("Please address the missing requirement.", comments)
            self.assertTrue((workspace / "comments-state.json").is_file())
            self.assertFalse((workspace / "comments.md").exists())
            run_directories = sorted((workspace / "runs").glob("*-generate-comments"))
            self.assertEqual(len(run_directories), 1)
            self.assertTrue(
                (run_directories[0] / "legacy/comments.md").is_file()
            )

    def test_comment_summary_accumulates_students_and_history(self) -> None:
        """Retain prior students while replacing only selected comment rows."""
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "workspace"
            references = workspace / "references"
            references.mkdir(parents=True)
            (workspace / "workspace.json").write_text("{}", encoding="utf-8")
            rubric = references / "rubric.txt"
            rubric.write_text(
                "rubric: root | Root\n"
                "  rubric-section: output | Output | sum(cap=3)\n"
                "    rule: R-01 | Missing output | deduction=2\n"
                "      comment_if: applied\n"
                "        > Missing output.\n"
                "    rule: R-02 | Wrong output | deduction=2\n"
                "      comment_if: applied\n"
                "        > Wrong output.\n",
                encoding="utf-8",
            )
            for identifier in ("student01", "student02"):
                student_root = workspace / "students" / identifier
                student_root.mkdir(parents=True)
                (student_root / "submission_metadata.json").write_text(
                    json.dumps({"identifier": identifier}), encoding="utf-8"
                )

            self.assertEqual(
                main.main([
                    "generate-rubric-checklists",
                    "--workspace", str(workspace),
                    "--rubric", str(rubric),
                    "--create-notes",
                ]),
                0,
            )
            for identifier in ("student01", "student02"):
                checklist_path = (
                    workspace / "students" / identifier / "rubric-checklist.md"
                )
                checklist = checklist_path.read_text(encoding="utf-8")
                checklist_path.write_text(
                    checklist
                    .replace("- [ ] Section complete", "- [x] Section complete")
                    .replace("[ ] [**root.output.R-01**]", "[x] [**root.output.R-01**]")
                    .replace("[ ] [**root.output.R-02**]", "[x] [**root.output.R-02**]"),
                    encoding="utf-8",
                )

            self.assertEqual(
                main.main([
                    "generate-comments",
                    "--workspace", str(workspace),
                    "--rubric", str(rubric),
                ]),
                0,
            )
            first_summary = (workspace / "comments-summary.md").read_text()
            self.assertEqual(first_summary.count("[Open comments]"), 2)
            self.assertIn("-3", first_summary)

            self.assertEqual(
                main.main([
                    "generate-comments",
                    "--workspace", str(workspace),
                    "--rubric", str(rubric),
                    "--submission", "student01",
                ]),
                0,
            )
            summary = (workspace / "comments-summary.md").read_text()
            self.assertEqual(summary.count("[Open comments]"), 2)
            state = json.loads((workspace / "comments-state.json").read_text())
            self.assertEqual(
                [row["submission"] for row in state["rows"]],
                ["student01", "student02"],
            )
            self.assertEqual(len(state["history"]), 2)
            self.assertIn("student01", state["history"][1]["submissions"])
            self.assertTrue(
                all(
                    (path / "summary.md").is_file()
                    for path in sorted((workspace / "runs").glob("*-generate-comments"))
                )
            )


class WorkspaceReportTests(unittest.TestCase):
    """Verify reporting prepares isolated teacher-template build workspaces."""

    @patch("builtins.input", return_value="")
    def test_import_all_selection_omits_explicit_submission_options(self, input_mock) -> None:
        """Ensure choosing all submissions is represented without a filter."""
        self.assertIsNone(main._select_import_submissions(["student_1"], None))
        input_mock.assert_called_once_with("Import all submissions? [Y/n]: ")

    def test_submission_import_can_select_one_archive_group(self) -> None:
        """Ensure an explicit selection excludes other archive submissions."""
        from core.submission_importer import SubmissionImporter
        from zipfile import ZipFile

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "workspace"
            archive_path = root / "submissions.zip"
            with ZipFile(archive_path, "w") as archive:
                archive.writestr("student_1_student.cpp", "one")
                archive.writestr("student_2_student.cpp", "two")

            result = SubmissionImporter(
                archive_path,
                workspace,
                required_filename="student.cpp",
                selected_submissions=["student_1"],
            ).import_submissions()

            self.assertEqual([item.identifier for item in result.submissions], ["student_1"])
            self.assertTrue((workspace / "students/student_1/src-files/student.cpp").is_file())
            self.assertFalse((workspace / "students/student_2").exists())

    def test_submission_identifier_ignores_late_and_later_metadata(self) -> None:
        """Ensure identifiers retain only the student name and first number."""
        from core.submission_importer import SubmissionImporter

        importer = SubmissionImporter(
            "submissions.zip",
            "workspace",
            required_filename="HashTable.cpp",
        )

        self.assertEqual(
            importer._internal_name("Doe_Jane_123_456_[LATE]_HashTable.cpp"),
            "Doe_Jane_123",
        )
        self.assertEqual(
            importer._internal_name("Doe_Jane_[LATE]_123_456_HashTable.cpp"),
            "Doe_Jane_123",
        )
        self.assertEqual(
            importer._directory_group_key("Doe_Jane_123 [LATE]"),
            "Doe_Jane_123",
        )
        self.assertEqual(
            importer._internal_name("Doe_Jane_123_LATE_HashTable.cpp"),
            "Doe_Jane_123",
        )

    def test_method_search_parses_cpp_structure(self) -> None:
        """Recognize implementations without matching comments or strings."""
        from core.workspace_reporter import WorkspaceReporter

        with tempfile.TemporaryDirectory() as directory:
            source_file = Path(directory) / "student.cpp"
            source_file.write_text(
                """
                class Widget {
                public:
                    int inlineMethod(
                        int value
                    ) const { return value; }
                };

                // Widget::commentOnly() should not count.
                const char* text = "Widget::stringOnly()";
                int Widget ::
                    splitDefinition(int value)
                    { return value; }
                """,
                encoding="utf-8",
            )

            matches = WorkspaceReporter._parse_cpp_methods([source_file])

            self.assertIn(("Widget", "inlineMethod"), matches)
            self.assertIn(("Widget", "splitDefinition"), matches)
            self.assertNotIn(("Widget", "commentOnly"), matches)
            self.assertNotIn(("Widget", "stringOnly"), matches)

    def test_method_search_requires_an_implementation_body(self) -> None:
        """Exclude declarations and special member declarations from method findings."""
        from core.workspace_reporter import WorkspaceReporter

        with tempfile.TemporaryDirectory() as directory:
            source_file = Path(directory) / "widget.cpp"
            source_file.write_text(
                """
                class Widget {
                public:
                    int declarationOnly(int value) const;
                    virtual int pureVirtual() = 0;
                    int defaulted() = default;
                    int deleted() = delete;
                    int inlineImplementation(int value) const { return value; }
                };

                int Widget::outOfLineImplementation(int value) {
                    return value;
                }
                """,
                encoding="utf-8",
            )

            matches = WorkspaceReporter._parse_cpp_methods([source_file])

            self.assertNotIn(("Widget", "declarationOnly"), matches)
            self.assertNotIn(("Widget", "pureVirtual"), matches)
            self.assertNotIn(("Widget", "defaulted"), matches)
            self.assertNotIn(("Widget", "deleted"), matches)
            self.assertIn(("Widget", "inlineImplementation"), matches)
            self.assertIn(("Widget", "outOfLineImplementation"), matches)

    def test_method_header_does_not_include_previous_implementation(self) -> None:
        """Keep one-line method documentation separate from prior method bodies."""
        from core.workspace_reporter import WorkspaceReporter

        with tempfile.TemporaryDirectory() as directory:
            source_file = Path(directory) / "hash_table.cpp"
            source_file.write_text(
                """
                int HashTable::getTable() {
                    return 0;
                }

                /** @brief Returns the number of buckets. */
                int HashTable::getSize() {
                    return 10;
                }
                """,
                encoding="utf-8",
            )

            header = WorkspaceReporter._method_header_content(
                [source_file], "HashTable", "getSize"
            )

            self.assertEqual(header, "/** @brief Returns the number of buckets. */")

    def test_method_documentation_report_groups_and_formats_evidence(self) -> None:
        """Summarize methods before grouped documentation evidence with line numbers."""
        from core.workspace_reporter import RuntimeDiffResult, WorkspaceReporter

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "workspace"
            workspace.mkdir()
            configuration = root / "milestone.json"
            configuration.write_text(
                json.dumps({
                    "methods": {
                        "Widget": {
                            "documented": {},
                            "bodyOnly": {},
                            "undocumented": {},
                            "absent": {},
                        }
                    }
                }),
                encoding="utf-8",
            )
            (workspace / "workspace.json").write_text(
                json.dumps({"milestone_configuration": str(configuration)}),
                encoding="utf-8",
            )
            build_root = workspace / "build-workspace"
            build_root.mkdir()
            source_file = build_root / "widget.cpp"
            source_file.write_text(
                """class Widget {
public:
    // Documents the method header.
    int documented(int value) {
        // Explains the method body.
        return value;
    }

    int bodyOnly() {
        /* Documents only the method body. */
        return 0;
    }

    int undocumented() {
        return 0;
    }
};
""",
                encoding="utf-8",
            )
            reporter = WorkspaceReporter(workspace)
            details = reporter._collect_legacy_details(build_root, ["widget.cpp"])
            report_path = workspace / "report.txt"
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text("", encoding="utf-8")
            reporter._write_report(
                report_path,
                {
                    "metadata": {"identifier": "student"},
                    "workspace_root": workspace,
                    "student_root": workspace / "student",
                    "build_root": build_root,
                    "build_log": workspace / "build.log",
                    "runtime_log": workspace / "runtime.log",
                    "criteria": [],
                    "legacy_details": details,
                    "workflow_flags": {},
                    "runtime_diff": RuntimeDiffResult(
                        "skipped",
                        workspace / "runtime-output.diff",
                        workspace / "runtime.log",
                        None,
                        "not run",
                    ),
                    "output_comparison": "not available",
                    "different_line_count": None,
                },
            )

            report = report_path.read_text(encoding="utf-8")
            methods_position = report.index("Methods\n-------")
            method_summary_position = report.index(
                "Overall method summary: 3 found, 1 missing."
            )
            missing_methods_position = report.index("MISSING METHODS")
            found_methods_position = report.index("FOUND METHODS")
            documentation_position = report.index(
                "Method Documentation\n--------------------"
            )
            documentation_summary_position = report.index(
                "Overall method documentation summary: 2 found, 2 missing."
            )
            found_documentation_position = report.index(
                "FOUND METHOD DOCUMENTATION"
            )
            missing_documentation_position = report.index(
                "MISSING METHOD DOCUMENTATION"
            )
            self.assertLess(methods_position, method_summary_position)
            self.assertLess(method_summary_position, missing_methods_position)
            self.assertLess(method_summary_position, found_methods_position)
            self.assertLess(missing_methods_position, found_methods_position)
            self.assertLess(documentation_position, documentation_summary_position)
            self.assertLess(documentation_summary_position, missing_documentation_position)
            self.assertLess(missing_documentation_position, found_documentation_position)
            self.assertIn("  Summary: 2 found, 2 missing.", report)
            self.assertIn("       METHOD HEADER (line 3):", report)
            self.assertIn(
                "         (line 5):\n           // Explains the method body.",
                report,
            )
            self.assertIn("       METHOD BODY DOCUMENTATION", report)
            self.assertIn("    2. Widget::absent", report)

    def test_method_documentation_omits_empty_subsection_labels(self) -> None:
        """Omit header and body subsection labels when no documentation exists."""
        from core.workspace_reporter import RuntimeDiffResult, WorkspaceReporter

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "workspace"
            workspace.mkdir()
            configuration = root / "milestone.json"
            configuration.write_text(
                json.dumps({"methods": {"Widget": {"undocumented": {}}}}),
                encoding="utf-8",
            )
            (workspace / "workspace.json").write_text(
                json.dumps({"milestone_configuration": str(configuration)}),
                encoding="utf-8",
            )
            build_root = workspace / "build-workspace"
            build_root.mkdir()
            (build_root / "widget.cpp").write_text(
                "class Widget { public: int undocumented() { return 0; } };\n",
                encoding="utf-8",
            )
            reporter = WorkspaceReporter(workspace)
            details = reporter._collect_legacy_details(build_root, ["widget.cpp"])
            report_path = workspace / "report.txt"
            reporter._write_report(
                report_path,
                {
                    "metadata": {"identifier": "student"},
                    "workspace_root": workspace,
                    "student_root": workspace / "student",
                    "build_root": build_root,
                    "build_log": workspace / "build.log",
                    "runtime_log": workspace / "runtime.log",
                    "criteria": [],
                    "legacy_details": details,
                    "workflow_flags": {},
                    "runtime_diff": RuntimeDiffResult(
                        "skipped",
                        workspace / "runtime-output.diff",
                        workspace / "runtime.log",
                        None,
                        "not run",
                    ),
                    "output_comparison": "not available",
                    "different_line_count": None,
                },
            )
            report = report_path.read_text(encoding="utf-8")
            documentation_section = report.split(
                "Method Documentation\n--------------------", 1
            )[1].split("Runtime Output Diff", 1)[0]
            self.assertIn("MISSING METHOD DOCUMENTATION", documentation_section)
            self.assertNotIn("METHOD HEADER", documentation_section)
            self.assertNotIn("METHOD BODY DOCUMENTATION", documentation_section)

    def test_expected_output_classifies_exact_blank_line_and_content_differences(self) -> None:
        """Classify generatedOutputFile.txt against the TA reference by difference type."""
        from core.workspace_reporter import WorkspaceReporter

        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "workspace"
            reference_root = workspace / "references/teacher"
            reference_root.mkdir(parents=True)
            (workspace / "workspace.json").write_text("{}", encoding="utf-8")
            (reference_root / "expected-output.txt").write_text(
                "first\nsecond\n", encoding="utf-8"
            )
            reporter = WorkspaceReporter(workspace)

            self.assertTrue(
                reporter._check_expected_output(
                    "first\nsecond\n\n\n"
                ).startswith("newline diff (")
            )
            self.assertTrue(
                reporter._check_expected_output(
                    "first\nsecond\n"
                ).startswith("exact match (")
            )
            self.assertTrue(
                reporter._check_expected_output(
                    "first\nchanged\n"
                ).startswith("manual review (1 differing line):")
            )
            (reference_root / "expected-output.txt").write_text(
                "First second\n", encoding="utf-8"
            )
            self.assertTrue(
                reporter._check_expected_output(
                    "first   second\n"
                ).startswith("case diff, whitespace diff (0 differing lines):")
            )

    def test_report_writes_runtime_diff_and_summary_link(self) -> None:
        """Compare generatedOutputFile.txt with TA output and link the artifact."""
        from core.workspace_reporter import WorkspaceReporter

        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "workspace"
            workspace.mkdir()
            (workspace / "workspace.json").write_text("{}", encoding="utf-8")
            reference = workspace / "references/teacher/expected-output.txt"
            reference.parent.mkdir(parents=True)
            reference.write_text("first\nsecond\n", encoding="utf-8")
            student_root = workspace / "students/student"
            student_root.mkdir(parents=True)
            (student_root / "src-files").mkdir()
            (student_root / "submission_metadata.json").write_text(
                json.dumps({
                    "identifier": "student",
                    "student_files": [],
                    "required_files": [],
                    "warnings": [],
                }),
                encoding="utf-8",
            )

            reporter = WorkspaceReporter(workspace)
            reporter.disable_code_analyzer = True
            with patch.object(
                reporter, "_build", return_value=("pass", "build passed\n", None)
            ), patch.object(
                reporter,
                "_run",
                return_value=("pass", "stdout that is not compared\n"),
            ):
                (workspace / "references/template").mkdir(parents=True)
                (workspace / "references/template/generatedOutputFile.txt").write_text(
                    "first\nchanged\n", encoding="utf-8"
                )
                result = reporter.report()

            diff_path = student_root / "runtime-output.diff"
            diff_text = diff_path.read_text(encoding="utf-8")
            self.assertIn(
                "diff --git a/references/teacher/expected-output.txt "
                "b/students/student/generatedOutputFile.txt",
                diff_text,
            )
            self.assertIn("-second", diff_text)
            self.assertIn("+changed", diff_text)
            self.assertEqual(result.runtime_diffs, (diff_path,))
            report_text = (student_root / "report.txt").read_text(encoding="utf-8")
            self.assertIn("Runtime Output Diff", report_text)
            self.assertIn("different: generatedOutputFile.txt", report_text)
            summary_text = (workspace / "report-summary.md").read_text(encoding="utf-8")
            self.assertIn("Runtime diff", summary_text)
            self.assertIn("students/student/runtime-output.diff", summary_text)
            run_diffs = list((workspace / "runs").glob("*/students/student/runtime-output.diff"))
            self.assertEqual(len(run_diffs), 1)
            run_summary = next((workspace / "runs").glob("*/summary.md"))
            self.assertIn(
                "students/student/runtime-output.diff",
                run_summary.read_text(encoding="utf-8"),
            )

    def test_runtime_diff_is_empty_for_identical_output(self) -> None:
        """Create an empty runtime diff artifact for matching output."""
        from core.workspace_reporter import WorkspaceReporter

        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "workspace"
            workspace.mkdir()
            (workspace / "workspace.json").write_text("{}", encoding="utf-8")
            reference_root = workspace / "references/teacher"
            reference_root.mkdir(parents=True)
            (reference_root / "expected-output.txt").write_text(
                "first\nsecond\n", encoding="utf-8"
            )
            student_root = workspace / "students/student"
            student_root.mkdir(parents=True)

            reporter = WorkspaceReporter(workspace)
            (student_root / "generatedOutputFile.txt").write_text(
                "first\nsecond\n", encoding="utf-8"
            )
            diff_result = reporter._generate_runtime_diff(student_root, "first\nsecond\n")
            diff_path = student_root / "runtime-output.diff"
            self.assertEqual(diff_path.read_text(encoding="utf-8"), "")
            self.assertEqual(diff_result.status, "identical")

    def test_runtime_diff_handles_skipped_and_missing_reference(self) -> None:
        """Record explicit runtime diff diagnostics when inputs are unavailable."""
        from core.workspace_reporter import WorkspaceReporter

        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "workspace"
            workspace.mkdir()
            (workspace / "workspace.json").write_text("{}", encoding="utf-8")
            student_root = workspace / "students/student"
            student_root.mkdir(parents=True)
            reporter = WorkspaceReporter(workspace)

            skipped = reporter._generate_runtime_diff(student_root, None)
            self.assertEqual(skipped.status, "missing generated output")
            self.assertIn(
                "# Status: missing generated output",
                skipped.artifact.read_text(encoding="utf-8"),
            )

            missing = reporter._generate_runtime_diff(student_root, "\n")
            self.assertEqual(missing.status, "missing reference")
            self.assertIn(
                "# Status: missing reference",
                missing.artifact.read_text(encoding="utf-8"),
            )

            reference_root = workspace / "references/teacher"
            reference_root.mkdir(parents=True)
            (reference_root / "expected-output.txt").write_bytes(b"\x00teacher")
            binary = reporter._generate_runtime_diff(student_root, "student\n")
            self.assertEqual(binary.status, "binary")
            self.assertIn(
                "# Status: binary",
                binary.artifact.read_text(encoding="utf-8"),
            )

    def test_diff_runtime_output_command_uses_existing_runtime_log(self) -> None:
        """Generate a runtime diff without rebuilding or rerunning a submission."""
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "workspace"
            reference_root = workspace / "references/teacher"
            student_root = workspace / "students/student"
            reference_root.mkdir(parents=True)
            student_root.mkdir(parents=True)
            (workspace / "workspace.json").write_text("{}", encoding="utf-8")
            (reference_root / "expected-output.txt").write_text(
                "expected\n", encoding="utf-8"
            )
            (student_root / "generatedOutputFile.txt").write_text(
                "actual\n", encoding="utf-8"
            )
            (student_root / "submission_metadata.json").write_text(
                json.dumps({"identifier": "student"}), encoding="utf-8"
            )

            output = StringIO()
            with redirect_stdout(output):
                result = main.diff_runtime_output([
                    "--workspace", str(workspace), "--submission", "student",
                ])

            self.assertEqual(result, 0)
            diff_path = student_root / "runtime-output.diff"
            diff_text = diff_path.read_text(encoding="utf-8")
            self.assertIn("-expected", diff_text)
            self.assertIn("+actual", diff_text)
            self.assertIn("Runtime diff artifacts generated: 1", output.getvalue())
            self.assertEqual(
                len(list((workspace / "runs").glob(
                    "*/students/student/runtime-output.diff"
                ))),
                1,
            )

    def test_report_overlays_teacher_template(self) -> None:
        """Ensure reporting creates build inputs without changing student import."""
        from core.submission_importer import SubmissionImporter
        from core.workspace_reporter import WorkspaceReporter
        from zipfile import ZipFile

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / "workspace"
            workspace.mkdir()
            (workspace / "workspace.json").write_text(
                json.dumps({"milestone": "milestone2"}), encoding="utf-8"
            )
            (workspace / "submission-identifiers.csv").write_text(
                "submission_identifier,human_readable_name\n"
                "student,Ada Lovelace\n",
                encoding="utf-8",
            )
            template_root = workspace / "references/template"
            template_root.mkdir(parents=True)
            (template_root / "CMakeLists.txt").write_text("template", encoding="utf-8")
            (template_root / "support.hpp").write_text("support", encoding="utf-8")
            submissions_zip = root / "submissions.zip"
            with ZipFile(submissions_zip, "w") as archive:
                archive.writestr("student.cpp", "student",)

            result = SubmissionImporter(
                submissions_zip, workspace, required_filename="student.cpp"
            ).import_submissions()
            self.assertFalse(
                (workspace / "build-workspaces" / result.submissions[0].identifier).exists()
            )
            report_result = WorkspaceReporter(workspace).report()
            build_workspace = workspace / "build-workspaces" / result.submissions[0].identifier
            self.assertEqual((build_workspace / "CMakeLists.txt").read_text(), "template")
            self.assertEqual((build_workspace / "support.hpp").read_text(), "support")
            self.assertEqual((build_workspace / "student.cpp").read_text(), "student")
            self.assertEqual(len(report_result.reports), 1)
            student_root = workspace / "students" / result.submissions[0].identifier
            self.assertTrue((student_root / "src-files" / "student.cpp").is_file())
            self.assertEqual(report_result.summary.name, "report-summary.md")
            self.assertEqual(report_result.summary.parent, workspace)
            summary_text = report_result.summary.read_text(encoding="utf-8")
            self.assertIn("| Submission", summary_text)
            self.assertIn("Methods found (expected:", summary_text)
            self.assertIn("Method documentation found (expected:", summary_text)
            self.assertIn(
                "| [Ada Lovelace](students/student/) |",
                summary_text,
            )
            self.assertIn("Workspace: [./](./)", summary_text)
            run_summary = next((workspace / "runs").glob("*-report/summary.md"))
            self.assertIn(
                "| [Ada Lovelace](../../students/student/) |",
                run_summary.read_text(encoding="utf-8"),
            )
            self.assertIn(
                "Workspace: [../../](../../)",
                run_summary.read_text(encoding="utf-8"),
            )
            report_text = report_result.reports[0].read_text(encoding="utf-8")
            self.assertIn(f"Workspace path prefix: {workspace}", report_text)
            self.assertIn("<workspace-path>/students/student/build-output.log", report_text)
            self.assertNotIn(f"Student workspace: {workspace}", report_text)
            for section in (
                "File Headers", "Methods", "Method Documentation", "GTest Check",
                "Output Check", "Workflow Flags", "Expected output:",
            ):
                self.assertIn(section, report_text)
            self.assertIn("Overall method summary: 0 found, 0 missing.", report_text)
            self.assertIn(
                "Overall method documentation summary: 0 found, 0 missing.",
                report_text,
            )
            self.assertNotIn("Raw Build Output", report_text)
            self.assertIn("Runtime Output Diff", report_text)
            checklist = workspace / "students" / result.submissions[0].identifier / "rubric-checklist.md"
            self.assertIn("Rubric checklist:", report_text)
            self.assertFalse(checklist.exists())
            self.assertFalse(
                (workspace / "students" / result.submissions[0].identifier / "notes.md").exists()
            )

    def test_structured_submission_imports_source_and_uml_files(self) -> None:
        """Ensure Milestone 2 layout rules separate source and UML artifacts."""
        from core.submission_importer import SubmissionImporter
        from zipfile import ZipFile

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inner = root / "student.zip"
            with ZipFile(inner, "w") as submitted:
                submitted.writestr("Project/HashTable.cpp", "source")
                submitted.writestr("Project/uml/class.png", "class")
                submitted.writestr("Project/uml/sequence.png", "sequence")
                submitted.writestr("Project/uml/notes.txt", "review")
            outer = root / "submissions.zip"
            with ZipFile(outer, "w") as archive:
                archive.write(inner, "student.zip")

            result = SubmissionImporter(
                outer,
                root / "workspace",
                required_filename="HashTable.cpp",
                required_filenames=("HashTable.cpp",),
                structured_submissions=True,
            ).import_submissions()
            student = result.submissions[0].workspace
            self.assertTrue((student / "src-files/HashTable.cpp").is_file())
            self.assertTrue((student / "uml-diagrams/class.png").is_file())
            self.assertTrue((student / "uml-diagrams/sequence.png").is_file())
            self.assertIn(
                "additional UML-directory file 'notes.txt' was ignored",
                result.submissions[0].warnings,
            )
            self.assertEqual(result.summary, root / "workspace/import-summary.md")
            summary_text = result.summary.read_text(encoding="utf-8")
            self.assertIn("# Import Summary", summary_text)
            self.assertIn(
                "| [student](students/student/) | [warning](#import-warning-student)",
                summary_text,
            )
            warning_row = next(
                line for line in summary_text.splitlines()
                if "#import-warning-student" in line
            )
            self.assertRegex(warning_row, r"\|\s+1\s+\|$")
            self.assertIn('<a id="import-warning-student"></a>', summary_text)
            self.assertIn("Workspace: [./](./)", summary_text)
            self.assertIn("additional UML-directory file 'notes.txt' was ignored", summary_text)

    def test_structured_submission_accepts_flat_layout_with_warning(self) -> None:
        """Ensure a root-level source/UML layout remains importable for review."""
        from core.submission_importer import SubmissionImporter
        from zipfile import ZipFile

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inner = root / "student.zip"
            with ZipFile(inner, "w") as submitted:
                submitted.writestr("hash_table.cpp", "source")
                submitted.writestr("UML-Diagrams/ClassDiagram.png", "class")
                submitted.writestr("UML-Diagrams/SequenceDiagram.png", "sequence")
            outer = root / "submissions.zip"
            with ZipFile(outer, "w") as archive:
                archive.write(inner, "student.zip")

            result = SubmissionImporter(
                outer,
                root / "workspace",
                required_filename="hash_table.cpp",
                required_filenames=("hash_table.cpp",),
                optional_filenames=(),
                structured_submissions=True,
            ).import_submissions()
            student = result.submissions[0].workspace
            self.assertTrue((student / "src-files/hash_table.cpp").is_file())
            self.assertTrue((student / "uml-diagrams/ClassDiagram.png").is_file())
            self.assertIn(
                "submission has no single top-level project directory; imported using flat-layout fallback",
                result.submissions[0].warnings,
            )

    def test_structured_submission_imports_numeric_suffixes_at_canvas_zip_root(self) -> None:
        """Import configured source files with numeric suffixes from student ZIP roots."""
        from core.submission_importer import SubmissionImporter
        from zipfile import ZipFile

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first_inner = root / "ada.zip"
            with ZipFile(first_inner, "w") as submitted:
                submitted.writestr("hash_table-1.cpp", "Ada source")
                submitted.writestr("ClassDiagram-1.png", "Ada class diagram")
            second_inner = root / "grace.zip"
            with ZipFile(second_inner, "w") as submitted:
                submitted.writestr("hash_table-2.cpp", "Grace source")
                submitted.writestr("SequenceDiagram-2.png", "Grace sequence diagram")
            outer = root / "submissions.zip"
            with ZipFile(outer, "w") as archive:
                archive.write(first_inner, "submissions/Ada_123.zip")
                archive.write(second_inner, "submissions/Grace_456.zip")

            result = SubmissionImporter(
                outer,
                root / "workspace",
                required_filename="hash_table.cpp",
                required_filenames=("hash_table.cpp",),
                optional_filenames=(),
                structured_submissions=True,
            ).import_submissions()

            submissions = {submission.identifier: submission for submission in result.submissions}
            self.assertEqual(set(submissions), {"Ada_123", "Grace_456"})
            ada = submissions["Ada_123"].workspace
            grace = submissions["Grace_456"].workspace
            self.assertEqual(
                (ada / "src-files/hash_table.cpp").read_text(encoding="utf-8"),
                "Ada source",
            )
            self.assertEqual(
                (grace / "src-files/hash_table.cpp").read_text(encoding="utf-8"),
                "Grace source",
            )
            self.assertEqual(
                (ada / "uml-diagrams/ClassDiagram-1.png").read_text(encoding="utf-8"),
                "Ada class diagram",
            )
            self.assertEqual(
                (grace / "uml-diagrams/SequenceDiagram-2.png").read_text(encoding="utf-8"),
                "Grace sequence diagram",
            )
            for submission in submissions.values():
                self.assertIn(
                    "submission has no single top-level project directory; "
                    "imported using flat-layout fallback",
                    submission.warnings,
                )

    def test_structured_submission_imports_project_root_uml_files(self) -> None:
        """Ensure class and sequence diagrams beside project sources are imported."""
        from core.submission_importer import SubmissionImporter
        from zipfile import ZipFile

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inner = root / "student.zip"
            with ZipFile(inner, "w") as submitted:
                submitted.writestr("Project/hash_table.cpp", "source")
                submitted.writestr("Project/ClassDiagram.png", "class")
                submitted.writestr("Project/SequenceDiagram.png", "sequence")
            outer = root / "submissions.zip"
            with ZipFile(outer, "w") as archive:
                archive.write(inner, "student.zip")

            result = SubmissionImporter(
                outer,
                root / "workspace",
                required_filename="hash_table.cpp",
                required_filenames=("hash_table.cpp",),
                optional_filenames=(),
                structured_submissions=True,
            ).import_submissions()
            student = result.submissions[0].workspace
            self.assertTrue((student / "src-files/hash_table.cpp").is_file())
            self.assertTrue((student / "uml-diagrams/ClassDiagram.png").is_file())
            self.assertTrue((student / "uml-diagrams/SequenceDiagram.png").is_file())
            self.assertEqual(
                result.submissions[0].warnings,
                ("UML files were found in the project root instead of an UML directory",),
            )

    def test_structured_submission_imports_canvas_root_files_without_zip(self) -> None:
        """Ensure direct Canvas files import with a format warning and UML matches."""
        from core.submission_importer import SubmissionImporter
        from zipfile import ZipFile

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            outer = root / "submissions.zip"
            with ZipFile(outer, "w") as archive:
                archive.writestr("student_1_hash_table.cpp", "source")
                archive.writestr("student_1_class.png", "class")
                archive.writestr("student_1_sequence.png", "sequence")
                archive.writestr("student_1_._hash_table.cpp", "metadata")

            result = SubmissionImporter(
                outer,
                root / "workspace",
                required_filename="hash_table.cpp",
                required_filenames=("hash_table.cpp",),
                optional_filenames=(),
                structured_submissions=True,
            ).import_submissions()
            student = result.submissions[0].workspace
            self.assertTrue((student / "src-files/hash_table.cpp").is_file())
            self.assertTrue((student / "uml-diagrams/student_1_class.png").is_file())
            self.assertTrue((student / "uml-diagrams/student_1_sequence.png").is_file())
            self.assertIn("no ZIP was provided", result.submissions[0].warnings[0])
class ReportIndexTests(unittest.TestCase):
    """Verify report indexes expose generated reports without copying them."""

    def test_report_index_creates_relative_links_and_refreshes_stale_links(self) -> None:
        """Ensure report links point into the workspace and stale links disappear."""
        from core.report_index import create_report_index

        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "workspace"
            students = workspace / "students"
            students.mkdir(parents=True)
            (workspace / "workspace.json").write_text("{}", encoding="utf-8")
            student_report = students / "student01" / "report.txt"
            student_report.parent.mkdir()
            student_report.write_text("grade", encoding="utf-8")
            (workspace / "report-summary.md").write_text("summary", encoding="utf-8")
            (workspace / "similarity-report.txt").write_text("similarity", encoding="utf-8")
            index = create_report_index(workspace).directory

            self.assertEqual(
                (index / "student01").read_text(encoding="utf-8"), "grade"
            )
            self.assertEqual(os.readlink(index / "student01"), "../students/student01/report.txt")
            self.assertTrue((index / "report-summary.md").is_symlink())

            student_report.unlink()
            create_report_index(workspace)
            self.assertFalse((index / "student01").exists())

    def test_report_index_does_not_overwrite_real_entries(self) -> None:
        """Ensure an existing real index entry causes a clear failure."""
        from core.report_index import create_report_index

        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "workspace"
            report = workspace / "students" / "student01" / "report.txt"
            report.parent.mkdir(parents=True)
            (workspace / "workspace.json").write_text("{}", encoding="utf-8")
            report.write_text("grade", encoding="utf-8")
            index = workspace / "report-index"
            index.mkdir()
            (index / "student01").write_text("keep", encoding="utf-8")

            with self.assertRaises(FileExistsError):
                create_report_index(workspace)

    def test_log_indexes_link_each_existing_submission_log(self) -> None:
        """Ensure runtime and buildtime indexes expose their matching logs."""
        from core.report_index import create_buildtime_log_index, create_runtime_log_index

        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "workspace"
            students = workspace / "students"
            students.mkdir(parents=True)
            (workspace / "workspace.json").write_text("{}", encoding="utf-8")
            for identifier in ("student01", "student02"):
                report_root = students / identifier
                report_root.mkdir()
                (report_root / "runtime-output.log").write_text("run", encoding="utf-8")
                (report_root / "build-output.log").write_text("build", encoding="utf-8")

            runtime_index = create_runtime_log_index(workspace).directory
            buildtime_index = create_buildtime_log_index(workspace).directory
            self.assertEqual(
                os.readlink(runtime_index / "student01"),
                "../students/student01/runtime-output.log",
            )
            self.assertEqual(
                os.readlink(buildtime_index / "student02"),
                "../students/student02/build-output.log",
            )

    def test_file_index_links_submission_directories(self) -> None:
        """Ensure a requested submission directory can be indexed."""
        from core.report_index import create_file_index

        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "workspace"
            student_directory = workspace / "students" / "student01" / "uml-diagrams"
            student_directory.mkdir(parents=True)
            (workspace / "workspace.json").write_text("{}", encoding="utf-8")
            (student_directory / "class.png").write_text("diagram", encoding="utf-8")

            index = create_file_index(workspace, "uml-diagrams").directory

            self.assertTrue((index / "student01").is_symlink())
            self.assertEqual(
                os.readlink(index / "student01"),
                "../students/student01/uml-diagrams",
            )

    def test_file_index_distinguishes_multiple_requested_files(self) -> None:
        """Ensure multiple requested files share an index without name collisions."""
        from core.report_index import create_file_index

        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "workspace"
            student_directory = workspace / "students" / "student01"
            student_directory.mkdir(parents=True)
            (workspace / "workspace.json").write_text("{}", encoding="utf-8")
            (student_directory / "notes.md").write_text("notes", encoding="utf-8")
            (student_directory / "overrides.json").write_text("{}", encoding="utf-8")

            result = create_file_index(
                workspace, ["notes.md", "overrides.json"]
            )

            self.assertEqual(result.directory, workspace / "index")
            self.assertEqual(
                os.readlink(result.directory / "student01-notes.md"),
                "../students/student01/notes.md",
            )
            self.assertEqual(
                os.readlink(result.directory / "student01-overrides.json"),
                "../students/student01/overrides.json",
            )

    def test_file_index_can_group_multiple_files_by_submission(self) -> None:
        """Ensure grouped links use submission directories and original names."""
        from core.report_index import create_file_index

        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "workspace"
            student_directory = workspace / "students" / "student01"
            student_directory.mkdir(parents=True)
            (workspace / "workspace.json").write_text("{}", encoding="utf-8")
            (student_directory / "notes.md").write_text("notes", encoding="utf-8")
            (student_directory / "overrides.json").write_text("{}", encoding="utf-8")

            result = create_file_index(
                workspace, ["notes.md", "overrides.json"], group_by_submission=True
            )

            self.assertTrue((result.directory / "student01").is_dir())
            self.assertEqual(
                os.readlink(result.directory / "student01" / "notes.md"),
                "../../students/student01/notes.md",
            )
            self.assertEqual(
                os.readlink(result.directory / "student01" / "overrides.json"),
                "../../students/student01/overrides.json",
            )
            self.assertEqual(
                (result.directory / "student01" / "notes.md").read_text(
                    encoding="utf-8"
                ),
                "notes",
            )


if __name__ == "__main__":
    unittest.main()

"""Generate auditable reports for normalized grading workspaces."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import difflib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from typing import Callable, Mapping, TypedDict

from core.markdown import relative_markdown_link, relative_markdown_path
from core.rubric import AutomatedFinding
from core.run_history import RunRecord, record_run
from core.similarity import SimilarityAnalyzer, temporary_source_index
from core.submission_names import (
    display_submission_name,
    format_submission_label,
    load_submission_names,
)


class CriterionResult(TypedDict):
    """Describe the result and evidence for one report criterion."""

    id: str
    status: str
    evidence: str
    automated: bool


@dataclass(frozen=True)
class WorkspaceReportResult:
    """Describe reports generated for one grading workspace."""

    workspace: Path
    reports: tuple[Path, ...]
    summary: Path
    similarity_report: Path
    runtime_diffs: tuple[Path, ...] = ()


@dataclass(frozen=True)
class RuntimeDiffResult:
    """Describe a runtime-output comparison emitted during reporting."""

    status: str
    artifact: Path
    generated_output: Path
    reference_path: Path | None
    detail: str


@dataclass(frozen=True)
class _CppMethodMatch:
    """Represent an implemented method found by the source parser."""

    class_name: str
    method_name: str
    line_number: int
    source_file: Path
    header_start_line: int
    header_end_line: int
    body_start_line: int | None
    body_start_column: int | None
    body_end_line: int | None
    body_end_column: int | None


@dataclass(frozen=True)
class _SourceLine:
    """Represent one source line preserved for report evidence."""

    line_number: int
    text: str


@dataclass(frozen=True)
class _MethodDocumentation:
    """Describe documentation evidence associated with one configured method."""

    qualified_name: str
    found: bool
    header_lines: tuple[_SourceLine, ...]
    header_documentation: tuple[_SourceLine, ...]
    body_documentation: tuple[_SourceLine, ...]


@dataclass(frozen=True)
class _CppToken:
    """Represent a significant C++ token and its source line."""

    value: str
    line_number: int
    column_number: int


class WorkspaceReporter:
    """Build and report on every normalized submission in a workspace.

    :param workspace: Initialized grading workspace containing submissions and
        an optional imported teacher template.
    :param runtime_timeout: Maximum seconds allowed for one student program.
    :param similarity_workspaces: Optional additional workspaces whose
        submissions overlay this workspace for similarity analysis only.
    """

    def __init__(
        self,
        workspace: str | Path,
        runtime_timeout: int = 30,
        similarity_workspaces: Sequence[str | Path] = (),
    ) -> None:
        self.workspace = Path(workspace).expanduser()
        self.runtime_timeout = runtime_timeout
        self.similarity_workspaces = tuple(
            Path(path).expanduser() for path in similarity_workspaces
        )
        self.rule_configuration = "workspace metadata"
        self.code_analyzer_path: Path | None = None
        self.disable_code_analyzer = False

    def report(
        self, submission: str | Sequence[str] | None = None
    ) -> WorkspaceReportResult:
        """Prepare, build, run, and report every normalized submission.

        :param submission: Optional normalized submission identifier or
            identifiers. When provided, only those submissions are reported.
        :return: Paths to per-submission reports, the summary, and similarity
            report.
        :raises FileNotFoundError: If the workspace is not initialized.
        :raises ValueError: If the runtime timeout is not positive or the
            selected submission identifier is invalid.
        """
        if self.runtime_timeout <= 0:
            raise ValueError("Runtime timeout must be positive.")
        if not (self.workspace / "workspace.json").is_file():
            raise FileNotFoundError(
                f"Workspace '{self.workspace}' is not initialized; run create-workspace first."
            )
        selected = [submission] if isinstance(submission, str) else list(submission or [])
        with record_run(self.workspace, "report", {
            "selected_submissions": selected,
            "runtime_timeout": self.runtime_timeout,
            "skip_code_analyzer": self.disable_code_analyzer,
            "overlay_workspaces": [str(path.resolve()) for path in self.similarity_workspaces],
        }) as run:
            return self._report(selected, run)

    def diff_runtime_output(
        self, submissions: Sequence[str] | None = None
    ) -> tuple[RuntimeDiffResult, ...]:
        """Regenerate runtime-output diffs from existing submission logs.

        :param submissions: Optional normalized submission identifiers. When
            omitted, every submission directory is processed.
        :return: Runtime comparison results in processing order.
        :raises FileNotFoundError: If the workspace is absent.
        :raises ValueError: If a selected submission does not exist.
        :raises OSError: If a diff artifact or run-history record cannot be
            written.
        """
        if not (self.workspace / "workspace.json").is_file():
            raise FileNotFoundError(
                f"Workspace '{self.workspace}' is not initialized; run create-workspace first."
            )
        students_root = self.workspace / "students"
        available = sorted(
            path.name for path in students_root.iterdir() if path.is_dir()
        ) if students_root.is_dir() else []
        selected = available if submissions is None else list(dict.fromkeys(submissions))
        unknown = [identifier for identifier in selected if identifier not in available]
        if unknown:
            raise ValueError("Unknown submission(s): " + ", ".join(unknown) + ".")
        if not selected:
            raise ValueError(f"No submissions were found in '{students_root}'.")

        results: list[RuntimeDiffResult] = []
        with record_run(self.workspace, "diff-runtime-output", {
            "selected_submissions": selected,
        }) as run:
            for identifier in selected:
                submission_root = students_root / identifier
                generated_output = submission_root / "generatedOutputFile.txt"
                reference_path = self._find_expected_output_reference()
                input_paths = [
                    path for path in (generated_output, reference_path)
                    if path is not None and path.is_file()
                ]
                run.record_inputs(input_paths)
                if not generated_output.is_file():
                    detail = "The submission has no generatedOutputFile.txt."
                    artifact = submission_root / "runtime-output.diff"
                    self._write_runtime_diff_diagnostic(
                        artifact, "missing generated output", generated_output,
                        reference_path, detail,
                    )
                    result = RuntimeDiffResult(
                        "missing generated output", artifact, generated_output,
                        reference_path, detail,
                    )
                else:
                    try:
                        generated_output_text = generated_output.read_text(
                            encoding="utf-8", errors="replace"
                        )
                    except OSError as error:
                        detail = f"generatedOutputFile.txt could not be read: {error}"
                        artifact = submission_root / "runtime-output.diff"
                        self._write_runtime_diff_diagnostic(
                            artifact, "unreadable", generated_output,
                            reference_path, detail,
                        )
                        result = RuntimeDiffResult(
                            "unreadable", artifact, generated_output,
                            reference_path, detail,
                        )
                    else:
                        result = self._generate_runtime_diff(
                            submission_root, generated_output_text
                        )
                results.append(result)
                run.manifest["submissions"].append(identifier)
                if result.artifact.is_file():
                    run.archive(
                        result.artifact,
                        f"students/{identifier}/runtime-output.diff",
                    )
        return tuple(results)

    def _report(self, selected_submissions: list[str], run: RunRecord) -> WorkspaceReportResult:
        """Produce current reports and archive evidence for a recorded operation.

        :param selected_submissions: Identifiers to process, or an empty list for all.
        :param run: Active history record receiving input identities and results.
        :return: Current report, summary, and similarity-report paths.
        :raises ValueError: If selection or saved reporting state is invalid.
        :raises OSError: If inputs cannot be read or results cannot be written.
        """
        workspace_metadata = json.loads(
            (self.workspace / "workspace.json").read_text(encoding="utf-8")
        )
        self.rule_configuration = str(
            workspace_metadata.get("milestone_configuration")
            or workspace_metadata.get("milestone")
            or "workspace metadata"
        )
        configured_analyzer = workspace_metadata.get("code_analyzer")
        if self.disable_code_analyzer:
            self.code_analyzer_path = None
        elif isinstance(configured_analyzer, str) and configured_analyzer:
            self.code_analyzer_path = Path(configured_analyzer).expanduser()
        elif not self.disable_code_analyzer and self.code_analyzer_path is None:
            self.code_analyzer_path = self._find_repository_analyzer()
            if self.code_analyzer_path is not None:
                print(
                    f"{self._colorize('Default CodeAnalyzer found at:', 'cyan')} "
                    f"{self.code_analyzer_path}"
                )
        run.manifest["options"]["code_analyzer"] = (
            str(self.code_analyzer_path.resolve())
            if self.code_analyzer_path is not None and not self.disable_code_analyzer else None
        )
        run.manifest["options"]["rule_configuration"] = self.rule_configuration
        input_files = [self.workspace / "workspace.json"]
        configuration = workspace_metadata.get("milestone_configuration")
        if isinstance(configuration, str) and Path(configuration).is_file():
            input_files.append(Path(configuration))
        input_files.extend(path for path in (self.workspace / "references").rglob("*") if path.is_file())
        run.record_inputs(sorted(input_files))
        local_now = datetime.fromisoformat(run.manifest["started_at"])
        timezone_name = local_now.tzname() or "local"
        run_time = (
            f"{local_now.strftime('%Y-%m-%d %H:%M:%S')} ({timezone_name})"
        )
        reports: list[Path] = []
        runtime_diff_artifacts: list[Path] = []
        summary_rows: list[dict[str, object]] = []
        submission_names = load_submission_names(self.workspace)
        students_root = self.workspace / "students"
        state_path = self.workspace / "report-state.json"
        previous_state_path = state_path if state_path.exists() else self.workspace / "runs/summary-state.json"
        state = self._load_summary_state(previous_state_path)
        if selected_submissions and not students_root.is_dir():
            raise ValueError(
                "Unknown submission selection: the workspace has no submissions."
            )
        if students_root.is_dir():
            available_submission_roots = sorted(
                path for path in students_root.iterdir() if path.is_dir()
            )
            if not selected_submissions:
                submission_roots = available_submission_roots
            else:
                unavailable = [
                    name for name in selected_submissions
                    if students_root / name not in available_submission_roots
                ]
                if unavailable:
                    available = ", ".join(
                        path.name for path in available_submission_roots
                    ) or "none"
                    raise ValueError(
                        f"Unknown submission(s) {unavailable}. Available submissions: {available}."
                    )
                submission_roots = [
                    students_root / name for name in selected_submissions
                ]
            total = len(submission_roots)
            for index, submission_root in enumerate(submission_roots, start=1):
                metadata_path = submission_root / "submission_metadata.json"
                if not metadata_path.is_file():
                    run.manifest["warnings"].append(f"Skipped {submission_root.name}: missing submission_metadata.json")
                    continue
                run.record_inputs([
                    metadata_path,
                    *sorted(path for path in (submission_root / "src-files").rglob("*") if path.is_file()),
                ])
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                def update_status(status: str) -> None:
                    """Show the active phase for the current submission.

                    :param status: Short phase description displayed in the
                        progress line.
                    """
                    print(
                        self._report_status_prefix(
                            index, total, submission_root.name, submission_names
                        )
                        + f"{self._colorize(status, 'cyan')}",
                        end="\r",
                        flush=True,
                    )

                update_status("preparing")
                outcome = self._process_submission(
                    submission_root, metadata, run_time, update_status
                )
                report_path = submission_root / "report.txt"
                report_path.parent.mkdir(parents=True, exist_ok=True)
                self._write_report(report_path, outcome)
                reports.append(report_path)
                runtime_diff = outcome["runtime_diff"]
                assert isinstance(runtime_diff, RuntimeDiffResult)
                runtime_diff_artifacts.append(runtime_diff.artifact)
                run.manifest["submissions"].append(submission_root.name)
                for filename in (
                    "report.txt", "build-output.log", "runtime-output.log",
                    "generatedOutputFile.txt",
                    "runtime-output.diff", "submission_metadata.json",
                    "automated-findings.json",
                ):
                    artifact = submission_root / filename
                    if artifact.is_file():
                        run.archive(artifact, f"students/{submission_root.name}/{filename}")
                legacy_details = outcome["legacy_details"]
                assert isinstance(legacy_details, dict)
                student_files = metadata.get("student_files", metadata.get("files", []))
                summary_rows.append({
                    "submission": submission_root.name,
                    "display_name": display_submission_name(
                        submission_root.name, submission_names
                    ),
                    "submission_status": self._submission_status(metadata),
                    "build_status": outcome["build_status"],
                    "runtime_status": outcome["runtime_status"],
                    "output_comparison": outcome["output_comparison"],
                    "different_line_count": outcome["different_line_count"],
                    "runtime_diff_status": runtime_diff.status,
                    "methods_found": legacy_details["methods_found"],
                    "methods_expected": legacy_details["methods_expected"],
                    "required_files_found": self._required_files_found(metadata),
                    "required_files_expected": self._required_files_expected(metadata),
                    "method_documentation_found": legacy_details[
                        "method_documentation_found"
                    ],
                    "method_documentation_expected": legacy_details[
                        "method_documentation_expected"
                    ],
                })
                print(
                    f"{self._report_status_prefix(index, total, submission_root.name, submission_names)}"
                    f"build={self._colorize_status(str(outcome['build_status']))} "
                    f"runtime={self._colorize_status(str(outcome['runtime_status']))} "
                    f"report={self._colorize(self._display_workspace_path(report_path), 'blue')}",
                    flush=True,
                )

        available_count = (
            len([path for path in students_root.iterdir() if path.is_dir()])
            if students_root.is_dir() else 0
        )
        cumulative_rows = self._merge_summary_rows(state.get("rows", []), summary_rows)
        run_path = run.summary
        history = state.get("history", [])
        if not isinstance(history, list):
            history = []
        history.append({
            "path": self._display_workspace_path(run_path),
            "ran_at": run_time,
            "submissions": [row["submission"] for row in summary_rows],
        })
        summary = self.workspace / "report-summary.md"
        state_path.write_text(
            json.dumps({"rows": cumulative_rows, "history": history}, indent=2) + "\n",
            encoding="utf-8",
        )
        run_path.write_text(
            self._write_summary(
                summary_rows, run_time, "Reporting Run Summary",
                len(summary_rows), available_count,
                document_path=run_path,
                artifact_root=run_path.parent,
            ),
            encoding="utf-8",
        )
        summary.write_text(
            self._write_summary(
                cumulative_rows, run_time, "Grading Summary",
                len(summary_rows), available_count, history,
                document_path=summary,
                artifact_root=self.workspace,
            ),
            encoding="utf-8",
        )
        similarity_report = self._write_similarity_report(
            students_root, run_time
        )
        run.archive(similarity_report, "similarity-report.txt")
        return WorkspaceReportResult(
            self.workspace, tuple(reports), summary, similarity_report,
            tuple(runtime_diff_artifacts),
        )

    @staticmethod
    def _submission_status(metadata: dict[str, object]) -> str:
        """Determine the high-level status of an imported submission.

        :param metadata: Submission metadata containing files and warnings.
        :return: ``pass``, ``warning``, or ``missing``.
        """
        student_files = metadata.get("student_files", metadata.get("files", []))
        if not isinstance(student_files, list) or not student_files:
            return "missing"
        return "warning" if metadata.get("warnings") else "pass"

    @staticmethod
    def _find_repository_analyzer() -> Path | None:
        """Find an optional CodeAnalyzer in the grader repository root.

        :return: Existing analyzer directory or source path, or ``None`` when
            the optional analyzer is not installed.
        """
        repository_root = Path(__file__).resolve().parents[1]
        candidates = (
            repository_root / "CodeAnalyzer",
            repository_root / "CodeAnalyzer.cpp",
        )
        for candidate in candidates:
            if candidate.is_dir() and (candidate / "CodeAnalyzer.cpp").is_file():
                return candidate
            if candidate.is_file():
                return candidate
        return None

    @staticmethod
    def _required_files_found(metadata: dict[str, object]) -> int:
        """Count configured required files present in a submission.

        :param metadata: Submission metadata containing expected and copied
            file names.
        :return: Number of required files found.
        """
        student_files = metadata.get("student_files", metadata.get("files", []))
        if not isinstance(student_files, list):
            return 0
        required_files = metadata.get("required_files")
        if not isinstance(required_files, list) or not required_files:
            return len(student_files)
        return sum(
            isinstance(required, str) and required in student_files
            for required in required_files
        )

    @staticmethod
    def _required_files_expected(metadata: dict[str, object]) -> int:
        """Count configured required files for a submission.

        :param metadata: Submission metadata containing expected file names.
        :return: Number of required files expected.
        """
        required_files = metadata.get("required_files")
        if isinstance(required_files, list) and required_files:
            return len(required_files)
        student_files = metadata.get("student_files", metadata.get("files", []))
        return len(student_files) if isinstance(student_files, list) else 0

    def _write_summary(
        self,
        rows: list[dict[str, object]],
        run_time: str,
        title: str = "Grading Summary",
        processed_count: int | None = None,
        total_count: int | None = None,
        history: list[object] | None = None,
        document_path: Path | None = None,
        artifact_root: Path | None = None,
    ) -> str:
        """Build the Markdown summary table for a reporting run.

        :param rows: Per-submission status and grading counts.
        :param run_time: Local timestamp for this reporting run.
        :param title: Markdown heading for the summary document.
        :param processed_count: Number of submissions processed in this run.
        :param total_count: Total submissions known in the workspace.
        :param history: Archived run records to link from the cumulative summary.
        :param document_path: Markdown file receiving the generated content.
        :param artifact_root: Root containing archived or current student
            artifacts linked by the summary. Defaults to the workspace root.
        :return: Markdown document content.
        """
        summary_path = document_path or (self.workspace / "report-summary.md")
        artifact_root = artifact_root or self.workspace
        expected = rows[0] if rows else {}
        method_documentation_expected = expected.get(
            "method_documentation_expected",
            expected.get("method_headers_expected", 0),
        )
        headers = [
            "Submission", "Submission status", "Build status", "Runtime status",
            "Output comparison",
            "Differing lines",
            "Runtime diff",
            f"Methods found (expected: {expected.get('methods_expected', 0)})",
            f"Required files found (expected: {expected.get('required_files_expected', 0)})",
            f"Method documentation found (expected: {method_documentation_expected})",
        ]
        table_rows = [
            [
                relative_markdown_link(
                    str(row.get("display_name", row["submission"])),
                    self.workspace / "students" / str(row["submission"]),
                    summary_path,
                ),
                self._summary_status(str(row["submission_status"])),
                self._summary_status(str(row["build_status"])),
                self._summary_status(str(row["runtime_status"])),
                self._summary_status(str(row.get("output_comparison", "not available"))),
                str(row["different_line_count"])
                if row.get("different_line_count") is not None else "n/a",
                (
                    relative_markdown_link(
                        "runtime-output.diff",
                        artifact_root / "students" / str(row["submission"])
                        / "runtime-output.diff",
                        summary_path,
                    )
                    if (
                        artifact_root / "students" / str(row["submission"])
                        / "runtime-output.diff"
                    ).is_file()
                    else "n/a"
                ),
                str(row["methods_found"]), str(row["required_files_found"]),
                str(
                    row.get(
                        "method_documentation_found",
                        row.get("method_headers_found", 0),
                    )
                ),
            ]
            for row in rows
        ]
        widths = [
            max([len(headers[index])] + [len(row[index]) for row in table_rows])
            for index in range(len(headers))
        ]
        format_row = lambda values: "| " + " | ".join(
            value.ljust(widths[index]) for index, value in enumerate(values)
        ) + " |"
        separator = "| " + " | ".join(
            "-" * max(3, width) for width in widths
        ) + " |"
        workspace_link = relative_markdown_link(
            relative_markdown_path(self.workspace, summary_path),
            self.workspace,
            summary_path,
        )
        lines = [
            f"# {title}", "",
            f"Workspace: {workspace_link}  ",
            f"Ran at: {run_time}  ",
            f"Submissions processed in this run: "
            f"{processed_count if processed_count is not None else len(rows)}  ",
            f"Total submissions in workspace: "
            f"{total_count if total_count is not None else len(rows)}", "",
            format_row(headers), separator,
            *(format_row(row) for row in table_rows),
        ]
        if history:
            lines.extend(["", "## Run History", ""])
            for record in history:
                if not isinstance(record, dict):
                    continue
                path_value = record.get("path")
                if not isinstance(path_value, str):
                    continue
                relative_path = path_value.removeprefix("<workspace-path>/")
                history_path = self.workspace / relative_path
                history_label = Path(relative_path).as_posix()
                submissions = record.get("submissions", [])
                submission_count = (
                    len(submissions) if isinstance(submissions, list) else 0
                )
                lines.append(
                    f"- `{record.get('ran_at', 'unknown time')}`: "
                    f"{relative_markdown_link(history_label, history_path, summary_path)} "
                    f"({submission_count} submissions)"
                )
        return "\n".join(lines) + "\n"

    @staticmethod
    def _load_summary_state(state_path: Path) -> dict[str, object]:
        """Load cumulative reporting state without silently discarding invalid history.

        :param state_path: JSON file storing cumulative summary rows and history.
        :return: Existing state mapping, or an empty mapping.
        :raises ValueError: If existing state is malformed.
        :raises OSError: If an existing state file cannot be read.
        """
        if not state_path.is_file():
            return {}
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise ValueError(f"Invalid reporting state in '{state_path}': {error}") from error
        if (
            not isinstance(state, dict)
            or not isinstance(state.get("rows", []), list)
            or not isinstance(state.get("history", []), list)
        ):
            raise ValueError(f"Invalid reporting state in '{state_path}'.")
        return state

    @staticmethod
    def _merge_summary_rows(
        previous: object, current: list[dict[str, object]]
    ) -> list[dict[str, object]]:
        """Merge newly reported rows into the cumulative submission table.

        :param previous: Previously stored summary rows.
        :param current: Rows produced by the current reporting command.
        :return: One latest row per submission, sorted by identifier.
        """
        merged: dict[str, dict[str, object]] = {}
        if isinstance(previous, list):
            for row in previous:
                if isinstance(row, dict) and isinstance(row.get("submission"), str):
                    merged[row["submission"]] = row
        for row in current:
            merged[str(row["submission"])] = row
        return [merged[name] for name in sorted(merged)]

    @staticmethod
    def _summary_status(status: str) -> str:
        """Add a portable colored indicator to a Markdown status value.

        :param status: Grading status to display in the summary table.
        :return: Status prefixed with a colored Unicode indicator.
        """
        difference_labels = {"newline diff", "case diff", "whitespace diff"}
        if status == "exact match" or (
            status and set(status.split(", ")).issubset(difference_labels)
        ):
            return f"✅ {status}"
        if status.startswith("manual review"):
            return f"⚠️ {status}"
        indicator = {
            "pass": "✅", "fail": "❌", "warning": "⚠️", "skipped": "⚠️",
            "manual review": "⚠️",
        }.get(status, "ℹ️")
        return f"{indicator} {status}"

    def _display_workspace_path(self, path: Path) -> str:
        """Render a workspace path relative to the reported workspace root.

        :param path: Path located inside this workspace.
        :return: Short path with a ``<workspace-path>/`` prefix hint, or the
            original path when it is outside the workspace.
        """
        try:
            return f"<workspace-path>/{path.relative_to(self.workspace).as_posix()}"
        except ValueError:
            return str(path)

    @staticmethod
    def _colorize(text: str, color: str) -> str:
        """Apply a terminal color when output is an interactive terminal.

        :param text: Console text to format.
        :param color: ANSI color name supported by this reporter.
        :return: Colored text for interactive output, otherwise unchanged text.
        """
        if not os.environ.get("NO_COLOR") and sys.stdout.isatty():
            colors = {
                "red": "\033[31m", "green": "\033[32m", "yellow": "\033[33m",
                "blue": "\033[34m", "cyan": "\033[36m",
            }
            prefix = colors.get(color)
            if prefix:
                return f"{prefix}{text}\033[0m"
        return text

    @classmethod
    def _colorize_status(cls, status: str) -> str:
        """Color a grading status according to its outcome.

        :param status: Build or runtime status to display.
        :return: Colorized status when supported by the terminal.
        """
        color = {
            "pass": "green", "fail": "red", "warning": "yellow",
            "skipped": "yellow", "manual_review": "yellow",
        }.get(status, "cyan")
        return cls._colorize(status, color)

    def _process_submission(
        self,
        submission_root: Path,
        metadata: dict[str, object],
        run_time: str,
        update_status: Callable[[str], None],
    ) -> dict[str, object]:
        """Prepare and evaluate one submission without stopping the cohort.

        :param submission_root: Student-only normalized submission directory.
        :param metadata: Submission metadata loaded from disk.
        :param run_time: UTC timestamp shared by this reporting run.
        :param update_status: Callback used to show the active reporting phase.
        :return: Report data including criteria, paths, and diagnostics.
        """
        report_root = submission_root
        update_status("preparing build workspace")
        build_root, teacher_files, replaced_files = self._prepare_build_workspace(
            submission_root, metadata
        )
        build_log = report_root / "build-output.log"
        runtime_log = report_root / "runtime-output.log"
        update_status("building")
        build_status, build_output, executable = self._build(build_root)
        build_log.write_text(build_output, encoding="utf-8")
        update_status("running")
        runtime_status, runtime_output = self._run(build_root, executable, build_status)
        runtime_log.write_text(runtime_output, encoding="utf-8")
        generated_output_path = submission_root / "generatedOutputFile.txt"
        generated_output_source = next(
            (
                candidate for candidate in (
                    build_root / "generatedOutputFile.txt",
                    build_root / "build" / "generatedOutputFile.txt",
                ) if candidate.is_file()
            ),
            None,
        )
        generated_output_path.unlink(missing_ok=True)
        if generated_output_source is not None:
            shutil.copy2(generated_output_source, generated_output_path)
        update_status("generating runtime diff")
        generated_output = (
            generated_output_path.read_text(encoding="utf-8", errors="replace")
            if generated_output_path.is_file() else None
        )
        runtime_diff = self._generate_runtime_diff(submission_root, generated_output)
        legacy_details = self._collect_legacy_details(
            build_root, metadata.get("student_files", metadata.get("files", []))
        )
        workflow_flags = self._collect_workflow_flags(
            metadata, teacher_files, replaced_files, generated_output
        )
        expected_output = self._check_expected_output(generated_output)
        count_match = re.search(r"\((\d+) differing lines?\):", expected_output)
        different_line_count = int(count_match.group(1)) if count_match else None
        existing_findings_path = submission_root / "automated-findings.json"
        existing_findings: list[AutomatedFinding] = []
        if existing_findings_path.is_file():
            loaded_findings = json.loads(
                existing_findings_path.read_text(encoding="utf-8")
            )
            if isinstance(loaded_findings, list):
                existing_findings = [
                    item for item in loaded_findings
                    if isinstance(item, dict) and item.get("source") == "importer"
                ]
        automated_findings = [
            *existing_findings,
            *self._automated_findings(build_status, legacy_details),
        ]
        student_files = metadata.get("student_files", metadata.get("files", []))
        criteria: list[CriterionResult] = [
            {
                "id": "submission.files",
                "status": "pass" if isinstance(student_files, list) and student_files else "manual_review",
                "evidence": f"Student files: {student_files}",
                "automated": True,
            },
            {
                "id": "build.success",
                "status": build_status,
                "evidence": self._display_workspace_path(build_log),
                "automated": True,
            },
            {
                "id": "runtime.execution",
                "status": runtime_status,
                "evidence": self._display_workspace_path(runtime_log),
                "automated": True,
            },
            {
                "id": "manual.review",
                "status": "manual_review",
                "evidence": (
                    "Review rubric-checklist.md; use overrides.json only for "
                    "structured corrections to automated findings."
                ),
                "automated": False,
            },
        ]
        if metadata.get("warnings"):
            criteria.append({
                "id": "submission.warnings",
                "status": "warning",
                "evidence": str(metadata["warnings"]),
                "automated": True,
            })
        metadata.pop("source_diffs", None)
        metadata.update({
            "build_workspace": str(build_root),
            "teacher_files": teacher_files,
            "replaced_template_files": replaced_files,
            "runtime_diff": {
                "status": runtime_diff.status,
                "artifact": self._display_workspace_path(runtime_diff.artifact),
                "generated_output": self._display_workspace_path(runtime_diff.generated_output),
                "reference": (
                    self._display_workspace_path(runtime_diff.reference_path)
                    if runtime_diff.reference_path is not None else None
                ),
                "detail": runtime_diff.detail,
            },
            "last_reported_at": run_time,
            "build_log": str(build_log),
            "runtime_log": str(runtime_log),
            "criteria": criteria,
            "rule_configuration": self.rule_configuration,
        })
        update_status("writing report")
        (submission_root / "submission_metadata.json").write_text(
            json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
        )
        (submission_root / "automated-findings.json").write_text(
            json.dumps(automated_findings, indent=2) + "\n", encoding="utf-8"
        )
        overrides = report_root / "overrides.json"
        if not overrides.exists():
            overrides.write_text("{}\n", encoding="utf-8")
        return {
            "metadata": metadata,
            "workspace_root": self.workspace,
            "student_root": submission_root,
            "build_root": build_root,
            "build_status": build_status,
            "runtime_status": runtime_status,
            "build_log": build_log,
            "runtime_log": runtime_log,
            "runtime_diff": runtime_diff,
            "output_comparison": expected_output.split(" (", 1)[0].split(":", 1)[0],
            "different_line_count": different_line_count,
            "criteria": criteria,
            "legacy_details": legacy_details,
            "workflow_flags": workflow_flags,
            "automated_findings": automated_findings,
        }

    @staticmethod
    def _automated_findings(
        build_status: str,
        legacy_details: dict[str, object],
    ) -> list[AutomatedFinding]:
        """Build normalized automated rubric findings from report results.

        :param build_status: Build outcome reported for the submission.
        :param legacy_details: Method and documentation evidence collected by
            the reporter.
        :return: One finding for each automated check instance.
        """
        findings: list[AutomatedFinding] = [{
            "id": "build.success",
            "source": "reporter",
            "check": "build.success",
            "status": (
                "pass" if build_status == "pass"
                else "fail" if build_status == "fail"
                else "not_run"
            ),
            "values": {},
            "evidence": ["build-output.log"],
        }]
        methods = legacy_details.get("methods", {})
        if isinstance(methods, dict):
            for class_name, results in methods.items():
                if not isinstance(results, list):
                    continue
                for result in results:
                    text = str(result)
                    qualified_name = text.split(": ", 1)[-1]
                    method_name = qualified_name.rsplit("::", 1)[-1]
                    values = {
                        "method.key": qualified_name.replace("::", "."),
                        "method.name": method_name,
                        "method.qualified_name": qualified_name,
                        "method.signature": qualified_name,
                    }
                    findings.append({
                        "id": f"method.exists:{qualified_name}",
                        "source": "reporter",
                        "check": "method.exists",
                        "status": "pass" if text.startswith("FOUND") else "fail",
                        "values": values,
                        "evidence": ["report.txt"],
                    })
        documentation = legacy_details.get("method_documentation", {})
        if isinstance(documentation, dict):
            for results in documentation.values():
                if not isinstance(results, list):
                    continue
                for result in results:
                    if not hasattr(result, "qualified_name"):
                        continue
                    qualified_name = str(result.qualified_name)
                    method_name = qualified_name.rsplit("::", 1)[-1]
                    values = {
                        "method.key": qualified_name.replace("::", "."),
                        "method.name": method_name,
                        "method.qualified_name": qualified_name,
                        "method.signature": qualified_name,
                    }
                    findings.append({
                        "id": f"method.documentation:{qualified_name}",
                        "source": "reporter",
                        "check": "method.documentation",
                        "status": "pass" if result.found else "fail",
                        "values": values,
                        "evidence": ["report.txt"],
                    })
        return findings

    def _generate_runtime_diff(
        self, submission_root: Path, generated_output: str | None
    ) -> RuntimeDiffResult:
        """Compare the student's generated output file with the TA output.

        :param submission_root: Normalized student directory containing the
            report artifacts.
        :param generated_output: Contents of ``generatedOutputFile.txt``, or
            ``None`` when the student did not create the file.
        :return: Runtime comparison status and the generated diff artifact.
        :raises OSError: If the diff artifact or temporary comparison inputs
            cannot be written.
        """
        artifact = submission_root / "runtime-output.diff"
        generated_output_path = submission_root / "generatedOutputFile.txt"
        reference_path = self._find_expected_output_reference()
        if generated_output is None:
            detail = "Student generatedOutputFile.txt was not produced."
            self._write_runtime_diff_diagnostic(
                artifact, "missing generated output", generated_output_path, reference_path, detail
            )
            return RuntimeDiffResult(
                "missing generated output", artifact, generated_output_path, reference_path, detail
            )
        if reference_path is None:
            detail = "No TA-generated output reference was imported."
            self._write_runtime_diff_diagnostic(
                artifact, "missing reference", generated_output_path, None, detail
            )
            return RuntimeDiffResult(
                "missing reference", artifact, generated_output_path, None, detail
            )

        try:
            reference_bytes = reference_path.read_bytes()
            if b"\x00" in reference_bytes or "\x00" in generated_output:
                detail = "Binary content is not a generated text-output comparison."
                self._write_runtime_diff_diagnostic(
                    artifact, "binary", generated_output_path, reference_path, detail
                )
                return RuntimeDiffResult(
                    "binary", artifact, generated_output_path, reference_path, detail
                )
            expected_output = reference_bytes.decode("utf-8", errors="replace")
            actual_output = self._normalize_line_endings(generated_output)
            expected_output = self._normalize_line_endings(expected_output)
            with tempfile.TemporaryDirectory(
                prefix=".runtime-diff-", dir=self.workspace
            ) as temporary_directory:
                temporary_root = Path(temporary_directory)
                temporary_reference = temporary_root / "teacher-output"
                temporary_student = temporary_root / "student-output"
                temporary_reference.write_text(expected_output, encoding="utf-8")
                temporary_student.write_text(actual_output, encoding="utf-8")
                status, diff_output, detail = self._run_git_diff(
                    temporary_reference, temporary_student
                )
                if status != "error":
                    diff_output = self._rewrite_runtime_diff_paths(
                        diff_output,
                        temporary_reference,
                        temporary_student,
                        reference_path,
                        generated_output_path,
                    )
        except (OSError, UnicodeError) as error:
            detail = f"Runtime output comparison could not be read: {error}"
            self._write_runtime_diff_diagnostic(
                artifact, "unreadable", generated_output_path, reference_path, detail
            )
            return RuntimeDiffResult(
                "unreadable", artifact, generated_output_path, reference_path, detail
            )

        if status == "error":
            self._write_runtime_diff_diagnostic(
                artifact, "unreadable", generated_output_path, reference_path, detail
            )
            return RuntimeDiffResult(
                "unreadable", artifact, generated_output_path, reference_path, detail
            )
        artifact.write_text(diff_output, encoding="utf-8")
        comparison_status = "identical" if status == "identical" else "different"
        return RuntimeDiffResult(
            comparison_status, artifact, generated_output_path, reference_path, detail
        )

    def _find_expected_output_reference(self) -> Path | None:
        """Find the first imported TA-generated output reference.

        :return: Stable first reference whose filename identifies it as output,
            or ``None`` when the teacher reference directory has no such file.
        """
        references = self.workspace / "references" / "teacher"
        candidates = sorted(
            path for path in references.rglob("*")
            if path.is_file()
            and "output" in path.name.lower()
            and path.suffix.lower() in {".txt", ".log", ".out"}
        ) if references.is_dir() else []
        return candidates[0] if candidates else None

    @staticmethod
    def _runtime_output_status(runtime_output: str) -> str | None:
        """Classify runtime logs that cannot contain executable stdout.

        :param runtime_output: Full runtime log captured by the reporter.
        :return: Explicit unavailable status, or ``None`` for executable output.
        """
        statuses = (
            ("Runtime skipped", "skipped"),
            ("Runtime timed out", "timed out"),
            ("Runtime could not start", "could not start"),
        )
        for prefix, status in statuses:
            if runtime_output.startswith(prefix):
                return status
        return None

    def _rewrite_runtime_diff_paths(
        self,
        diff_output: str,
        temporary_reference: Path,
        temporary_student: Path,
        reference_path: Path,
        runtime_log: Path,
    ) -> str:
        """Replace temporary Git input names with useful workspace annotations.

        :param diff_output: Unified diff emitted by Git for temporary files.
        :param temporary_reference: Temporary TA-output input path.
        :param temporary_student: Temporary student-output input path.
        :param reference_path: Imported TA-generated output path.
        :param runtime_log: Persistent student runtime-log path used as the
            student-side annotation.
        :return: Diff text whose headers identify the real workspace inputs.
        """
        temporary_reference_path = self._git_diff_path(temporary_reference)
        temporary_student_path = self._git_diff_path(temporary_student)
        reference_label = reference_path.relative_to(self.workspace).as_posix()
        runtime_label = runtime_log.relative_to(self.workspace).as_posix()
        return diff_output.replace(
            f"a/{temporary_reference_path}", f"a/{reference_label}"
        ).replace(
            f"b/{temporary_student_path}", f"b/{runtime_label}"
        )

    @staticmethod
    def _write_runtime_diff_diagnostic(
        artifact: Path,
        status: str,
        runtime_log: Path,
        reference_path: Path | None,
        detail: str,
    ) -> None:
        """Write an explicit artifact when runtime output cannot be diffed.

        :param artifact: Destination ``runtime-output.diff`` file.
        :param status: Comparison state shown to the grader.
        :param runtime_log: Generated output file expected for the submission.
        :param reference_path: Imported TA output path, if one was found.
        :param detail: Human-readable reason for the unavailable comparison.
        """
        reference_label = str(reference_path) if reference_path else "not found"
        artifact.write_text(
            "# Git diff unavailable\n"
            f"# Status: {status}\n"
            f"# Student generated output: {runtime_log}\n"
            f"# TA-generated output: {reference_label}\n"
            f"# Details: {detail}\n",
            encoding="utf-8",
        )

    def _run_git_diff(
        self, reference_path: Path | str, student_path: Path | str
    ) -> tuple[str, str, str]:
        """Run Git's no-index comparison with stable workspace-relative paths.

        :param reference_path: TA reference file or a null-device path when it
            is missing.
        :param student_path: Student file or a null-device path when it is
            missing.
        :return: Status (``identical``, ``different``, ``binary difference``,
            or ``error``), diff text, and diagnostic detail.
        """
        arguments = [
            "git", "diff", "--no-index", "--no-ext-diff", "--no-color",
            "--unified=3", "--", self._git_diff_path(reference_path),
            self._git_diff_path(student_path),
        ]
        try:
            result = subprocess.run(
                arguments,
                cwd=self.workspace,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as error:
            return "error", "", str(error)
        output = result.stdout
        if result.returncode == 0:
            return "identical", output, "Git reported no differences."
        if result.returncode == 1:
            if "Binary files" in output:
                return "binary difference", output, "Git detected binary file differences."
            return "different", output, "Git unified diff generated."
        detail = result.stderr.strip() or output.strip() or (
            f"git diff exited with status {result.returncode}"
        )
        return "error", "", detail

    def _git_diff_path(self, path: Path | str) -> str:
        """Render a comparison path relative to the reporting workspace.

        :param path: Workspace path or null-device path passed to Git.
        :return: Stable command-line path that avoids absolute workspace names
            in generated diff annotations.
        """
        if isinstance(path, str):
            return path
        return path.relative_to(self.workspace).as_posix()

    def _collect_workflow_flags(
        self,
        metadata: dict[str, object],
        teacher_files: list[str],
        replaced_files: list[str],
        generated_output: str | None,
    ) -> dict[str, object]:
        """Collect workflow-required provenance and review flags.

        :param metadata: Submission metadata loaded from disk.
        :param teacher_files: Template files copied into the build workspace.
        :param replaced_files: Template files overlaid by student files.
        :param generated_output: Contents of the student's generated output
            file, or ``None`` when it was not created.
        :return: Serializable workflow flags for the human-readable report.
        """
        original_filename = str(metadata.get("original_filename", ""))
        warnings = metadata.get("warnings", [])
        if not isinstance(warnings, list):
            warnings = [str(warnings)]
        teacher_metadata = self.workspace / "references" / "teacher_metadata.json"
        ignored_template_files = 0
        if teacher_metadata.is_file():
            imported = json.loads(teacher_metadata.read_text(encoding="utf-8"))
            ignored = imported.get("ignored_template_files", [])
            ignored_template_files = len(ignored) if isinstance(ignored, list) else 0
        flags: dict[str, object] = {}
        if metadata.get("recovered_from_archive"):
            flags["Recovered from submitted archive"] = True
        if "[LATE]" in original_filename:
            flags["Original filename contains [LATE]"] = True
        if warnings:
            flags["Submission warnings"] = [str(warning) for warning in warnings]
        if not teacher_files:
            flags["Template provenance"] = "No teacher template files were imported."
        if ignored_template_files:
            flags["Ignored template files"] = ignored_template_files
        if replaced_files:
            flags["Student files replacing template files"] = replaced_files
        mismatches = self._configuration_mismatches(metadata, teacher_files)
        if mismatches:
            flags["Configuration mismatches"] = mismatches
        expected_output = self._check_expected_output(generated_output)
        if not expected_output.startswith("exact match "):
            flags["Expected output"] = expected_output
        if self.code_analyzer_path is None:
            flags["Similarity analysis"] = "Not run; no CodeAnalyzer was configured."
        return flags

    def _configuration_mismatches(
        self, metadata: dict[str, object], teacher_files: list[str]
    ) -> list[str]:
        """Identify likely differences between rules and imported materials.

        :param metadata: Submission metadata containing required file names.
        :param teacher_files: Files extracted from the teacher template.
        :return: Specific configuration warnings requiring TA review.
        """
        mismatches: list[str] = []
        configuration = self._load_rule_configuration()
        if configuration == {} and self.rule_configuration != "workspace metadata":
            mismatches.append(
                f"Configuration could not be loaded: {self.rule_configuration}"
            )
        if not teacher_files:
            mismatches.append("No teacher template files were imported.")
        return mismatches

    def _check_expected_output(self, generated_output: str | None) -> str:
        """Compare generatedOutputFile.txt with the expected-output reference.

        :param generated_output: Contents of the student's generated output
            file, or ``None`` when the file was not created.
        :return: Comparison status and evidence for the report.
        """
        if generated_output is None:
            return "not available: generatedOutputFile.txt was not created."
        reference_path = self._find_expected_output_reference()
        if reference_path is None:
            return "not available: no expected-output reference was imported."
        expected = reference_path.read_text(encoding="utf-8", errors="replace")
        actual = self._normalize_line_endings(generated_output)
        reference = self._normalize_line_endings(expected)
        actual_lines = self._remove_empty_lines(actual.split("\n"))
        reference_lines = self._remove_empty_lines(reference.split("\n"))
        casefold_actual = [line.casefold() for line in actual_lines]
        casefold_reference = [line.casefold() for line in reference_lines]
        case_sensitive_compact_actual = ["".join(line.split()) for line in actual_lines]
        case_sensitive_compact_reference = ["".join(line.split()) for line in reference_lines]
        compact_actual = ["".join(line.split()) for line in casefold_actual]
        compact_reference = ["".join(line.split()) for line in casefold_reference]
        difference_types: list[str] = []
        if actual != reference and self._empty_line_positions(actual) != self._empty_line_positions(reference):
            difference_types.append("newline diff")
        if case_sensitive_compact_actual != case_sensitive_compact_reference:
            difference_types.append("case diff")
        if casefold_actual != casefold_reference:
            difference_types.append("whitespace diff")
        substantive_difference = compact_actual != compact_reference
        if substantive_difference:
            status = "manual review"
        else:
            status = ", ".join(difference_types) if difference_types else "exact match"
        different_lines = self._different_line_count(
            compact_actual,
            compact_reference,
        )
        line_label = "line" if different_lines == 1 else "lines"
        return (
            f"{status} ({different_lines} differing {line_label}): "
            f"compared with {reference_path.name}."
        )

    @staticmethod
    def _extract_program_output(runtime_log: str) -> str:
        """Extract student stdout from the generated runtime log.

        :param runtime_log: Runtime log containing stdout and reporter
            diagnostics.
        :return: Student stdout without stderr or the exit-status footer.
        """
        if runtime_log.startswith("Runtime skipped") or runtime_log.startswith(
            ("Runtime timed out", "Runtime could not start")
        ):
            return runtime_log
        output = runtime_log.split("\n[stderr]\n", 1)[0]
        return output.split("\n[exit status:", 1)[0]

    @staticmethod
    def _normalize_line_endings(value: str) -> str:
        """Normalize platform-specific line endings for output comparison.

        :param value: Program or expected output text.
        :return: Text using newline characters consistently.
        """
        return value.replace("\r\n", "\n").replace("\r", "\n")

    @staticmethod
    def _remove_empty_lines(lines: list[str]) -> list[str]:
        """Remove blank lines while preserving non-blank output lines.

        :param lines: Output split into normalized lines.
        :return: Lines excluding empty or whitespace-only lines.
        """
        return [line for line in lines if line.strip()]

    @staticmethod
    def _empty_line_positions(value: str) -> list[int]:
        """Record the positions of empty lines in normalized output.

        :param value: Output text with normalized line endings.
        :return: Zero-based positions occupied by empty or whitespace-only
            lines.
        """
        return [index for index, line in enumerate(value.split("\n")) if not line.strip()]

    @staticmethod
    def _different_line_count(actual: list[str], expected: list[str]) -> int:
        """Count substantive line differences between two outputs.

        :param actual: Student output lines with empty lines removed.
        :param expected: TA reference lines with empty lines removed.
        :return: Number of changed, inserted, or removed substantive lines.
        """
        matcher = difflib.SequenceMatcher(a=actual, b=expected)
        return sum(
            max(i2 - i1, j2 - j1)
            for tag, i1, i2, j1, j2 in matcher.get_opcodes()
            if tag != "equal"
        )

    def _collect_legacy_details(
        self, build_root: Path, student_files_value: object
    ) -> dict[str, object]:
        """Collect the detailed sections from the legacy report style.

        :param build_root: Prepared source tree for one submission.
        :param student_files_value: Student-provided file names from submission
            metadata; only these files are checked for headers and methods.
        :return: Serializable header, method, and check details.
        """
        configuration = self._load_rule_configuration()
        source_files = sorted(
            path for path in build_root.rglob("*")
            if path.is_file()
            and path.suffix.lower() in {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp"}
            and "build" not in path.parts
        )
        student_files = (
            {name for name in student_files_value if isinstance(name, str)}
            if isinstance(student_files_value, list)
            else set()
        )
        student_source_files = [
            path for path in source_files
            if path.relative_to(build_root).as_posix() in student_files
            or path.name in student_files
        ]
        headers: list[str] = []
        for source_file in student_source_files:
            header_content = self._file_header_content(source_file)
            relative_path = source_file.relative_to(build_root)
            if header_content is None:
                headers.append(f"MISSING header comment: {relative_path}")
            else:
                headers.append(
                    f"FOUND header comment: {relative_path}\n{header_content}"
                )

        methods: dict[str, list[str]] = {}
        method_documentation: dict[str, list[_MethodDocumentation]] = {}
        configured_methods = configuration.get("methods", {})
        method_matches = self._parse_cpp_methods(student_source_files)
        if isinstance(configured_methods, Mapping):
            for clazz, class_methods in configured_methods.items():
                if not isinstance(clazz, str) or not isinstance(class_methods, Mapping):
                    continue
                results: list[str] = []
                documentation_results: list[_MethodDocumentation] = []
                for method_name in class_methods:
                    if not isinstance(method_name, str):
                        continue
                    qualified = f"{clazz}::{method_name}"
                    status = (
                        "FOUND"
                        if (clazz, method_name) in method_matches
                        else "MISSING"
                    )
                    results.append(f"{status}: {qualified}")
                    documentation_results.append(
                        self._find_method_documentation(
                            student_source_files,
                            clazz,
                            method_name,
                            method_matches,
                        )
                    )
                methods[clazz] = results
                method_documentation[clazz] = documentation_results

        extra_credit = configuration.get("extra_credit", {})
        if isinstance(extra_credit, Mapping) and extra_credit.get("enabled"):
            gtest_check = (
                "Configured legacy check (not executed by workspace reporter): "
                f"{extra_credit.get('args', [])}"
            )
        else:
            gtest_check = "No extra-credit/GTest check configured."
        options = configuration.get("options", {})
        output_check = (
            "Configured; inspect captured build output."
            if isinstance(options, Mapping) and options.get("check_build")
            else "No output-check rule configured."
        )
        return {
            "headers": headers or ["No C/C++ source files found."],
            "methods": methods,
            "method_documentation": method_documentation,
            "methods_found": sum(
                str(result).startswith("FOUND")
                for results in methods.values() for result in results
            ),
            "methods_expected": sum(len(results) for results in methods.values()),
            "method_documentation_found": sum(
                result.found
                for results in method_documentation.values()
                for result in results
            ),
            "method_documentation_expected": sum(
                len(results) for results in method_documentation.values()
            ),
            "gtest_check": gtest_check,
            "output_check": output_check,
        }

    def _load_rule_configuration(self) -> dict[str, object]:
        """Load the milestone configuration associated with this workspace.

        :return: Configuration mapping, or an empty mapping when unavailable.
        """
        metadata = json.loads(
            (self.workspace / "workspace.json").read_text(encoding="utf-8")
        )
        configuration_path = metadata.get("milestone_configuration")
        if not isinstance(configuration_path, str) or not configuration_path:
            return {}
        path = Path(configuration_path).expanduser()
        if not path.is_file():
            candidate = self.workspace.parent / path
            path = candidate if candidate.is_file() else path
        if not path.is_file():
            return {}
        configuration = json.loads(path.read_text(encoding="utf-8"))
        return configuration if isinstance(configuration, dict) else {}

    @staticmethod
    def _find_method_documentation(
        source_files: list[Path],
        clazz: str,
        method_name: str,
        method_matches: dict[tuple[str, str], list[_CppMethodMatch]] | None = None,
    ) -> _MethodDocumentation:
        """Collect source evidence for one configured method.

        :param source_files: C/C++ source files to inspect.
        :param clazz: Class containing the configured method.
        :param method_name: Method name to locate.
        :param method_matches: Optional parsed method index to reuse.
        :return: Method existence, header, and body-comment evidence.
        """
        qualified_name = f"{clazz}::{method_name}"
        matches = method_matches or WorkspaceReporter._parse_cpp_methods(source_files)
        match = next(iter(matches.get((clazz, method_name), ())), None)
        if match is None:
            return _MethodDocumentation(
                qualified_name,
                False,
                (),
                (),
                (),
            )

        lines = match.source_file.read_text(
            encoding="utf-8", errors="replace"
        ).splitlines()
        header_lines = tuple(
            _SourceLine(line_number, lines[line_number - 1].rstrip())
            for line_number in range(match.header_start_line, match.header_end_line + 1)
            if 0 < line_number <= len(lines)
        )
        header_documentation = tuple(
            WorkspaceReporter._preceding_documentation(lines, match.header_start_line)
        )
        body_documentation = (
            tuple(
                WorkspaceReporter._comment_source_lines(
                    lines,
                    match.body_start_line,
                    match.body_end_line,
                    match.body_start_column,
                    match.body_end_column,
                )
            )
            if (
                match.body_start_line is not None
                and match.body_start_column is not None
                and match.body_end_line is not None
                and match.body_end_column is not None
            )
            else ()
        )
        return _MethodDocumentation(
            qualified_name,
            bool(header_documentation or body_documentation),
            header_lines,
            header_documentation,
            body_documentation,
        )

    @staticmethod
    def _preceding_documentation(
        lines: list[str], header_start_line: int
    ) -> list[_SourceLine]:
        """Return the contiguous documentation immediately before a method.

        :param lines: Source lines containing the method.
        :param header_start_line: One-based first line of the method header.
        :return: Comment lines directly preceding the method, in source order.
        """
        previous = header_start_line - 2
        while previous >= 0 and not lines[previous].strip():
            previous -= 1
        if previous < 0:
            return []

        stripped = lines[previous].strip()
        if stripped.startswith("//"):
            start = previous
            while start > 0 and lines[start - 1].strip().startswith("//"):
                start -= 1
            return [
                _SourceLine(line_number, lines[line_number - 1].rstrip())
                for line_number in range(start + 1, previous + 2)
            ]

        if "*/" not in stripped and not stripped.startswith("*"):
            return []
        start = previous
        while start >= 0:
            if "/*" in lines[start]:
                return [
                    _SourceLine(line_number, lines[line_number - 1].rstrip())
                    for line_number in range(start + 1, previous + 2)
                ]
            start -= 1
        return []

    @staticmethod
    def _comment_source_lines(
        lines: list[str],
        start_line: int,
        end_line: int,
        start_column: int = 1,
        end_column: int | None = None,
    ) -> list[_SourceLine]:
        """Extract C/C++ comment text from an inclusive source-line range.

        :param lines: Complete source file split into lines.
        :param start_line: One-based first line to inspect.
        :param end_line: One-based final line to inspect.
        :param start_column: One-based first column to inspect on the first
            source line.
        :param end_column: One-based final column to inspect on the final
            source line, or ``None`` to inspect through the line end.
        :return: Source lines containing comments, retaining their line numbers.
        """
        comments: list[_SourceLine] = []
        in_block_comment = False
        first_line = max(1, start_line)
        last_line = min(len(lines), end_line)
        for line_number in range(first_line, last_line + 1):
            line_start = start_column - 1 if line_number == first_line else 0
            line_end = (
                end_column
                if line_number == last_line and end_column is not None
                else len(lines[line_number - 1])
            )
            line = lines[line_number - 1][line_start:line_end]
            index = 0
            fragments: list[str] = []
            quote: str | None = None
            while index < len(line):
                if in_block_comment:
                    closing = line.find("*/", index)
                    if closing < 0:
                        fragments.append(line[index:])
                        index = len(line)
                    else:
                        fragments.append(line[index:closing + 2])
                        index = closing + 2
                        in_block_comment = False
                    continue
                if quote is not None:
                    if line[index] == "\\":
                        index += 2
                    elif line[index] == quote:
                        quote = None
                        index += 1
                    else:
                        index += 1
                    continue
                if line.startswith("//", index):
                    fragments.append(line[index:])
                    break
                if line.startswith("/*", index):
                    fragments.append("/*")
                    in_block_comment = True
                    index += 2
                    continue
                if line[index] in {'"', "'"}:
                    quote = line[index]
                index += 1
            if fragments:
                comments.append(_SourceLine(line_number, "".join(fragments).strip()))
        return comments

    @staticmethod
    def _method_header_content(
        source_files: list[Path],
        clazz: str,
        method_name: str,
        method_matches: dict[tuple[str, str], list[_CppMethodMatch]] | None = None,
    ) -> str | None:
        """Return the preceding documentation for a method implementation.

        :param source_files: C/C++ source files to inspect.
        :param clazz: Class containing the configured method.
        :param method_name: Method name to locate.
        :return: Comment content when a matching implementation is documented,
            otherwise ``None``.
        """
        documentation = WorkspaceReporter._find_method_documentation(
            source_files, clazz, method_name, method_matches
        )
        if not documentation.header_documentation:
            return None
        return "\n".join(item.text.strip() for item in documentation.header_documentation)

    @staticmethod
    def _parse_cpp_methods(
        source_files: list[Path],
    ) -> dict[tuple[str, str], list[_CppMethodMatch]]:
        """Parse configured-looking C++ methods from source files.

        :param source_files: C and C++ source files to inspect.
        :return: Matches keyed by unqualified class and method names.
        :raises OSError: If a source file cannot be read.

        This intentionally provides the small subset of parsing needed by the
        report: it tracks class bodies, qualified names, balanced parentheses,
        and method-definition bodies. Comments and literals are masked before
        tokenization, so text resembling a method does not count. A declaration
        without a body is deliberately not considered an implementation.
        """
        matches: dict[tuple[str, str], list[_CppMethodMatch]] = {}
        for source_file in source_files:
            source = source_file.read_text(encoding="utf-8", errors="replace")
            tokens = WorkspaceReporter._tokenize_cpp(source)
            class_ranges = WorkspaceReporter._class_ranges(tokens)
            for index, token in enumerate(tokens):
                if token.value != "(" or index == 0:
                    continue
                method_token = tokens[index - 1]
                if not re.fullmatch(r"[A-Za-z_]\w*", method_token.value):
                    continue
                close_index = WorkspaceReporter._matching_token(
                    tokens, index, "(", ")"
                )
                if close_index is None:
                    continue
                terminator_index = WorkspaceReporter._method_terminator_index(
                    tokens, close_index
                )
                if terminator_index is None:
                    continue
                qualifier = WorkspaceReporter._qualified_class_before(
                    tokens, index - 1
                )
                enclosing_class = next(
                    (
                        class_name
                        for start, end, class_name in sorted(
                            class_ranges, reverse=True
                        )
                        if start < index < end
                        and WorkspaceReporter._is_class_member(tokens, start, index)
                    ),
                    None,
                )
                class_name = qualifier or enclosing_class
                if class_name is None:
                    continue
                header_start_index = index - 1
                while (
                    header_start_index > 0
                    and tokens[header_start_index - 1].value
                    not in {";", "{", "}", ":"}
                ):
                    header_start_index -= 1
                body_start_line: int | None = None
                body_start_column: int | None = None
                body_end_line: int | None = None
                body_end_column: int | None = None
                if tokens[terminator_index].value == "{":
                    body_start_line = tokens[terminator_index].line_number
                    body_start_column = tokens[terminator_index].column_number + 1
                    body_end_index = WorkspaceReporter._matching_token(
                        tokens, terminator_index, "{", "}"
                    )
                    if body_end_index is not None:
                        body_end_line = tokens[body_end_index].line_number
                        body_end_column = tokens[body_end_index].column_number - 1
                match = _CppMethodMatch(
                    class_name=class_name,
                    method_name=method_token.value,
                    line_number=method_token.line_number,
                    source_file=source_file,
                    header_start_line=tokens[header_start_index].line_number,
                    header_end_line=tokens[terminator_index].line_number,
                    body_start_line=body_start_line,
                    body_start_column=body_start_column,
                    body_end_line=body_end_line,
                    body_end_column=body_end_column,
                )
                matches.setdefault((class_name, method_token.value), []).append(match)
        return matches

    @staticmethod
    def _tokenize_cpp(source: str) -> list[_CppToken]:
        """Tokenize C++ while preserving lines and hiding comments/literals.

        :param source: C++ source text to tokenize.
        :return: Significant tokens with one-based source line numbers.
        """
        masked = re.sub(
            r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'",
            lambda match: re.sub(r"[^\n]", " ", match.group(0)),
            source,
            flags=re.DOTALL,
        )
        token_pattern = re.compile(r"[A-Za-z_]\w*|::|[^\sA-Za-z_]", re.MULTILINE)
        return [
            _CppToken(
                match.group(0),
                masked.count("\n", 0, match.start()) + 1,
                match.start() - masked.rfind("\n", 0, match.start()),
            )
            for match in token_pattern.finditer(masked)
        ]

    @staticmethod
    def _matching_token(
        tokens: list[_CppToken], start: int, opening: str, closing: str
    ) -> int | None:
        """Find the balanced closing token for a token at ``start``.

        :param tokens: Token stream being searched.
        :param start: Index of the opening delimiter.
        :param opening: Opening delimiter value.
        :param closing: Closing delimiter value.
        :return: Closing delimiter index, or ``None`` for an unbalanced stream.
        """
        depth = 0
        for index in range(start, len(tokens)):
            if tokens[index].value == opening:
                depth += 1
            elif tokens[index].value == closing:
                depth -= 1
                if depth == 0:
                    return index
        return None

    @staticmethod
    def _class_ranges(
        tokens: list[_CppToken],
    ) -> list[tuple[int, int, str]]:
        """Return token ranges occupied by class and struct bodies.

        :param tokens: Token stream being searched.
        :return: Start index, end index, and class name for each class body.
        """
        ranges: list[tuple[int, int, str]] = []
        for index, token in enumerate(tokens):
            if token.value not in {"class", "struct"} or index + 1 >= len(tokens):
                continue
            name = tokens[index + 1].value
            if not re.fullmatch(r"[A-Za-z_]\w*", name):
                continue
            brace = next(
                (candidate for candidate in range(index + 2, len(tokens))
                 if tokens[candidate].value == "{"),
                None,
            )
            if brace is None:
                continue
            end = WorkspaceReporter._matching_token(tokens, brace, "{", "}")
            if end is not None:
                ranges.append((brace, end, name))
        return ranges

    @staticmethod
    def _qualified_class_before(
        tokens: list[_CppToken], method_index: int
    ) -> str | None:
        """Read the class name immediately qualifying a method token.

        :param tokens: Token stream being searched.
        :param method_index: Index of the method-name token.
        :return: The final qualified class component, or ``None``.
        """
        if method_index < 2 or tokens[method_index - 1].value != "::":
            return None
        class_token = tokens[method_index - 2].value
        return class_token if re.fullmatch(r"[A-Za-z_]\w*", class_token) else None

    @staticmethod
    def _is_class_member(
        tokens: list[_CppToken], class_start: int, token_index: int
    ) -> bool:
        """Determine whether a token is at the direct member level of a class.

        :param tokens: Token stream being searched.
        :param class_start: Index of the class body's opening brace.
        :param token_index: Index of the candidate method token.
        :return: ``True`` when no nested brace is open at the candidate.
        """
        nested_braces = 0
        for token in tokens[class_start + 1:token_index]:
            if token.value == "{":
                nested_braces += 1
            elif token.value == "}" and nested_braces:
                nested_braces -= 1
        return nested_braces == 0

    @staticmethod
    def _looks_like_method(tokens: list[_CppToken], close_index: int) -> bool:
        """Check whether a parenthesized token sequence has implementation syntax.

        :param tokens: Token stream being searched.
        :param close_index: Index of the closing parameter delimiter.
        :return: ``True`` when a method body begins after the parameters.
        """
        return WorkspaceReporter._method_terminator_index(tokens, close_index) is not None

    @staticmethod
    def _method_terminator_index(
        tokens: list[_CppToken], close_index: int
    ) -> int | None:
        """Locate a method body after the parameter list and qualifiers.

        :param tokens: Token stream being searched.
        :param close_index: Index of the closing parameter delimiter.
        :return: Index of the opening body brace, or ``None`` when no body exists.
        """
        index = close_index + 1
        allowed = {"const", "noexcept", "override", "final", "&", "&&"}
        while index < len(tokens) and tokens[index].value in allowed:
            index += 1
        if index >= len(tokens):
            return None
        return index if tokens[index].value == "{" else None

    @staticmethod
    def _file_header_content(source_file: Path) -> str | None:
        """Return the leading documentation comment from a source file.

        :param source_file: C or C++ source file to inspect.
        :return: Preserved multiline header comment, or ``None`` when the file
            has no leading comment.
        """
        lines = source_file.read_text(
            encoding="utf-8", errors="replace"
        ).splitlines()
        first = next((index for index, line in enumerate(lines) if line.strip()), None)
        if first is None:
            return None
        first_line = lines[first].strip()
        if first_line.startswith("//"):
            comment_lines: list[str] = []
            for line in lines[first:]:
                if not line.strip().startswith("//"):
                    break
                comment_lines.append(line.strip())
            return "\n".join(comment_lines)
        if first_line.startswith("/*"):
            comment_lines = []
            for line in lines[first:]:
                comment_lines.append(line.strip())
                if "*/" in line:
                    return "\n".join(comment_lines)
            return None
        return None

    def _prepare_build_workspace(
        self, submission_root: Path, metadata: dict[str, object]
    ) -> tuple[Path, list[str], list[str]]:
        """Copy the teacher template and overlay one student submission.

        :param submission_root: Student-only normalized submission directory.
        :param metadata: Submission metadata containing student file names.
        :return: Build directory, copied teacher files, and replaced files.
        """
        build_root = self.workspace / "build-workspaces" / submission_root.name
        if build_root.exists():
            shutil.rmtree(build_root)
        build_root.mkdir(parents=True, exist_ok=True)
        template_root = self.workspace / "references" / "template"
        teacher_files: list[str] = []
        replaced_files: list[str] = []
        if template_root.is_dir():
            for source in sorted(path for path in template_root.rglob("*") if path.is_file()):
                relative = source.relative_to(template_root)
                target = build_root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
                teacher_files.append(relative.as_posix())
        else:
            metadata.setdefault("warnings", [])
            if isinstance(metadata["warnings"], list):
                metadata["warnings"].append("teacher template is not imported")
        student_files = metadata.get("student_files", metadata.get("files", []))
        if isinstance(student_files, list):
            for filename in student_files:
                if not isinstance(filename, str):
                    continue
                source = submission_root / "src-files" / filename
                target = build_root / filename
                if target.exists():
                    replaced_files.append(filename)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
        return build_root, teacher_files, replaced_files

    def _build(self, build_root: Path) -> tuple[str, str, Path | None]:
        """Configure and build one prepared C++ workspace.

        :param build_root: Prepared build workspace containing the template and
            student files.
        :return: Status, combined build diagnostics, and executable path.
        """
        cmake_file = build_root / "CMakeLists.txt"
        if not cmake_file.is_file():
            return "skipped", "Build skipped: CMakeLists.txt was not found.\n", None
        build_dir = build_root / "build"
        lines = [f"Source directory: {build_root}\n", f"Build directory: {build_dir}\n"]
        try:
            configure = subprocess.run(
                ["cmake", "-S", str(build_root), "-B", str(build_dir)],
                capture_output=True, text=True, timeout=120, check=False,
            )
            lines.extend(["$ cmake configure\n", configure.stdout, configure.stderr])
            if configure.returncode != 0:
                return "fail", "".join(lines), None
            build = subprocess.run(
                ["cmake", "--build", str(build_dir)],
                capture_output=True, text=True, timeout=120, check=False,
            )
            lines.extend(["$ cmake --build\n", build.stdout, build.stderr])
            if build.returncode != 0:
                return "fail", "".join(lines), None
        except (FileNotFoundError, subprocess.TimeoutExpired) as error:
            lines.append(f"Build failed: {error}\n")
            return "fail", "".join(lines), None
        executable = self._find_executable(cmake_file, build_dir)
        return "pass", "".join(lines), executable

    def _run(
        self, build_root: Path, executable: Path | None, build_status: str
    ) -> tuple[str, str]:
        """Run a successfully built student program with a timeout.

        :param build_root: Prepared build workspace.
        :param executable: Executable selected from the CMake target.
        :param build_status: Result of the build criterion.
        :return: Runtime status and runtime-only diagnostics.
        """
        if build_status != "pass":
            return "skipped", "Runtime skipped because the build did not pass.\n"
        if executable is None:
            return "skipped", "Runtime skipped: executable target was not found.\n"
        try:
            result = subprocess.run(
                [str(executable)], cwd=build_root, capture_output=True, text=True,
                timeout=self.runtime_timeout, check=False,
            )
        except subprocess.TimeoutExpired as error:
            return "fail", f"Runtime timed out after {self.runtime_timeout} seconds.\n{error}\n"
        except OSError as error:
            return "fail", f"Runtime could not start: {error}\n"
        output = result.stdout
        if result.stderr:
            output += f"\n[stderr]\n{result.stderr}"
        output += f"\n[exit status: {result.returncode}]\n"
        return ("pass" if result.returncode == 0 else "fail"), output

    @staticmethod
    def _find_executable(cmake_file: Path, build_dir: Path) -> Path | None:
        """Find the first CMake executable target in the build directory.

        :param cmake_file: CMake project file containing target declarations.
        :param build_dir: Directory containing built artifacts.
        :return: Existing executable path, if one can be identified.
        """
        contents = cmake_file.read_text(encoding="utf-8", errors="replace")
        match = re.search(r"add_executable\s*\(\s*([A-Za-z0-9_.+-]+)", contents)
        if match is None:
            return None
        target_name = match.group(1)
        candidates = [path for path in build_dir.rglob("*") if path.is_file() and path.name == target_name]
        if not candidates:
            candidates = [path for path in build_dir.rglob("*") if path.is_file() and path.stem == target_name]
        return sorted(candidates)[0] if candidates else None

    @staticmethod
    def _report_status_prefix(
        index: int,
        total: int,
        identifier: str,
        names: dict[str, str],
    ) -> str:
        """Format the fixed-width prefix used by report progress messages.

        :param index: One-based index of the submission currently being
            reported.
        :param total: Total number of submissions in the report operation.
        :param identifier: Stable normalized submission identifier.
        :param names: Workspace mapping of identifiers to display names.
        :return: Progress counter and padded name/identifier fields.
        """
        display_name = display_submission_name(identifier, names)
        return (
            f"Reporting {index:3d}/{total} "
            f"{display_name:<24} "
            f"{f'[{identifier}]':<24}: "
        )

    @staticmethod
    def _write_report(report_path: Path, outcome: dict[str, object]) -> None:
        """Write a sectioned plain-text report with criterion evidence.

        :param report_path: Destination report text file.
        :param outcome: Report data for one submission.
        """
        metadata = outcome["metadata"]
        assert isinstance(metadata, dict)
        criteria = outcome["criteria"]
        assert isinstance(criteria, list)
        legacy_details = outcome["legacy_details"]
        assert isinstance(legacy_details, dict)
        workflow_flags = outcome["workflow_flags"]
        assert isinstance(workflow_flags, dict)
        workspace_root = Path(str(outcome["workspace_root"]))
        identifier = str(metadata.get("identifier", report_path.parent.name))
        display_name = display_submission_name(
            identifier, load_submission_names(workspace_root)
        )
        lines = [
            "Submission report", "=================",
            f"Workspace path prefix: {outcome['workspace_root']}",
            f"Submission: {format_submission_label(identifier, {identifier: display_name})}",
            f"Original filename: {metadata.get('original_filename', '')}",
            f"Source archive: {metadata.get('source_archive', '')}",
            f"Student workspace: {WorkspaceReporter._display_report_path(outcome['workspace_root'], outcome['student_root'])}",
            f"Build workspace: {WorkspaceReporter._display_report_path(outcome['workspace_root'], outcome['build_root'])}",
            f"Rule/configuration: {metadata.get('rule_configuration', 'workspace metadata')}",
            f"Ran at: {metadata.get('last_reported_at', '')}", "",
            "Criteria", "--------",
        ]
        for criterion in criteria:
            lines.append(
                f"[{criterion['status']}] {criterion['id']} "
                f"(automated={criterion['automated']}): {criterion['evidence']}"
            )
        if workflow_flags:
            lines.extend(["", "Workflow Flags", "--------------"])
            for label, value in workflow_flags.items():
                if isinstance(value, list):
                    lines.append(f"{label}:")
                    lines.extend(f"- {item}" for item in value)
                else:
                    lines.append(f"{label}: {value}")
        lines.extend(["", "File Headers", "------------"])
        headers = legacy_details["headers"]
        assert isinstance(headers, list)
        for index, item in enumerate(headers, start=1):
            item_lines = str(item).splitlines()
            lines.append(f"{index}. {item_lines[0]}")
            lines.extend(f"     {line}" for line in item_lines[1:])
        header_found = sum(str(item).startswith("FOUND") for item in headers)
        header_missing = sum(str(item).startswith("MISSING") for item in headers)
        lines.append(
            f"Summary: {header_found} found, {header_missing} missing."
        )
        lines.extend(["", "Methods", "-------"])
        methods = legacy_details["methods"]
        assert isinstance(methods, dict)
        all_method_results = [
            str(result) for method_results in methods.values()
            for result in method_results
        ]
        method_found = sum(result.startswith("FOUND") for result in all_method_results)
        method_missing = sum(result.startswith("MISSING") for result in all_method_results)
        lines.append(
            f"Overall method summary: {method_found} found, "
            f"{method_missing} missing."
        )
        if not methods:
            lines.append("No configured methods.")
        for class_index, (clazz, method_results) in enumerate(methods.items()):
            if class_index:
                lines.append("")
            lines.append(f"{clazz}:")
            found_results = [
                str(result) for result in method_results
                if str(result).startswith("FOUND")
            ]
            missing_results = [
                str(result) for result in method_results
                if str(result).startswith("MISSING")
            ]
            lines.append(
                f"  Summary: {len(found_results)} found, "
                f"{len(missing_results)} missing."
            )
            if missing_results:
                lines.append("  MISSING METHODS")
                lines.extend(
                    f"    {index}. {result}"
                    for index, result in enumerate(missing_results, start=1)
                )
            if found_results:
                lines.append("  FOUND METHODS")
                lines.extend(
                    f"    {index}. {result}"
                    for index, result in enumerate(found_results, start=1)
                )

        lines.extend(["", "Method Documentation", "--------------------"])
        method_documentation = legacy_details["method_documentation"]
        assert isinstance(method_documentation, dict)
        documentation_results = [
            result for class_results in method_documentation.values()
            for result in class_results
        ]
        documentation_found = sum(
            isinstance(result, _MethodDocumentation) and result.found
            for result in documentation_results
        )
        documentation_missing = len(documentation_results) - documentation_found
        lines.append(
            f"Overall method documentation summary: {documentation_found} found, "
            f"{documentation_missing} missing."
        )
        if not method_documentation:
            lines.append("No configured methods.")
        for class_index, (clazz, class_results) in enumerate(
            method_documentation.items()
        ):
            if class_index:
                lines.append("")
            lines.append(f"{clazz}:")
            typed_results = [
                result for result in class_results
                if isinstance(result, _MethodDocumentation)
            ]
            found_results = [result for result in typed_results if result.found]
            missing_results = [result for result in typed_results if not result.found]
            lines.append(
                f"  Summary: {len(found_results)} found, "
                f"{len(missing_results)} missing."
            )
            if missing_results:
                lines.append("  MISSING METHOD DOCUMENTATION")
                lines.extend(
                    f"    {index}. {result.qualified_name}"
                    for index, result in enumerate(missing_results, start=1)
                )
            if found_results:
                lines.append("  FOUND METHOD DOCUMENTATION")
                for index, result in enumerate(found_results, start=1):
                    lines.append(f"    {index}. {result.qualified_name}")
                    if result.header_documentation:
                        lines.append(
                            "       METHOD HEADER "
                            f"(line {result.header_documentation[0].line_number}):"
                        )
                        for source_line in result.header_documentation:
                            lines.append(
                                f"         {source_line.text.strip()}"
                            )
                    if result.body_documentation:
                        lines.append("       METHOD BODY DOCUMENTATION")
                        comment_blocks: list[list[_SourceLine]] = []
                        for source_line in result.body_documentation:
                            if (
                                not comment_blocks
                                or source_line.line_number
                                != comment_blocks[-1][-1].line_number + 1
                            ):
                                comment_blocks.append([])
                            comment_blocks[-1].append(source_line)
                        for comment_block in comment_blocks:
                            lines.append(
                                f"         (line {comment_block[0].line_number}):"
                            )
                            lines.extend(
                                f"           {source_line.text.strip()}"
                                for source_line in comment_block
                            )
        runtime_diff = outcome["runtime_diff"]
        assert isinstance(runtime_diff, RuntimeDiffResult)
        lines.extend([
            "", "Runtime Output Diff", "--------------------",
            f"{runtime_diff.status}: generatedOutputFile.txt versus TA-generated output",
            f"  Generated output: {WorkspaceReporter._display_report_path(workspace_root, runtime_diff.generated_output)}",
            f"  TA-generated output: {WorkspaceReporter._display_report_path(workspace_root, runtime_diff.reference_path) if runtime_diff.reference_path is not None else 'not found'}",
            f"  Diff artifact: {WorkspaceReporter._display_report_path(workspace_root, runtime_diff.artifact)}",
            f"  Details: {runtime_diff.detail}",
        ])
        lines.extend([
            "", "GTest Check", "-----------", str(legacy_details["gtest_check"]),
            "", "Output Check", "------------",
            WorkspaceReporter._summary_status(str(outcome["output_comparison"]))
            + (
                f" ({outcome['different_line_count']} differing line"
                f"{'s' if outcome['different_line_count'] != 1 else ''})"
                if outcome["different_line_count"] is not None else ""
            ),
            f"Legacy output-check configuration: {legacy_details['output_check']}",
            "", f"Build log: {WorkspaceReporter._display_report_path(outcome['workspace_root'], outcome['build_log'])}",
            f"Runtime log: {WorkspaceReporter._display_report_path(outcome['workspace_root'], outcome['runtime_log'])}",
            f"Rubric checklist: {WorkspaceReporter._display_report_path(outcome['workspace_root'], report_path.parent / 'rubric-checklist.md')}",
            f"TA notes: {WorkspaceReporter._display_report_path(outcome['workspace_root'], report_path.parent / 'notes.txt')}",
            f"TA overrides: {WorkspaceReporter._display_report_path(outcome['workspace_root'], report_path.parent / 'overrides.json')}",
        ])
        report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    @staticmethod
    def _display_report_path(workspace_root: Path, path: Path) -> str:
        """Render a report path using the report's workspace prefix hint.

        :param workspace_root: Absolute workspace root shown in the report.
        :param path: Path to render.
        :return: Workspace-relative display path, or the original path when it
            is outside the workspace.
        """
        try:
            return f"<workspace-path>/{path.relative_to(workspace_root).as_posix()}"
        except ValueError:
            return str(path)

    def _write_similarity_report(
        self, students_root: Path, run_time: str
    ) -> Path:
        """Write a separate cohort similarity-analysis status report.

        :param students_root: Workspace directory containing student records.
        :param run_time: UTC timestamp shared by this reporting run.
        :return: Similarity report path.
        """
        path = self.workspace / "similarity-report.txt"
        if self.code_analyzer_path is None:
            content = (
                "Similarity report\n=================\n"
                f"Ran at: {run_time}\nStatus: not run\n"
                "Reason: no CodeAnalyzer path was configured.\n"
                "No similarity score or academic-integrity finding was assigned.\n"
            )
        else:
            try:
                analyzer = SimilarityAnalyzer(self.code_analyzer_path)
                source_roots = [
                    students_root,
                    *(workspace / "students" for workspace in self.similarity_workspaces),
                ]
                workspace_lines = "\n".join(
                    f"  {root.parent}" for root in source_roots
                )
                with temporary_source_index(source_roots) as source_index:
                    content = (
                        "Similarity report\n=================\n"
                        f"Ran at: {run_time}\nStatus: complete\n"
                        "Input workspaces (low to high precedence):\n"
                        f"{workspace_lines}\n\n"
                        + analyzer.run(source_index, path)
                    )
            except (FileNotFoundError, RuntimeError, ValueError) as error:
                content = (
                    "Similarity report\n=================\n"
                    f"Ran at: {run_time}\nStatus: failed\n"
                    f"Reason: {error}\n"
                    "No similarity score or academic-integrity finding was assigned.\n"
                )
        path.write_text(content, encoding="utf-8")
        return path

"""Import and normalize student-canvas-submissions."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import json
from pathlib import Path, PurePosixPath
import re
import shutil
from typing import Iterable, Literal, Mapping, TypedDict
from zipfile import BadZipFile, ZipFile

from core.markdown import relative_markdown_link, relative_markdown_path
from core.rubric import AutomatedFinding
from core.run_history import RunRecord, record_run
from core.submission_names import display_submission_name, load_submission_names, sync_submission_names


ExistingImportPolicy = Literal["cancel", "override", "new"]


@dataclass(frozen=True)
class ExistingImportConflict:
    """Describe an existing student workspace that an import may replace."""

    identifier: str
    workspace: Path
    files: tuple[Path, ...]


@dataclass(frozen=True)
class Submission:
    """Describe one normalized submission and its source provenance."""

    identifier: str
    original_filename: str
    source_path: str
    workspace: Path
    files: tuple[str, ...]
    warnings: tuple[str, ...] = ()
    recovered_from_archive: bool = False
    ignored_instructor_files: tuple[str, ...] = ()
    potential_extra_credit_files: tuple[str, ...] = ()


@dataclass
class ImportResult:
    """Contain all imported submissions and archive-level warnings."""

    submissions: list[Submission] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    raw_archive: Path | None = None
    summary: Path | None = None
    skipped_submissions: list[str] = field(default_factory=list)


_EXTRA_CREDIT_TOKEN_PATTERN = re.compile(
    r"(?<![a-z0-9])(?:test|extra)(?![a-z0-9])",
    re.IGNORECASE,
)


@dataclass
class _IgnoredFileTracker:
    """Collect classified ignored files and their review warnings."""

    instructor_filenames: frozenset[str]
    ignored_instructor_files: list[str] = field(default_factory=list)
    potential_extra_credit_files: list[str] = field(default_factory=list)
    individual_warnings: list[str] = field(default_factory=list)

    def record(
        self,
        filename: str,
        individual_warning: str,
        normalized_filename: str | None = None,
    ) -> None:
        """Classify one rejected file and retain its appropriate review data.

        :param filename: Original archive filename used for display and evidence.
        :param individual_warning: Warning to preserve when the file does not
            match either grouped category.
        :param normalized_filename: Optional configured filename produced by
            importer normalization, used when Canvas adds a numeric suffix.
        :return: None.
        """
        candidates = {
            PurePosixPath(filename).name.casefold(),
            PurePosixPath(normalized_filename).name.casefold()
            if normalized_filename else "",
        }
        if candidates & self.instructor_filenames:
            self._append_unique(self.ignored_instructor_files, filename)
            return
        if _EXTRA_CREDIT_TOKEN_PATTERN.search(PurePosixPath(filename).name):
            self._append_unique(self.potential_extra_credit_files, filename)
            return
        self.individual_warnings.append(individual_warning)

    def warning_messages(self) -> list[str]:
        """Return deterministic grouped and individual warnings for ignored files.

        :return: Warnings describing all files recorded by :meth:`record`.
        """
        self.ignored_instructor_files = self._sorted(
            self.ignored_instructor_files
        )
        self.potential_extra_credit_files = self._sorted(
            self.potential_extra_credit_files
        )
        messages: list[str] = []
        if self.ignored_instructor_files:
            messages.append(
                "Instructor-provided files were submitted and ignored: "
                + ", ".join(self.ignored_instructor_files)
            )
        if self.potential_extra_credit_files:
            messages.append(
                "Potential extra-credit files were submitted and ignored: "
                + ", ".join(self.potential_extra_credit_files)
            )
        messages.extend(self.individual_warnings)
        return messages

    @staticmethod
    def _append_unique(values: list[str], value: str) -> None:
        """Append a filename unless an equivalent spelling was already stored.

        :param values: Mutable filename collection to update.
        :param value: Filename to add when it is not already represented.
        :return: None.
        """
        if value.casefold() not in {item.casefold() for item in values}:
            values.append(value)

    @staticmethod
    def _sorted(values: Iterable[str]) -> list[str]:
        """Sort filenames deterministically without changing their display spelling.

        :param values: Filenames requiring stable output ordering.
        :return: Case-insensitively sorted filenames.
        """
        return sorted(values, key=str.casefold)


class ImportSummaryRow(TypedDict):
    """Store the latest import status for one normalized submission."""

    submission: str
    status: str
    required_files: str
    uml_status: str
    files_copied: str
    warnings: list[str]


class SubmissionImporter:
    """Convert a Canvas bulk ZIP into isolated, normalized workspaces.

    :param archive_path: Student-canvas-submissions ZIP to import.
    :param output_root: Directory receiving the raw archive and workspaces.
    :param required_filename: Student file expected by the milestone.
    :param optional_filenames: Files that may accompany the required file.
    :param selected_submissions: Optional source names or normalized identifiers
        to import; when omitted, every discovered submission is imported.
    :param existing_policy: Action to take when a submission workspace already
        exists: cancel, replace it, or skip it.
    :param instructor_filenames: Additional instructor filenames to group when
        students submit them; extracted files under ``references/template`` are
        discovered automatically.
    """

    def __init__(
        self,
        archive_path: str | Path,
        output_root: str | Path,
        required_filename: str | None = None,
        optional_filenames: Iterable[str] = ("README.md",),
        required_filenames: Iterable[str] | None = None,
        structured_submissions: bool = False,
        selected_submissions: Iterable[str] | None = None,
        existing_policy: ExistingImportPolicy = "cancel",
        instructor_filenames: Iterable[str] = (),
    ) -> None:
        self.archive_path = Path(archive_path)
        self.output_root = Path(output_root)
        self.required_filename = required_filename
        self.optional_filenames = frozenset(optional_filenames)
        template_root = self.output_root / "references" / "template"
        template_filenames = (
            tuple(
                path.relative_to(template_root).as_posix()
                for path in sorted(template_root.rglob("*"))
                if path.is_file()
            )
            if template_root.is_dir()
            else ()
        )
        self.instructor_filenames = tuple(
            dict.fromkeys((*instructor_filenames, *template_filenames))
        )
        self._instructor_basenames = frozenset(
            Path(name).name.casefold() for name in self.instructor_filenames
        )
        self.required_filenames = tuple(
            required_filenames or ((required_filename,) if required_filename else ())
        )
        self.structured_submissions = structured_submissions
        self.selected_submissions = frozenset(selected_submissions or ())
        if existing_policy not in {"cancel", "override", "new"}:
            raise ValueError(f"Unsupported existing import policy: {existing_policy}")
        self.existing_policy = existing_policy

    def raw_archive_path(self) -> Path:
        """Return the normal workspace path for the imported raw archive.

        :return: Path under ``raw/`` using the input archive's filename.
        """
        return self.output_root / "raw" / self.archive_path.name

    def existing_conflicts(self) -> list[ExistingImportConflict]:
        """Find imported submissions that already have workspace directories.

        :return: Existing submission workspaces in the same order they would
            be processed by the import.
        :raises FileNotFoundError: If the input ZIP does not exist.
        :raises ValueError: If the archive is invalid or contains unsafe paths.
        """
        if not self.archive_path.is_file():
            raise FileNotFoundError(
                f"Student-canvas-submissions '{self.archive_path}' was not found."
            )
        try:
            with ZipFile(self.archive_path) as archive:
                entries = self._safe_entries(archive)
                conflicts: list[ExistingImportConflict] = []
                used_names: dict[str, int] = {}
                for source_name, _members in self._discover_groups(entries):
                    if self.selected_submissions and not self._is_selected(source_name):
                        continue
                    identifier = self._unique_name(
                        self._internal_name(source_name), used_names
                    )
                    workspace = self.output_root / "students" / identifier
                    if not workspace.exists():
                        continue
                    files = tuple(
                        sorted(
                            path for path in workspace.rglob("*") if path.is_file()
                        )
                    )
                    conflicts.append(
                        ExistingImportConflict(identifier, workspace, files)
                    )
                return conflicts
        except BadZipFile as error:
            raise ValueError(
                f"Student-canvas-submissions '{self.archive_path}' is not a valid ZIP file."
            ) from error

    def available_submissions(self) -> list[str]:
        """List source names that can be selected from the input archive.

        :return: Sorted source names for the discoverable submissions.
        :raises FileNotFoundError: If the input ZIP does not exist.
        :raises ValueError: If the input is not a valid ZIP archive or contains
            an unsafe member path.
        """
        if not self.archive_path.is_file():
            raise FileNotFoundError(f"Student-canvas-submissions '{self.archive_path}' was not found.")
        try:
            with ZipFile(self.archive_path) as archive:
                entries = self._safe_entries(archive)
                return sorted(source_name for source_name, _ in self._discover_groups(entries))
        except BadZipFile as error:
            raise ValueError(f"Student-canvas-submissions '{self.archive_path}' is not a valid ZIP file.") from error

    def import_submissions(
        self,
        operation_name: str = "import-student-canvas-submissions",
    ) -> ImportResult:
        """Import selected or all discoverable submissions from the ZIP.

        :param operation_name: Hyphenated run-history command identifier for
            the import entry point used by the caller.
        :return: Imported submissions plus warnings that require TA review.
        :raises FileNotFoundError: If the input ZIP does not exist.
        :raises ValueError: If the input is not a valid ZIP archive.
        """
        if not self.archive_path.is_file():
            raise FileNotFoundError(f"Student-canvas-submissions '{self.archive_path}' was not found.")
        conflicts = self.existing_conflicts()
        raw_archive = self.raw_archive_path()
        raw_conflict = (
            raw_archive.exists()
            and raw_archive.resolve() != self.archive_path.resolve()
        )
        if self.existing_policy == "cancel" and (conflicts or raw_conflict):
            paths = [str(conflict.workspace) for conflict in conflicts]
            if raw_conflict:
                paths.append(str(raw_archive))
            raise FileExistsError(
                "Existing import data was found; no files were changed. "
                "Choose an override or new-only policy. Affected paths: "
                + ", ".join(paths)
            )
        with record_run(self.output_root, operation_name, {
            "archive": str(self.archive_path.resolve()),
            "required_filename": self.required_filename,
            "required_files": list(self.required_filenames),
            "optional_files": sorted(self.optional_filenames),
            "instructor_files": list(self.instructor_filenames),
            "structured_submissions": self.structured_submissions,
            "selected_submissions": sorted(self.selected_submissions),
            "existing_policy": self.existing_policy,
        }) as run:
            run.record_inputs([self.archive_path])
            result = self._import_submissions(run)
            current_rows = self._summary_rows_from_result(result)
            state_path = self.output_root / "import-state.json"
            state = self._load_import_summary_state(state_path)
            cumulative_rows = self._merge_import_summary_rows(
                state.get("rows", []), current_rows
            )
            history = state.get("history", [])
            if not isinstance(history, list):
                history = []
            run_time = self._run_time(run)
            history.append({
                "path": f"<workspace-path>/{run.summary.relative_to(self.output_root).as_posix()}",
                "ran_at": run_time,
                "submissions": [row["submission"] for row in current_rows],
            })
            state_path.write_text(
                json.dumps({"rows": cumulative_rows, "history": history}, indent=2)
                + "\n",
                encoding="utf-8",
            )
            self._write_import_summary(
                result,
                run.summary,
                current_rows,
                run_time=run_time,
                title="Import Run Summary",
                processed_count=len(current_rows),
                total_count=len(current_rows),
            )
            result.summary = self._write_import_summary(
                result,
                self.output_root / "import-summary.md",
                cumulative_rows,
                run_time=run_time,
                history=history,
                processed_count=len(current_rows),
                total_count=len(cumulative_rows),
            )
            return result

    def _import_submissions(self, run: RunRecord) -> ImportResult:
        """Normalize submissions while preserving progress in an active history record.

        :param run: Active operation receiving completed identifiers and metadata.
        :return: Imported submissions, warnings, and current summary location.
        :raises ValueError: If the archive is invalid or contains unsafe paths.
        :raises OSError: If input files cannot be read or outputs cannot be written.
        """
        self.output_root.mkdir(parents=True, exist_ok=True)
        raw_archive = self._raw_archive_destination()
        raw_archive.parent.mkdir(parents=True, exist_ok=True)
        if self.archive_path.resolve() != raw_archive.resolve():
            if self.existing_policy == "override" and raw_archive.is_file():
                run.archive(raw_archive, f"overridden/raw/{raw_archive.name}")
            shutil.copy2(self.archive_path, raw_archive)

        try:
            with ZipFile(self.archive_path) as archive:
                entries = self._safe_entries(archive)
                groups = self._discover_groups(entries)
                result = ImportResult(raw_archive=raw_archive)
                names: dict[str, int] = {}
                for source_name, members in groups:
                    if self.selected_submissions and not self._is_selected(source_name):
                        continue
                    preferred_name = self._internal_name(source_name)
                    occurrence = names.get(preferred_name, 0)
                    planned_identifier = (
                        preferred_name
                        if occurrence == 0
                        else f"{preferred_name}-{occurrence + 1}"
                    )
                    submission = self._import_group(
                        archive, source_name, members, names, run
                    )
                    if submission is None:
                        result.skipped_submissions.append(
                            planned_identifier
                        )
                        continue
                    result.submissions.append(submission)
                    self._write_automated_findings(submission)
                    run.manifest["submissions"].append(submission.identifier)
                    run.archive(
                        submission.workspace / "submission_metadata.json",
                        f"students/{submission.identifier}/submission_metadata.json",
                    )
                    result.warnings.extend(
                        f"{submission.original_filename}: {warning}"
                        for warning in submission.warnings
                    )
                    run.manifest["warnings"] = list(result.warnings)
                    run.save()
                if not result.submissions and not result.skipped_submissions:
                    result.warnings.append("The student-canvas-submissions contains no files.")
                elif result.skipped_submissions:
                    if result.submissions:
                        result.warnings.append(
                            "Existing submissions were skipped: "
                            + ", ".join(result.skipped_submissions)
                            + "."
                        )
                    else:
                        result.warnings.append(
                            "No new submissions were imported; existing submissions "
                            "were skipped."
                        )
                sync_submission_names(
                    self.output_root,
                    [submission.identifier for submission in result.submissions],
                )
                run.manifest["warnings"] = list(result.warnings)
                return result
        except BadZipFile as error:
            raise ValueError(f"Student-canvas-submissions '{self.archive_path}' is not a valid ZIP file.") from error

    @staticmethod
    def _write_automated_findings(submission: Submission) -> None:
        """Write importer findings for one normalized submission.

        :param submission: Imported submission whose warnings become findings.
        :raises OSError: If the findings artifact cannot be written.
        """
        findings: list[AutomatedFinding] = [
            {
                "id": f"submission.warning:{index}",
                "source": "importer",
                "check": "submission.warning",
                "status": "fail",
                "values": {
                    "warning": warning,
                    "ignored_instructor_files": ", ".join(
                        submission.ignored_instructor_files
                    ),
                    "potential_extra_credit_files": ", ".join(
                        submission.potential_extra_credit_files
                    ),
                },
                "evidence": ["submission_metadata.json"],
            }
            for index, warning in enumerate(submission.warnings, start=1)
        ]
        path = submission.workspace / "automated-findings.json"
        existing: list[dict[str, object]] = []
        if path.is_file():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                loaded = []
            if isinstance(loaded, list):
                existing = [item for item in loaded if isinstance(item, dict)]
        retained = [item for item in existing if item.get("source") != "importer"]
        path.write_text(
            json.dumps([*retained, *findings], indent=2) + "\n",
            encoding="utf-8",
        )

    def _raw_archive_destination(self) -> Path:
        """Choose the raw archive path without overwriting in new-only mode.

        :return: Destination path for the preserved raw archive.
        """
        destination = self.raw_archive_path()
        if (
            not destination.exists()
            or destination.resolve() == self.archive_path.resolve()
            or self.existing_policy != "new"
        ):
            return destination
        index = 2
        while True:
            candidate = destination.with_name(
                f"{destination.stem}-{index}{destination.suffix}"
            )
            if not candidate.exists():
                return candidate
            index += 1

    def _is_selected(self, source_name: str) -> bool:
        """Determine whether a discovered submission was requested.

        :param source_name: Source name assigned during archive discovery.
        :return: ``True`` when the source name or normalized identifier was
            selected.
        """
        return source_name in self.selected_submissions or self._internal_name(source_name) in self.selected_submissions

    @staticmethod
    def _run_time(run: RunRecord) -> str:
        """Format the recorded operation start time for Markdown summaries.

        :param run: Active import history record containing the start timestamp.
        :return: Localized timestamp with its recorded timezone.
        """
        local_now = datetime.fromisoformat(run.manifest["started_at"])
        return f"{local_now.strftime('%Y-%m-%d %H:%M:%S')} ({local_now.tzname() or 'local'})"

    def _summary_rows_from_result(
        self, result: ImportResult
    ) -> list[ImportSummaryRow]:
        """Convert one import result into structured summary rows.

        :param result: Completed import result containing normalized submissions.
        :return: One latest-status row for each submission in the import.
        :raises OSError: If submission metadata cannot be read.
        :raises ValueError: If submission metadata is not valid JSON.
        """
        rows: list[ImportSummaryRow] = []
        ordered_submissions = sorted(
            result.submissions,
            key=lambda submission: submission.identifier.casefold(),
        )
        for submission in ordered_submissions:
            metadata_path = submission.workspace / "submission_metadata.json"
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            files = metadata.get("student_files", metadata.get("files", []))
            required = metadata.get("required_files", [])
            file_names = {
                str(item) for item in files
            } if isinstance(files, list) else set()
            required_names = [
                str(item) for item in required
            ] if isinstance(required, list) else []
            required_found = sum(
                Path(name).name in file_names for name in required_names
            )
            uml = metadata.get("uml", {})
            uml_status = (
                str(uml.get("status", "not applicable"))
                if isinstance(uml, dict) else "not applicable"
            )
            warnings = [str(warning) for warning in submission.warnings]
            rows.append({
                "submission": submission.identifier,
                "status": "missing" if not file_names else "warning" if warnings else "pass",
                "required_files": (
                    f"{required_found}/{len(required_names)}"
                    if required_names else "n/a"
                ),
                "uml_status": uml_status,
                "files_copied": str(len(file_names)),
                "warnings": warnings,
            })
        return rows

    @staticmethod
    def _load_import_summary_state(state_path: Path) -> dict[str, object]:
        """Load cumulative import-summary state from disk.

        :param state_path: JSON file containing cumulative rows and history.
        :return: Existing state, or an empty state when no file exists.
        :raises ValueError: If the state file is malformed.
        :raises OSError: If the state file cannot be read.
        """
        if not state_path.is_file():
            return {}
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise ValueError(
                f"Invalid import summary state in '{state_path}': {error}"
            ) from error
        if (
            not isinstance(state, dict)
            or not isinstance(state.get("rows", []), list)
            or not isinstance(state.get("history", []), list)
        ):
            raise ValueError(f"Invalid import summary state in '{state_path}'.")
        return state

    @staticmethod
    def _merge_import_summary_rows(
        previous: object, current: list[ImportSummaryRow]
    ) -> list[ImportSummaryRow]:
        """Merge the latest import rows with prior submission statuses.

        :param previous: Previously stored import-summary rows.
        :param current: Rows produced by the current import operation.
        :return: One latest row per submission, sorted by identifier.
        """
        merged: dict[str, ImportSummaryRow] = {}
        if isinstance(previous, list):
            for row in previous:
                if not isinstance(row, dict) or not isinstance(row.get("submission"), str):
                    continue
                warnings = row.get("warnings", [])
                merged[row["submission"]] = {
                    "submission": row["submission"],
                    "status": str(row.get("status", "unknown")),
                    "required_files": str(row.get("required_files", "n/a")),
                    "uml_status": str(row.get("uml_status", "not applicable")),
                    "files_copied": str(row.get("files_copied", "0")),
                    "warnings": [str(item) for item in warnings]
                    if isinstance(warnings, list) else [],
                }
        for row in current:
            merged[row["submission"]] = row
        return [merged[name] for name in sorted(merged)]

    def _write_import_summary(
        self,
        result: ImportResult,
        document_path: Path | None = None,
        summary_rows: list[ImportSummaryRow] | None = None,
        run_time: str | None = None,
        title: str = "Import Summary",
        history: list[object] | None = None,
        processed_count: int | None = None,
        total_count: int | None = None,
    ) -> Path:
        """Write a current or cumulative Markdown import summary.

        :param result: Completed import result containing the current archive
            and archive-level warnings.
        :param document_path: Destination summary path; defaults to the
            workspace-level import summary.
        :param summary_rows: Rows to render; defaults to the current import's
            submissions.
        :param run_time: Formatted operation timestamp; generated when omitted.
        :param title: Markdown document heading.
        :param history: Archived import runs to link from a cumulative summary.
        :param processed_count: Number of submissions imported in this run.
        :param total_count: Number of known submissions represented in the rows.
        :return: Workspace path of the generated import summary.
        """
        summary_path = document_path or self.output_root / "import-summary.md"
        rows = (
            summary_rows
            if summary_rows is not None
            else self._summary_rows_from_result(result)
        )
        if run_time is None:
            local_now = datetime.now().astimezone().replace(microsecond=0)
            run_time = f"{local_now.strftime('%Y-%m-%d %H:%M:%S')} ({local_now.tzname() or 'local'})"
        names = load_submission_names(self.output_root)
        rendered_rows: list[list[str]] = []
        warning_sections: list[tuple[str, list[str]]] = []
        for row in rows:
            identifier = row["submission"]
            warnings = row.get("warnings", [])
            status_cell = (
                f"[{row['status']}](#{self._warning_anchor(identifier)})"
                if warnings else row["status"]
            )
            rendered_rows.append([
                relative_markdown_link(
                    display_submission_name(identifier, names),
                    self.output_root / "students" / identifier,
                    summary_path,
                ),
                status_cell, row["required_files"], row["uml_status"],
                row["files_copied"], str(len(warnings)),
            ])
            if warnings:
                warning_sections.append((identifier, warnings))

        headers = [
            "Submission", "Import status", "Required files", "UML status",
            "Files copied", "Warnings",
        ]
        widths = [
            max([len(header)] + [len(row[index]) for row in rendered_rows])
            for index, header in enumerate(headers)
        ]
        format_row = lambda values: "| " + " | ".join(
            value.replace("|", "\\|").ljust(widths[index])
            for index, value in enumerate(values)
        ) + " |"
        separator = "| " + " | ".join(
            "-" * max(3, width) for width in widths
        ) + " |"
        archive_reference = (
            relative_markdown_link(
                relative_markdown_path(result.raw_archive, summary_path),
                result.raw_archive,
                summary_path,
            )
            if result.raw_archive is not None
            and result.raw_archive.is_relative_to(self.output_root)
            else f"`{result.raw_archive}`"
        )
        workspace_reference = relative_markdown_link(
            relative_markdown_path(self.output_root, summary_path),
            self.output_root,
            summary_path,
        )
        current_count = processed_count if processed_count is not None else len(result.submissions)
        known_count = total_count if total_count is not None else len(rows)
        lines = [
            f"# {title}", "",
            f"Workspace: {workspace_reference}  ",
            f"Imported archive: {archive_reference}  ",
            f"Ran at: {run_time}  ",
            f"Submissions imported in this run: {current_count}  ",
            f"Total submissions known: {known_count}  ",
            f"Submissions requiring manual review: "
            f"{sum(bool(row.get('warnings')) for row in rows)}", "",
            format_row(headers), separator,
            *(format_row(row) for row in rendered_rows),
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
                history_path = self.output_root / relative_path
                submissions = record.get("submissions", [])
                submission_count = len(submissions) if isinstance(submissions, list) else 0
                lines.append(
                    f"- `{record.get('ran_at', 'unknown time')}`: "
                    f"{relative_markdown_link(Path(relative_path).as_posix(), history_path, summary_path)} "
                    f"({submission_count} submissions)"
                )
        if warning_sections or result.warnings:
            lines.extend(["", "## Manual Review Warnings", ""])
            for identifier, warnings in warning_sections:
                anchor = self._warning_anchor(identifier)
                submission_link = relative_markdown_link(
                    display_submission_name(identifier, names),
                    self.output_root / "students" / identifier,
                    summary_path,
                )
                lines.append(f'<a id="{anchor}"></a>')
                lines.append(f"### {submission_link}")
                lines.extend(f"- {warning}" for warning in warnings)
            if result.warnings:
                lines.append("### Import")
                lines.extend(f"- {warning}" for warning in result.warnings)
        summary_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return summary_path

    @staticmethod
    def _warning_anchor(identifier: str) -> str:
        """Create a stable HTML anchor for one submission's warning section.

        :param identifier: Stable normalized submission identifier.
        :return: Anchor identifier used by the summary table and warning heading.
        """
        normalized = re.sub(r"[^a-z0-9]+", "-", identifier.casefold()).strip("-")
        return f"import-warning-{normalized or 'submission'}"

    def _safe_entries(self, archive: ZipFile) -> list[str]:
        """Return non-directory archive entries and reject unsafe paths.

        :param archive: Open ZIP archive being inspected.
        :return: Valid POSIX member names.
        :raises ValueError: If a member escapes the archive root.
        """
        entries: list[str] = []
        for info in archive.infolist():
            path = PurePosixPath(info.filename)
            if info.is_dir():
                continue
            if self._is_os_metadata(path):
                continue
            if path.is_absolute() or ".." in path.parts:
                raise ValueError(f"Unsafe path in student-canvas-submissions: '{info.filename}'.")
            entries.append(info.filename)
        return entries

    @staticmethod
    def _is_os_metadata(path: PurePosixPath) -> bool:
        """Identify filesystem metadata that should not affect imports.

        :param path: Archive member path to inspect.
        :return: ``True`` when the path is macOS or Finder metadata.
        """
        return "__MACOSX" in path.parts or path.name == ".DS_Store" or path.name.startswith("._")

    def _discover_groups(self, entries: list[str]) -> list[tuple[str, list[str]]]:
        """Group archive files into direct or nested submissions.

        :param entries: Safe file names from the bulk archive.
        :return: Pairs of display source name and member names.
        """
        original_paths = [PurePosixPath(name) for name in entries]
        paths = original_paths
        wrapper = bool(paths and all(path.parts[0].lower() == "submissions" for path in paths))
        if wrapper:
            paths = [PurePosixPath(*path.parts[1:]) for path in paths]
        groups: dict[str, tuple[str, list[str]]] = {}
        for index, path in enumerate(paths):
            if len(path.parts) > 1:
                group = self._directory_group_key(path.parts[0])
                # Use the normalized directory key for naming; original
                # members remain available in metadata for audit purposes.
                display_name = group
            elif self.required_filename:
                group = self._submission_group_key(path.name)
                display_name = group
            else:
                group = path.name
                display_name = path.name
            if group not in groups:
                groups[group] = (display_name, [])
            groups[group][1].append(str(original_paths[index]))
        return list(groups.values())

    @staticmethod
    def _directory_group_key(directory_name: str) -> str:
        """Normalize a directory name used to contain one submission.

        :param directory_name: First directory component from an archive path.
        :return: Student name and first numeric metadata component.
        """
        return SubmissionImporter._student_identifier(directory_name)

    def _submission_group_key(self, filename: str) -> str:
        """Find the shared Canvas metadata prefix for a direct file.

        :param filename: Basename generated by the Canvas export.
        :return: Key shared by files belonging to the same submission.
        """
        return self._student_identifier(Path(filename).stem)

    @staticmethod
    def _student_identifier(source_name: str) -> str:
        """Extract the student name and first Canvas numeric metadata value.

        :param source_name: Canvas-generated filename or submission directory
            name to normalize.
        :return: Identifier containing the name and first numeric component,
            or the cleaned source name when no numeric component is present.
        """
        stem = Path(source_name).stem
        # Late is Canvas submission metadata, never part of the stable
        # student identifier. Remove both the bracketed marker used by Canvas
        # and a delimiter-separated spelling seen in exported directories.
        stem = re.sub(r"\s*\[LATE\]\s*", "_", stem, flags=re.IGNORECASE)
        stem = re.sub(r"(?i)(?:(?<=^)|(?<=[-_\s]))LATE(?=$|[-_\s])", "", stem)
        stem = re.sub(r"[-_\s]+", "_", stem).strip("_ ")
        match = re.match(r"^(.*?)[-_](\d+)(?:[-_].*)?$", stem)
        if match:
            name = match.group(1).rstrip("-_ ")
            stem = f"{name}_{match.group(2)}"
        return re.sub(r"[-_]+$", "", stem)

    def _import_group(
        self,
        archive: ZipFile,
        source_name: str,
        members: list[str],
        used_names: dict[str, int],
        run: RunRecord,
    ) -> Submission | None:
        """Normalize one discovered submission and write its metadata.

        :param archive: Open bulk ZIP containing the submission.
        :param source_name: Original Canvas filename or nested submission name.
        :param members: Archive members belonging to this submission.
        :param used_names: Previously allocated internal names.
        :param run: Active operation used to preserve files before override.
        :return: The normalized submission record, or ``None`` when an existing
            submission is skipped in new-only mode.
        """
        preferred_name = self._internal_name(source_name)
        identifier = self._unique_name(preferred_name, used_names)
        workspace = self.output_root / "students" / identifier
        if workspace.exists():
            if self.existing_policy == "new":
                return None
            if self.existing_policy == "override":
                self._archive_existing_workspace(run, workspace, identifier)
                shutil.rmtree(workspace)
        workspace.mkdir(parents=True, exist_ok=False)
        if self.structured_submissions:
            if not any(member.lower().endswith(".zip") for member in members):
                return self._import_canvas_root_group(
                    archive, source_name, members, used_names, identifier, workspace
                )
            return self._import_structured_group(
                archive, source_name, members, used_names, identifier, workspace
            )
        source_root = workspace / "src-files"
        source_root.mkdir()
        warnings: list[str] = []
        ignored_files = _IgnoredFileTracker(self._instructor_basenames)
        if identifier != preferred_name:
            warnings.append(
                f"internal name '{preferred_name}' collided; assigned '{identifier}'"
            )
        copied: list[str] = []
        recovered = False

        if len(members) == 1 and members[0].lower().endswith(".zip"):
            recovered, copied, archive_warnings = self._recover_zip(
                archive, members[0], source_root, ignored_files
            )
            warnings.extend(archive_warnings)
        else:
            for member in members:
                member_name = PurePosixPath(member).name
                normalized_name = self._normalized_filename(member_name)
                allowed_names = {
                    Path(self.required_filename).name
                    if self.required_filename else "",
                    *(Path(name).name for name in self.optional_filenames),
                }
                if normalized_name not in allowed_names:
                    ignored_files.record(
                        member_name,
                        f"extra file '{member_name}' was ignored",
                        normalized_name,
                    )
                    continue
                target = source_root / normalized_name
                with archive.open(member) as source, target.open("wb") as destination:
                    shutil.copyfileobj(source, destination)
                copied.append(target.name)
            if len(members) > 1 and not copied:
                warnings.append("multiple files were submitted but none matched the configured files")
        warnings.extend(ignored_files.warning_messages())

        metadata = {
            "identifier": identifier,
            "original_filename": source_name,
            "source_archive": str(self.archive_path),
            "source_members": members,
            "recovered_from_archive": recovered,
            "files": copied,
            "student_files": copied,
            "required_files": [self.required_filename]
            if self.required_filename
            else [],
            "ignored_instructor_files": ignored_files.ignored_instructor_files,
            "potential_extra_credit_files": ignored_files.potential_extra_credit_files,
            "warnings": warnings,
        }
        with (workspace / "submission_metadata.json").open("w", encoding="utf-8") as file:
            json.dump(metadata, file, indent=2)
        return Submission(identifier, source_name, str(self.archive_path), workspace,
                          tuple(copied), tuple(warnings), recovered,
                          tuple(ignored_files.ignored_instructor_files),
                          tuple(ignored_files.potential_extra_credit_files))

    @staticmethod
    def _archive_existing_workspace(
        run: RunRecord,
        workspace: Path,
        identifier: str,
    ) -> None:
        """Preserve files before an existing submission is overridden.

        :param run: Active import run receiving archived files.
        :param workspace: Existing normalized submission workspace.
        :param identifier: Stable submission identifier used in archive paths.
        :raises OSError: If an existing file cannot be archived.
        """
        for path in sorted(item for item in workspace.rglob("*") if item.is_file()):
            relative = path.relative_to(workspace).as_posix()
            run.archive(
                path,
                f"overridden/students/{identifier}/{relative}",
            )

    def _import_canvas_root_group(
        self,
        archive: ZipFile,
        source_name: str,
        members: list[str],
        used_names: dict[str, int],
        identifier: str,
        workspace: Path,
    ) -> Submission:
        """Import files submitted directly at a Canvas submission root.

        :param archive: Open outer Canvas archive.
        :param source_name: Canvas-generated name for the submission group.
        :param members: Direct outer-archive members belonging to the student.
        :param used_names: Allocated submission identifiers.
        :param identifier: Normalized identifier assigned to this submission.
        :param workspace: Destination student workspace.
        :return: Imported submission record with a no-ZIP warning.
        """
        source_root = workspace / "src-files"
        uml_root = workspace / "uml-diagrams"
        source_root.mkdir()
        uml_root.mkdir()
        warnings = [
            "student submitted multiple files directly to the Canvas root; no ZIP was provided"
        ]
        copied: list[str] = []
        ignored_files = _IgnoredFileTracker(self._instructor_basenames)
        uml_metadata: dict[str, object] = {
            "status": "missing_uml_files",
            "directory": None,
            "class_files": [],
            "sequence_files": [],
            "files": [],
        }
        ignored_instructor_files: list[str] = []
        potential_extra_credit_files: list[str] = []
        allowed = {
            Path(name).name for name in (*self.required_filenames, *self.optional_filenames)
        }
        for member in members:
            filename = PurePosixPath(member).name
            lowered = filename.lower()
            if "class" in lowered or "sequence" in lowered:
                self._copy_uml_files(
                    archive, [member], uml_root, uml_metadata, warnings
                )
                continue
            normalized_name = self._normalized_filename(filename)
            if normalized_name not in allowed:
                ignored_files.record(
                    filename,
                    f"additional Canvas-root file '{filename}' was ignored",
                    normalized_name,
                )
                continue
            target = source_root / normalized_name
            if target.exists():
                warnings.append(f"duplicate submitted file '{normalized_name}' was ignored")
                continue
            with archive.open(member) as source, target.open("wb") as destination:
                shutil.copyfileobj(source, destination)
            copied.append(normalized_name)
        for required in self.required_filenames:
            if Path(required).name not in copied:
                warnings.append(f"required file '{required}' was not found")
        class_files = uml_metadata["class_files"]
        sequence_files = uml_metadata["sequence_files"]
        if isinstance(class_files, list) and isinstance(sequence_files, list):
            if class_files and sequence_files:
                uml_metadata["status"] = "complete"
            elif class_files or sequence_files:
                uml_metadata["status"] = "missing_class_or_sequence"
        warnings.extend(ignored_files.warning_messages())
        self._write_structured_metadata(
            workspace, identifier, source_name, members, copied, warnings,
            uml_metadata, self.required_filenames,
            ignored_files.ignored_instructor_files,
            ignored_files.potential_extra_credit_files,
        )
        return Submission(identifier, source_name, str(self.archive_path), workspace,
                          tuple(copied), tuple(warnings), False,
                          tuple(ignored_files.ignored_instructor_files),
                          tuple(ignored_files.potential_extra_credit_files))

    def _import_structured_group(
        self,
        archive: ZipFile,
        source_name: str,
        members: list[str],
        used_names: dict[str, int],
        identifier: str,
        workspace: Path,
    ) -> Submission:
        """Import a Milestone 2 ZIP with source files and UML artifacts.

        :param archive: Open outer Canvas archive.
        :param source_name: Canvas-generated name for the submission group.
        :param members: Outer-archive members belonging to the student.
        :param used_names: Allocated submission identifiers.
        :param identifier: Normalized identifier assigned to this submission.
        :param workspace: Destination student workspace.
        :return: Imported submission record with layout warnings.
        """
        source_root = workspace / "src-files"
        uml_root = workspace / "uml-diagrams"
        source_root.mkdir()
        uml_root.mkdir()
        warnings: list[str] = []
        copied: list[str] = []
        uml_metadata: dict[str, object] = {
            "status": "missing_directory",
            "directory": None,
            "class_files": [],
            "sequence_files": [],
            "files": [],
        }

        zip_members = [member for member in members if member.lower().endswith(".zip")]
        if len(zip_members) != 1:
            warnings.append("expected exactly one submitted ZIP file")
            if not zip_members:
                warnings.append("submission is not a ZIP and could not be structurally imported")
            else:
                warnings.append(f"multiple submitted ZIP files found: {zip_members}")
            metadata = self._write_structured_metadata(
                workspace, identifier, source_name, members, copied, warnings,
                uml_metadata, self.required_filenames,
            )
            return Submission(identifier, source_name, str(self.archive_path), workspace,
                              tuple(copied), tuple(warnings), False)

        import io
        with archive.open(zip_members[0]) as source:
            data = io.BytesIO(source.read())
        try:
            with ZipFile(data) as submitted:
                entries = self._safe_entries(submitted)
                duplicate_paths = [
                    name for name in dict.fromkeys(entries) if entries.count(name) > 1
                ]
                if duplicate_paths:
                    warnings.append(f"duplicate ZIP entries found: {duplicate_paths}")
                top_dirs = []
                root_files = []
                for name in entries:
                    path = PurePosixPath(name)
                    if len(path.parts) == 1:
                        root_files.append(name)
                    elif path.parts[0] not in top_dirs:
                        top_dirs.append(path.parts[0])
                required_root_names = {
                    Path(name).name for name in self.required_filenames
                }
                flat_uml_dirs = [
                    directory for directory in top_dirs
                    if "uml" in directory.lower()
                ]
                flat_layout = bool(
                    any(
                        self._normalized_filename(name) in required_root_names
                        for name in root_files
                    )
                    and len(flat_uml_dirs) <= 1
                )
                if flat_layout:
                    warnings.append(
                        "submission has no single top-level project directory; "
                        "imported using flat-layout fallback"
                    )
                if not flat_layout and len(top_dirs) != 1:
                    warnings.append(
                        f"expected one top-level directory; found {top_dirs or 'none'}"
                    )
                    metadata = self._write_structured_metadata(
                        workspace, identifier, source_name, members, copied,
                        warnings, uml_metadata, self.required_filenames,
                    )
                    return Submission(identifier, source_name, str(self.archive_path), workspace,
                                      tuple(copied), tuple(warnings), False)
                project_dir = None if flat_layout else top_dirs[0]
                if root_files and not flat_layout:
                    warnings.append(f"files outside the top-level directory: {root_files}")
                direct_files = root_files if flat_layout else [
                    name for name in entries
                    if PurePosixPath(name).parts[:1] == (project_dir,)
                    and len(PurePosixPath(name).parts) == 2
                ]
                ignored_files = _IgnoredFileTracker(self._instructor_basenames)
                allowed = {
                    Path(name).name
                    for name in (*self.required_filenames, *self.optional_filenames)
                }
                for name in direct_files:
                    filename = PurePosixPath(name).name
                    normalized_name = self._normalized_filename(filename)
                    lowered = filename.lower()
                    if normalized_name not in allowed:
                        if "class" not in lowered and "sequence" not in lowered:
                            ignored_files.record(
                                filename,
                                f"additional root file '{filename}' was ignored",
                                normalized_name,
                            )
                        continue
                    target = source_root / normalized_name
                    if target.exists():
                        warnings.append(
                            f"duplicate submitted file '{normalized_name}' was ignored"
                        )
                        continue
                    with submitted.open(name) as source, target.open("wb") as destination:
                        shutil.copyfileobj(source, destination)
                    copied.append(normalized_name)
                for required in self.required_filenames:
                    if Path(required).name not in copied:
                        warnings.append(f"required file '{required}' was not found")

                uml_dirs = flat_uml_dirs if flat_layout else [
                    f"{project_dir}/{directory_name}"
                    for directory_name in dict.fromkeys(
                        PurePosixPath(name).parts[1]
                        for name in entries
                        if len(PurePosixPath(name).parts) >= 3
                        and PurePosixPath(name).parts[0] == project_dir
                    )
                    if "uml" in directory_name.lower()
                ]
                selected_uml = uml_dirs[0] if uml_dirs else None
                if len(uml_dirs) > 1:
                    warnings.append(f"additional UML directories ignored: {uml_dirs[1:]}")
                parent_matches = [
                    name for name in direct_files
                    if self._normalized_filename(PurePosixPath(name).name) not in allowed
                    and ("class" in PurePosixPath(name).name.lower()
                         or "sequence" in PurePosixPath(name).name.lower())
                ]
                if selected_uml:
                    uml_metadata["directory"] = selected_uml
                    uml_files = [
                        name for name in entries
                        if (
                            len(PurePosixPath(name).parts)
                            == (2 if flat_layout else 3)
                        )
                        and PurePosixPath(name).parts[:len(PurePosixPath(selected_uml).parts)]
                        == PurePosixPath(selected_uml).parts
                    ]
                    self._copy_uml_files(
                        submitted, uml_files, uml_root, uml_metadata, warnings
                    )
                    if parent_matches:
                        warnings.append(
                            f"UML files outside the selected UML directory were ignored: {parent_matches}"
                        )
                else:
                    fallback = parent_matches
                    if fallback:
                        warnings.append("UML files were found in the project root instead of an UML directory")
                        uml_metadata["status"] = "fallback_files_outside_uml_directory"
                        self._copy_uml_files(
                            submitted, fallback, uml_root, uml_metadata, warnings
                        )
                    else:
                        warnings.append("no UML directory or qualifying UML files were found")
                if selected_uml and uml_metadata["status"] == "missing_directory":
                    uml_metadata["status"] = "complete"
                    class_files = uml_metadata["class_files"]
                    sequence_files = uml_metadata["sequence_files"]
                    if not class_files:
                        uml_metadata["status"] = "missing_class"
                    if not sequence_files:
                        uml_metadata["status"] = "missing_sequence" if class_files else "missing_class_and_sequence"
                warnings.extend(ignored_files.warning_messages())
                ignored_instructor_files = ignored_files.ignored_instructor_files
                potential_extra_credit_files = ignored_files.potential_extra_credit_files
        except BadZipFile:
            warnings.append("submitted ZIP is malformed")
            ignored_instructor_files = []
            potential_extra_credit_files = []
        self._write_structured_metadata(
            workspace, identifier, source_name, members, copied, warnings, uml_metadata
            , self.required_filenames, ignored_instructor_files,
            potential_extra_credit_files
        )
        return Submission(identifier, source_name, str(self.archive_path), workspace,
                          tuple(copied), tuple(warnings), False,
                          tuple(ignored_instructor_files),
                          tuple(potential_extra_credit_files))

    def _copy_uml_files(
        self,
        submitted: ZipFile,
        members: list[str],
        destination: Path,
        uml_metadata: dict[str, object],
        warnings: list[str],
    ) -> None:
        """Copy matching direct UML files and record their classifications.

        :param submitted: Open student submission ZIP.
        :param members: Direct UML file members to inspect.
        :param destination: Student ``uml-diagrams`` directory.
        :param uml_metadata: Mutable UML metadata record.
        :param warnings: Mutable warning collection.
        """
        class_files = uml_metadata["class_files"]
        sequence_files = uml_metadata["sequence_files"]
        copied_files = uml_metadata["files"]
        assert isinstance(class_files, list)
        assert isinstance(sequence_files, list)
        assert isinstance(copied_files, list)
        for member in members:
            filename = PurePosixPath(member).name
            lowered = filename.lower()
            is_class = "class" in lowered
            is_sequence = "sequence" in lowered
            if not is_class and not is_sequence:
                warnings.append(f"additional UML-directory file '{filename}' was ignored")
                continue
            target = destination / filename
            if target.exists():
                warnings.append(f"duplicate UML filename '{filename}' was ignored")
                continue
            with submitted.open(member) as source, target.open("wb") as output:
                shutil.copyfileobj(source, output)
            copied_files.append(filename)
            if is_class:
                class_files.append(filename)
            if is_sequence:
                sequence_files.append(filename)
            if is_class and is_sequence:
                warnings.append(f"UML file '{filename}' matched both class and sequence")
        if any(name in class_files for name in sequence_files):
            uml_metadata["status"] = "one_file_matches_both"

    @staticmethod
    def _write_structured_metadata(
        workspace: Path,
        identifier: str,
        source_name: str,
        members: list[str],
        copied: list[str],
        warnings: list[str],
        uml_metadata: dict[str, object],
        required_files: Iterable[str],
        ignored_instructor_files: Iterable[str] = (),
        potential_extra_credit_files: Iterable[str] = (),
    ) -> dict[str, object]:
        """Write metadata for a structured submission import.

        :param workspace: Destination student workspace.
        :param identifier: Normalized submission identifier.
        :param source_name: Canvas-generated source name.
        :param members: Outer-archive members for the submission.
        :param copied: Copied source filenames.
        :param warnings: Import warnings requiring review.
        :param uml_metadata: UML discovery and classification metadata.
        :param ignored_instructor_files: Instructor files submitted but not
            copied into the student workspace.
        :param potential_extra_credit_files: Ignored filenames whose tokens
            suggest possible extra-credit material.
        :return: Metadata written to disk.
        """
        metadata = {
            "identifier": identifier,
            "original_filename": source_name,
            "source_members": members,
            "files": copied,
            "student_files": copied,
            "required_files": [],
            "ignored_instructor_files": list(ignored_instructor_files),
            "potential_extra_credit_files": list(potential_extra_credit_files),
            "warnings": warnings,
            "uml": uml_metadata,
        }
        metadata["required_files"] = [Path(name).name for name in required_files]
        (workspace / "submission_metadata.json").write_text(
            json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
        )
        return metadata

    def _normalized_filename(self, filename: str) -> str:
        """Choose the normalized filename used by downstream grading.

        :param filename: Basename supplied by the Canvas export.
        :return: Configured milestone filename when the export contains it as
            a suffix; otherwise the original basename.
        """
        if self.required_filename or self.required_filenames:
            expected_names = [
                *self.required_filenames,
                self.required_filename,
                *self.optional_filenames,
                *self.instructor_filenames,
            ]
            for expected_name in expected_names:
                if not expected_name:
                    continue
                expected = Path(expected_name).name
                if Path(filename).suffix.casefold() != Path(expected).suffix.casefold():
                    continue
                filename_stem = Path(filename).stem
                expected_stem = Path(expected).stem
                suffix_pattern = (
                    rf"(?:^|[-_ ]){re.escape(expected_stem)}(?:-\d+)?$"
                )
                if re.search(suffix_pattern, filename_stem, re.IGNORECASE):
                    return expected
        return filename

    def _recover_zip(
        self,
        archive: ZipFile,
        member: str,
        workspace: Path,
        ignored_files: _IgnoredFileTracker,
    ) -> tuple[bool, list[str], list[str]]:
        """Recover root-level milestone files from a submitted ZIP.

        :param archive: Open bulk ZIP containing the submitted ZIP.
        :param member: Member name of the submitted ZIP.
        :param workspace: Destination ``src-files`` directory.
        :param ignored_files: Tracker receiving files rejected from the ZIP.
        :return: Recovery flag, copied names, and review warnings.
        """
        copied: list[str] = []
        zip_warning = (
            "student submitted a ZIP file; checking the root of the student's "
            "ZIP submission for required files"
        )
        warnings = [
            zip_warning,
            "submission ZIP preserved in the raw archive and root files were recovered",
        ]
        if self.required_filename is None:
            return False, copied, [
                zip_warning,
                "submitted ZIP cannot be normalized without a required filename",
            ]
        import io
        with archive.open(member) as source:
            data = io.BytesIO(source.read())
        try:
            with ZipFile(data) as submitted:
                root = [info for info in submitted.infolist()
                        if not info.is_dir() and len(PurePosixPath(info.filename).parts) == 1]
                required_name = Path(self.required_filename).name
                required = [
                    info for info in root
                    if self._normalized_filename(info.filename) == required_name
                ]
                if len(required) != 1:
                    return False, copied, [
                        zip_warning,
                        "required file is missing or ambiguous at the root of "
                        "the student's ZIP submission",
                    ]
                allowed = {
                    Path(name).name
                    for name in (*self.required_filenames, *self.optional_filenames)
                }
                for info in root:
                    normalized_name = self._normalized_filename(info.filename)
                    if normalized_name in allowed:
                        target = workspace / normalized_name
                        if target.exists():
                            warnings.append(
                                f"duplicate submitted file '{normalized_name}' was ignored"
                            )
                            continue
                        with submitted.open(info) as source, target.open("wb") as destination:
                            shutil.copyfileobj(source, destination)
                        copied.append(normalized_name)
                    elif normalized_name != required_name:
                        ignored_files.record(
                            info.filename,
                            f"extra file '{info.filename}' was ignored",
                            normalized_name,
                        )
                if any(len(PurePosixPath(info.filename).parts) > 1 for info in submitted.infolist()):
                    warnings.append("nested files in the submitted ZIP require manual review")
                return True, copied, warnings
        except BadZipFile:
            return False, copied, [zip_warning, "submitted ZIP is malformed"]

    def _internal_name(self, source_name: str) -> str:
        """Create a stable filesystem-safe name from a Canvas filename.

        :param source_name: Original source filename or nested submission name.
        :return: Sanitized internal submission name.
        """
        stem = self._student_identifier(source_name)
        stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-")
        return stem or "submission"

    @staticmethod
    def _unique_name(name: str, used_names: dict[str, int]) -> str:
        """Disambiguate an internal name without discarding a submission.

        :param name: Preferred internal name.
        :param used_names: Mutable map of allocated names and occurrence counts.
        :return: Unique deterministic name.
        """
        count = used_names.get(name, 0)
        used_names[name] = count + 1
        return name if count == 0 else f"{name}-{count + 1}"


def import_submissions(
    archive_path: str | Path,
    output_root: str | Path,
    required_filename: str | None = None,
    optional_filenames: Iterable[str] = ("README.md",),
    existing_policy: ExistingImportPolicy = "cancel",
    instructor_filenames: Iterable[str] = (),
) -> ImportResult:
    """Import student-canvas-submissions using a one-call convenience interface.

    :param archive_path: Student-canvas-submissions ZIP to import.
    :param output_root: Directory receiving the imported workspaces.
    :param required_filename: Student file expected by the milestone.
    :param optional_filenames: Files allowed alongside the required file.
    :param existing_policy: Action for existing submissions: cancel, override,
        or add only new submissions.
    :param instructor_filenames: Additional instructor filenames to group when
        students submit them; extracted template files are discovered
        automatically.
    :return: Imported submissions and warnings.
    """
    return SubmissionImporter(
        archive_path,
        output_root,
        required_filename,
        optional_filenames,
        existing_policy=existing_policy,
        instructor_filenames=instructor_filenames,
    ).import_submissions()

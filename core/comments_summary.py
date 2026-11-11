"""Render and persist cumulative student-comment summaries."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TypedDict

from core.markdown import relative_markdown_link, relative_markdown_path
from core.rubric import Number


class CommentSummaryRow(TypedDict):
    """Store the latest generated comments for one submission."""

    submission: str
    display_name: str
    total_deduction: Number
    comment_path: str


def load_comment_summary_state(state_path: Path) -> dict[str, object]:
    """Load cumulative comment-summary state from a JSON file.

    :param state_path: JSON file containing cumulative rows and run history.
    :return: Existing state, or an empty state when no file exists.
    :raises ValueError: If the state file is malformed.
    :raises OSError: If an existing state file cannot be read.
    """
    if not state_path.is_file():
        return {}

    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ValueError(
            f"Invalid comment summary state in '{state_path}': {error}"
        ) from error
    if (
        not isinstance(state, dict)
        or not isinstance(state.get("rows", []), list)
        or not isinstance(state.get("history", []), list)
    ):
        raise ValueError(f"Invalid comment summary state in '{state_path}'.")
    return state


def merge_comment_summary_rows(
    previous: object,
    current: list[CommentSummaryRow],
) -> list[CommentSummaryRow]:
    """Merge newly generated comment rows into the cumulative table.

    :param previous: Rows retained from earlier comment-generation runs.
    :param current: Rows produced by the current run.
    :return: One latest row per submission, sorted by identifier.
    """
    merged: dict[str, CommentSummaryRow] = {}
    if isinstance(previous, list):
        for row in previous:
            if not isinstance(row, dict) or not isinstance(row.get("submission"), str):
                continue
            deduction = row.get("total_deduction", 0)
            if isinstance(deduction, bool) or not isinstance(deduction, (int, float)):
                continue
            merged[row["submission"]] = {
                "submission": row["submission"],
                "display_name": str(row.get("display_name", row["submission"])),
                "total_deduction": deduction,
                "comment_path": str(
                    row.get(
                        "comment_path",
                        f"students/{row['submission']}/comments.md",
                    )
                ),
            }
    for row in current:
        merged[row["submission"]] = row
    return [merged[name] for name in sorted(merged, key=str.casefold)]


def write_comment_summary(
    workspace: Path,
    summary_path: Path,
    rows: list[CommentSummaryRow],
    run_time: str,
    title: str = "Comment Summary",
    processed_count: int | None = None,
    total_count: int | None = None,
    history: list[object] | None = None,
    artifact_root: Path | None = None,
) -> Path:
    """Write a Markdown table linking students to their generated comments.

    :param workspace: Workspace containing student directories and run history.
    :param summary_path: Markdown file receiving the summary.
    :param rows: Latest comment row for each represented submission.
    :param run_time: Local timestamp associated with this generation run.
    :param title: Markdown heading for the summary.
    :param processed_count: Number of students processed by the current run.
    :param total_count: Number of students represented in ``rows``.
    :param history: Prior generation runs to link from a cumulative summary.
    :param artifact_root: Root containing comment files linked by this summary.
    :return: The written summary path.
    :raises OSError: If the summary cannot be written.
    """
    artifact_root = artifact_root or workspace
    headers = ["Student", "Total deductions", "Comments"]
    table_rows: list[list[str]] = []
    for row in rows:
        identifier = row["submission"]
        comment_target = artifact_root / row["comment_path"]
        table_rows.append([
            relative_markdown_link(
                row["display_name"], workspace / "students" / identifier, summary_path
            ),
            _format_deduction(row["total_deduction"]),
            relative_markdown_link("Open comments", comment_target, summary_path),
        ])

    widths = [
        max([len(header)] + [len(row[index]) for row in table_rows])
        for index, header in enumerate(headers)
    ]
    format_row = lambda values: "| " + " | ".join(
        value.replace("|", "\\|").ljust(widths[index])
        for index, value in enumerate(values)
    ) + " |"
    separator = "| " + " | ".join(
        "-" * max(3, width) for width in widths
    ) + " |"
    workspace_link = relative_markdown_link(
        relative_markdown_path(workspace, summary_path), workspace, summary_path
    )
    lines = [
        f"# {title}", "",
        f"Workspace: {workspace_link}  ",
        f"Ran at: {run_time}  ",
        f"Students processed in this run: "
        f"{processed_count if processed_count is not None else len(rows)}  ",
        f"Total students represented: "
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
            history_path = workspace / relative_path
            submissions = record.get("submissions", [])
            submission_count = len(submissions) if isinstance(submissions, list) else 0
            lines.append(
                f"- `{record.get('ran_at', 'unknown time')}`: "
                f"{relative_markdown_link(relative_path, history_path, summary_path)} "
                f"({submission_count} students)"
            )
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary_path


def _format_deduction(value: Number) -> str:
    """Format a non-negative rubric deduction for a summary table.

    :param value: Effective deduction after rubric caps and selections.
    :return: Deduction with a leading minus sign, or ``0`` when no points are
        deducted.
    """
    formatted = f"{value:g}"
    return "0" if value == 0 else f"-{formatted}"

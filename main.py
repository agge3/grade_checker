"""
Matching expected output for our supplied testcases
Run unpublished testcases with expected output (we never got around to this)

Global variables

[x] bash script (`find_hpp.sh` returns none): Lack of header files (all code in one file)
"""

import config
from tools import util

import argparse
import hashlib
import json
import os
import re
import shlex
import sys
from pathlib import Path
from collections.abc import Callable
from typing import Mapping, Sequence

from core.workspace import Workspace, create_workspace as initialize_workspace
from core.submission_importer import (
    ExistingImportConflict,
    ImportResult,
    SubmissionImporter,
)
from core.teacher_importer import TeacherImportResult, TeacherImporter
from core.workspace_reporter import WorkspaceReportResult, WorkspaceReporter
from core.run_history import RunRecord, record_run
from core.comments_summary import (
    CommentSummaryRow,
    load_comment_summary_state,
    merge_comment_summary_rows,
    write_comment_summary,
)
from core.submission_names import (
    SUBMISSION_NAMES_FILENAME,
    display_submission_name,
    format_submission_label,
    load_submission_names,
)
from core.similarity import SimilarityAnalyzer, temporary_source_index
from core.report_index import (
    create_buildtime_log_index,
    create_file_index,
    create_report_index,
    create_runtime_log_index,
    ReportIndexResult,
)
from core.rubric import (
    AutomatedFinding,
    CompletedRubricChecklist,
    expand_automated_rubric,
    evaluate_rubric,
    parse_completed_checklist,
    parse_rubric,
    render_compiled_comments,
    render_rubric_checklist,
)


def _colorize(text: str, color: str) -> str:
    """Apply terminal color to human-facing command output when supported.

    :param text: Text to format for display.
    :param color: ANSI color name from the shared command-output palette.
    :return: Colored text for an interactive terminal, otherwise unchanged text.
    """
    prefix = {
        "red": "\033[31m",
        "green": "\033[32m",
        "yellow": "\033[33m",
        "blue": "\033[34m",
        "cyan": "\033[36m",
    }.get(color)
    if prefix and sys.stdout.isatty() and not os.environ.get("NO_COLOR"):
        return f"{prefix}{text}\033[0m"
    return text


def _print_equivalent_command(command: Sequence[str]) -> None:
    """Print a shell-safe command that reproduces an interactive operation.

    :param command: Individual executable and argument tokens to quote for a
        POSIX-compatible shell.
    """
    command_text = shlex.join([str(token) for token in command])
    print(
        f"{_colorize('Equivalent command:', 'cyan')} "
        f"{_colorize(command_text, 'green')}"
    )


def _python_executable() -> str:
    """Return the Python interpreter that is running the current command.

    :return: The interpreter path reported by the active Python process,
        including a virtual-environment interpreter when one is active.
    """
    return sys.executable


def _append_option(
    command: list[str], option: str, value: str | None
) -> None:
    """Append an optional command-line option and value when selected.

    :param command: Mutable command token list to extend.
    :param option: Option name, including its leading dashes.
    :param value: Selected value, or ``None`` when the option is omitted.
    """
    if value is not None:
        command.extend((option, value))


def _append_repeated_options(
    command: list[str], option: str, values: Sequence[str]
) -> None:
    """Append repeated command-line options for a sequence of values.

    :param command: Mutable command token list to extend.
    :param option: Repeated option name, including its leading dashes.
    :param values: Values selected by the interactive workflow.
    """
    for value in values:
        command.extend((option, value))


def _print_index_command(
    command_name: str,
    workspace: str,
    output: str | Path | None,
    name_mode: str,
    include_extension: bool,
    filepath_values: Sequence[str] = (),
    group_by_submission: bool = False,
) -> None:
    """Print the CLI form of a completed report-index operation.

    :param command_name: Canonical index command name.
    :param workspace: Workspace selected for indexing.
    :param output: Optional custom output directory.
    :param name_mode: Link naming mode selected by the user.
    :param include_extension: Whether link extensions are included.
    :param filepath_values: File or directory paths selected for a general
        index operation.
    :param group_by_submission: Whether multi-file links are grouped by
        submission.
    """
    command = [_python_executable(), "main.py", command_name, "--workspace", workspace]
    _append_repeated_options(command, "--file", filepath_values)
    _append_option(command, "--output", str(output) if output else None)
    if name_mode != "identifier":
        command.extend(("--name-by", name_mode))
    if include_extension:
        command.append("--include-extension")
    if group_by_submission:
        command.append("--group-by-submission")
    _print_equivalent_command(command)


# Grade HashTable.
def grade_hash_table():
    from core.build import Build
    from core.grader import Grader
    from core.shell import Shell

    # BUG: This legacy helper is never called and uses obsolete Build/Grader
    # constructor signatures and obsolete check-method signatures.
    shell = Shell()
    build = Build()

    grader = Grader(shell, "HashTable")
    score = 0

    # Helper script to grade extra credit.
    ec_args_lst = [
        "--smart_ptrs",
        "--templates",
        "--gtest",
    ]
    # Fixing the join statement
    ec_args = ' '.join(ec_args_lst)  # Join the list into a single string

    # Run the extra credit script
    stdout, stderr, code = shell.cmd(f"./check-ec.sh {ec_args}")
    try:
        score += float(stdout)  # Add the extra credit score
    except ValueError as e:
        print(e)

    # Generic grading (applies to all milestones).
    score += grader.check_headers()
    func_score, comments_score, clazz_comment = grader.check_func()
    score += func_score + comments_score + clazz_comment  # Simplified this part

    # HashTable specific grading.
    score += grader.check_prime()
    score += grader.check_list()

    return score  # Return the final grade score


def _create_workspace_parser() -> argparse.ArgumentParser:
    """Build the parser for the workspace-creation command.

    :return: Parser describing optional non-interactive defaults.
    """
    parser = argparse.ArgumentParser(
        prog="Grade Checker create-workspace",
        description="Interactively create an empty grading workspace.",
    )
    parser.add_argument(
        "filepath_arg", nargs="?",
        help="Path relative to each report directory; prompts if omitted",
    )
    parser.add_argument(
        "--output",
        help="Workspace directory to use instead of prompting",
    )
    parser.add_argument(
        "--milestone",
        help="Milestone configuration name to use instead of prompting",
    )
    parser.add_argument(
        "--identifier-file", "--student-identifier-file",
        dest="identifier_file",
        help="Student identifier CSV to record without copying",
    )
    return parser


def _print_workspace_result(workspace: Workspace) -> None:
    """Print the paths created by workspace initialization.

    :param workspace: Initialized grading workspace to summarize.
    """
    print(f"{_colorize('Created grading workspace:', 'green')} {workspace.root}")
    print(
        f"{_colorize('Workspace configuration:', 'cyan')} "
        f"{workspace.configuration_path}"
    )
    if workspace.milestone:
        print(f"{_colorize('Milestone:', 'cyan')} {workspace.milestone}")


def _interactive_workspace_path(workspace_name: str) -> Path:
    """Build a safe workspace path below the application workspace collection.

    :param workspace_name: User-provided name for the new grading workspace.
    :return: Path below ``grading-workspaces`` in the current directory.
    :raises ValueError: If the name is empty, absolute, or escapes the
        workspace collection.
    """
    name = Path(workspace_name)
    if not workspace_name or name.is_absolute() or ".." in name.parts:
        raise ValueError("Workspace name must be a relative directory name.")
    return Path.cwd() / "grading-workspaces" / name


def create_workspace(arguments: Sequence[str]) -> int:
    """Interactively initialize an empty grading workspace.

    :param arguments: Command-line arguments following ``create-workspace``.
    :return: Zero after the workspace is initialized.
    :raises FileExistsError: If the selected directory already has a workspace
        configuration.
    """
    parser = _create_workspace_parser()
    args = parser.parse_args(list(arguments))
    interactive = not args.output or not args.identifier_file or not args.milestone
    if args.output:
        output = Path(args.output)
    else:
        workspace_name = input("Workspace name [grading-workspace]: ").strip()
        output = _interactive_workspace_path(workspace_name or "grading-workspace")
    identifier_file = (
        _clean_entered_value(args.identifier_file)
        if args.identifier_file
        else _select_identifier_file_interactively()
    )
    milestone = args.milestone or input(
        "Milestone configuration (optional): "
    ).strip() or None
    configuration_path = None
    if milestone:
        config.load_config(milestone)
        configuration_path = (
            Path(config.__file__).resolve().parent
            / "milestones"
            / f"_{milestone}.json"
        )
    if identifier_file:
        print(
            f"Student identifier file '{Path(identifier_file).expanduser()}' "
            f"will be recorded in '{output / 'workspace.json'}'; "
            "the source file will not be copied."
        )
    workspace = initialize_workspace(
        output,
        milestone=milestone,
        configuration_path=configuration_path,
        identifier_file=identifier_file,
    )
    _print_workspace_result(workspace)
    if interactive:
        command = [
            _python_executable(), "main.py", "create-workspace", "--output", str(output)
        ]
        _append_option(command, "--milestone", milestone)
        _append_option(command, "--identifier-file", identifier_file)
        _print_equivalent_command(command)
    return 0


def _import_submissions_parser(
    command_name: str = "import-student-canvas-submissions",
    add_help: bool = True,
) -> argparse.ArgumentParser:
    """Build the parser for importing submissions into a workspace.

    :param command_name: Command path shown in parser help and error messages.
    :param add_help: Whether the parser should add its own help option when it
        is used as a parent parser.
    :return: Parser describing the submission-import options.
    """
    parser = argparse.ArgumentParser(
        prog=f"Grade Checker {command_name}",
        description="Import student-canvas-submissions into a grading workspace.",
        add_help=add_help,
    )
    parser.add_argument("--workspace", help="Initialized grading workspace directory")
    parser.add_argument(
        "--student-canvas-submissions", "--archive",
        dest="student_canvas_submissions",
        help="Student-canvas-submissions ZIP exported from Canvas",
    )
    parser.add_argument(
        "--required-file",
        action="append",
        dest="required_files",
        help="Required student filename; may be repeated",
    )
    parser.add_argument(
        "--cmake-file",
        dest="cmake_file",
        help=(
            "Legacy CMake filename hint; does not make the file required. "
            "Required files come from the milestone configuration or --required-file."
        ),
    )
    parser.add_argument(
        "--optional-file",
        action="append",
        dest="optional_files",
        default=None,
        help="Optional file allowed in submitted ZIPs; may be repeated",
    )
    parser.add_argument(
        "--submission",
        action="append",
        dest="submissions",
        help="Submission name or identifier to import; may be repeated",
    )
    parser.add_argument(
        "--existing",
        choices=("cancel", "override", "new"),
        dest="existing_policy",
        help=(
            "Action when imported submissions already exist: cancel, "
            "override, or add only new submissions"
        ),
    )
    return parser


def _print_import_result(result: ImportResult) -> None:
    """Print a human-readable summary of an import operation.

    :param result: Import result to summarize.
    """
    print(
        f"{_colorize('Imported submissions:', 'green')} "
        f"{len(result.submissions)}"
    )
    if result.raw_archive:
        print(
            f"{_colorize('Student-canvas-submissions:', 'cyan')} "
            f"{result.raw_archive}"
        )
    if result.summary:
        print(f"{_colorize('Import summary:', 'cyan')} {result.summary}")
    if result.skipped_submissions:
        print(
            f"{_colorize('Existing submissions skipped:', 'yellow')} "
            f"{', '.join(result.skipped_submissions)}"
        )
    names = load_submission_names(result.summary.parent) if result.summary else {}
    for submission in result.submissions:
        print(
            f"  {_colorize(format_submission_label(submission.identifier, names), 'green')}: "
            f"{submission.workspace}"
        )
        for warning in submission.warnings:
            print(f"    {_colorize('warning:', 'yellow')} {warning}")
    for warning in result.warnings:
        if not any(warning.endswith(item) for submission in result.submissions for item in submission.warnings):
            print(f"{_colorize('warning:', 'yellow')} {warning}")


def _print_import_command(
    workspace: str,
    student_canvas_submissions: str,
    required_files: list[str],
    optional_files: list[str],
    submissions: list[str] | None = None,
    command_path: Sequence[str] = ("import-student-canvas-submissions",),
    existing_policy: str | None = None,
    cmake_file: str | None = None,
) -> None:
    """Print a shell command equivalent to the completed import prompts.

    :param workspace: Selected or entered workspace directory.
    :param student_canvas_submissions: Student-canvas-submissions ZIP path.
    :param required_files: Required student filenames accepted during import.
    :param optional_files: Optional filenames accepted during import.
    :param cmake_file: Optional legacy CMake filename argument to preserve in
        the equivalent command; it does not add a required file.
    :param submissions: Optional source names or identifiers selected for import.
    :param command_path: CLI tokens identifying the import workflow.
    :param existing_policy: Explicit action selected for existing submissions.
    """
    command = [
        _python_executable(),
        "main.py",
        *command_path,
        "--workspace",
        workspace,
        "--student-canvas-submissions",
        student_canvas_submissions,
    ]
    for required_file in required_files:
        command.extend(("--required-file", required_file))
    _append_option(command, "--cmake-file", cmake_file)
    for optional_file in optional_files:
        command.extend(("--optional-file", optional_file))
    for submission in submissions or []:
        command.extend(("--submission", submission))
    _append_option(command, "--existing", existing_policy)
    _print_equivalent_command(command)


def _existing_workspaces() -> list[Path]:
    """Find initialized workspaces in the default workspace collection.

    :return: Existing directories containing a ``workspace.json`` file.
    """
    workspace_root = Path.cwd() / "grading-workspaces"
    if not workspace_root.is_dir():
        return []
    return sorted(
        path for path in workspace_root.iterdir()
        if path.is_dir() and (path / "workspace.json").is_file()
    )


def _clean_entered_value(value: str) -> str:
    """Normalize a value pasted into a prompt or dragged from a file browser.

    :param value: Raw text entered by the user.
    :return: Trimmed text with one matching pair of surrounding quotes removed.
    """
    cleaned = value.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in "'\"":
        return cleaned[1:-1]
    return cleaned


def _custom_workspace_path() -> str:
    """Prompt for a manually supplied path with editing and completion.

    :return: The entered workspace path with surrounding whitespace removed.
    :raises EOFError: If interactive input ends before the path is entered.
    """
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return _clean_entered_value(input("Custom workspace directory: "))
    try:
        import questionary
    except ImportError:
        return input("Custom workspace directory: ").strip()

    answer = questionary.path("Workspace directory:").ask()
    if answer is None:
        raise ValueError("Workspace path prompt was cancelled.")
    return _clean_entered_value(answer)


def _existing_identifier_files() -> list[Path]:
    """Find candidate student identifier files in the default collection.

    :return: Sorted CSV files directly inside ``grading-workspaces``.
    """
    workspace_root = Path.cwd() / "grading-workspaces"
    if not workspace_root.is_dir():
        return []
    return sorted(
        (
            path for path in workspace_root.iterdir()
            if path.is_file() and path.suffix.lower() == ".csv"
        ),
        key=lambda path: (
            path.name != SUBMISSION_NAMES_FILENAME,
            path.name.casefold(),
        ),
    )


def _custom_identifier_file() -> str | None:
    """Prompt for an optional student identifier mapping file.

    :return: Entered file path, or ``None`` when no file is selected.
    :raises ValueError: If the interactive prompt is cancelled.
    """
    prompt = "Student identifier CSV (optional): "
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        answer = _clean_entered_value(input(prompt))
        return answer or None
    try:
        import questionary
    except ImportError:
        answer = _clean_entered_value(input(prompt))
        return answer or None
    answer = questionary.path(prompt).ask()
    if answer is None:
        raise ValueError("Student identifier file prompt was cancelled.")
    answer = _clean_entered_value(answer)
    return answer or None


def _select_identifier_file_interactively() -> str | None:
    """Choose an optional identifier file for a new workspace.

    Existing CSV files in the default workspace collection are presented in a
    keyboard-navigable list when the command runs in a terminal. Users may
    enter a different path or continue without a mapping file.

    :return: Selected file path, or ``None`` when no mapping is desired.
    :raises ValueError: If the selection is cancelled or invalid.
    """
    candidates = _existing_identifier_files()
    custom_label = "Enter a different identifier file"
    none_label = "Do not use an identifier file"
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        if candidates:
            print("Select a student identifier file (optional):")
            for index, candidate in enumerate(candidates, start=1):
                print(f"  {index}. {candidate}")
            print(f"  {len(candidates) + 1}. {custom_label}")
            print(f"  {len(candidates) + 2}. {none_label}")
            selection = input("Identifier file number [1]: ").strip()
            if not selection:
                return str(candidates[0])
            try:
                selected_index = int(selection) - 1
            except ValueError as error:
                raise ValueError("Identifier file selection must be a number.") from error
            if 0 <= selected_index < len(candidates):
                return str(candidates[selected_index])
            if selected_index == len(candidates):
                return _custom_identifier_file()
            if selected_index == len(candidates) + 1:
                return None
            raise ValueError("Identifier file selection is out of range.")
        return _custom_identifier_file()

    try:
        import questionary
    except ImportError:
        return _select_identifier_file_numbered(candidates)

    choices = [str(candidate) for candidate in candidates]
    choices.extend((custom_label, none_label))
    selected = questionary.select(
        "Select a student identifier file (optional):",
        choices=choices,
        default=(str(candidates[0]) if candidates else none_label),
    ).ask()
    if selected is None:
        raise ValueError("Student identifier file selection was cancelled.")
    if selected == custom_label:
        return _custom_identifier_file()
    if selected == none_label:
        return None
    return selected


def _select_identifier_file_numbered(candidates: list[Path]) -> str | None:
    """Select an identifier file using a non-interactive fallback prompt.

    :param candidates: Existing CSV files offered from the default collection.
    :return: Selected file path, or ``None`` when no file is selected.
    :raises ValueError: If the selection is not a valid option.
    """
    if not candidates:
        return _custom_identifier_file()
    print("Select a student identifier file (optional):")
    for index, candidate in enumerate(candidates, start=1):
        print(f"  {index}. {candidate}")
    print(f"  {len(candidates) + 1}. Enter a different identifier file")
    print(f"  {len(candidates) + 2}. Do not use an identifier file")
    selection = input("Identifier file number [1]: ").strip()
    if not selection:
        return str(candidates[0])
    try:
        selected_index = int(selection) - 1
    except ValueError as error:
        raise ValueError("Identifier file selection must be a number.") from error
    if 0 <= selected_index < len(candidates):
        return str(candidates[selected_index])
    if selected_index == len(candidates):
        return _custom_identifier_file()
    if selected_index == len(candidates) + 1:
        return None
    raise ValueError("Identifier file selection is out of range.")


def _select_workspace_numbered(options: list[Path | str]) -> str:
    """Select a workspace using a numbered prompt.

    :param options: Existing workspace paths followed by the custom-path option.
    :return: Selected or manually entered workspace directory.
    :raises ValueError: If the entered selection is not valid.
    """
    _print_workspace_selection_help()
    for index, option in enumerate(options, start=1):
        label = _workspace_selection_label(option) if isinstance(option, Path) else option
        print(f"  {index}. {label}")
    selection = input("Workspace number: ").strip()
    try:
        selected_index = int(selection) - 1
    except ValueError as error:
        raise ValueError("Workspace selection must be a number.") from error
    if selected_index < 0 or selected_index >= len(options):
        raise ValueError("Workspace selection is out of range.")
    selected = options[selected_index]
    return _custom_workspace_path() if isinstance(selected, str) else str(selected)


def _select_workspace_interactively() -> str:
    """Select an existing workspace with keyboard navigation or enter a path.

    :return: Selected or manually entered workspace directory.
    :raises EOFError: If interactive input ends before a selection is made.
    """
    choices = _existing_workspaces()
    custom_label = "Enter a custom workspace path"
    options = [*choices, custom_label]
    if not options:
        return _custom_workspace_path()

    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return _select_workspace_numbered(options)

    try:
        import questionary
    except ImportError:
        return _select_workspace_numbered(options)

    selected = questionary.select(
        _workspace_selection_prompt(),
        choices=[
            questionary.Choice(
                _workspace_selection_label(option), value=str(option)
            )
            for option in choices
        ] + [questionary.Choice(custom_label, value=custom_label)],
    ).ask()
    if selected == custom_label:
        return _custom_workspace_path()
    if selected is None:
        raise ValueError("Workspace selection was cancelled.")
    return selected


def _workspace_selection_label(path: Path) -> str:
    """Render a workspace choice relative to the current directory.

    :param path: Workspace path to show in a selection prompt.
    :return: A compact relative path wrapped in workspace-display brackets.
    """
    relative = Path(os.path.relpath(path, Path.cwd())).as_posix()
    return f"<{relative}>"


def _workspace_selection_prompt() -> str:
    """Describe the workspace selector's path display and workspace alias.

    :return: Prompt text explaining relative choices and the workspace alias.
    """
    return (
        "Select a workspace "
        "(choices are relative to the current directory; "
        "<workspace-path>/ refers to the selected workspace root):"
    )


def _print_workspace_selection_help() -> None:
    """Print path-display guidance for the numbered workspace selector.

    The guidance keeps the numbered fallback consistent with the interactive
    selector and makes the workspace alias visible before a choice is made.
    """
    print(_workspace_selection_prompt())


def _select_overlay_workspaces_interactively(primary_workspace: str | Path) -> list[str]:
    """Collect optional workspaces that should overlay a primary workspace.

    :param primary_workspace: Workspace whose submissions have the lowest
        precedence in the combined analysis.
    :return: Entered overlay workspace paths in precedence order.
    :raises ValueError: If a path is empty, duplicated, or names the primary
        workspace.
    """
    primary = Path(primary_workspace).expanduser().resolve()
    choices = [
        path for path in _existing_workspaces()
        if path.expanduser().resolve() != primary
    ]
    custom_label = "Enter a custom overlay workspace path"
    selected: list[str] = []
    if choices and sys.stdin.isatty() and sys.stdout.isatty():
        try:
            import questionary
        except ImportError:
            questionary = None
        if questionary is not None:
            selected_values = questionary.checkbox(
                "Select overlay workspaces (space toggles; listed order sets precedence):",
                choices=[
                    *[questionary.Choice(str(path), value=str(path)) for path in choices],
                    questionary.Choice(custom_label, value=custom_label),
                ],
            ).ask()
            if selected_values is None:
                raise ValueError("Overlay workspace selection was cancelled.")
            selected = [str(value) for value in selected_values]
        else:
            selected = _select_overlay_workspaces_numbered(choices, custom_label)
    elif choices:
        selected = _select_overlay_workspaces_numbered(choices, custom_label)
    else:
        custom_value = _custom_overlay_workspace_path()
        return [custom_value] if custom_value else []

    if custom_label in selected:
        selected.remove(custom_label)
        custom_value = _custom_overlay_workspace_path()
        if custom_value:
            selected.append(custom_value)
    return _validate_overlay_workspace_values(selected, primary)


def _select_overlay_workspaces_numbered(
    choices: list[Path], custom_label: str
) -> list[str]:
    """Select overlay workspaces using a numbered multi-selection fallback.

    :param choices: Existing workspace paths that can be selected.
    :param custom_label: Label representing the custom-path option.
    :return: Selected workspace values in precedence order.
    :raises ValueError: If the entered selection is invalid.
    """
    print("Select overlay workspaces (comma-separated numbers; listed order sets precedence):")
    for index, choice in enumerate([*choices, custom_label], start=1):
        print(f"  {index}. {choice}")
    entered = input("Overlay workspace numbers (blank for none): ").strip()
    if not entered:
        return []
    try:
        indices = [int(value.strip()) - 1 for value in entered.split(",")]
    except ValueError as error:
        raise ValueError("Overlay workspace selections must be numbers.") from error
    options = [*choices, custom_label]
    if any(index < 0 or index >= len(options) for index in indices):
        raise ValueError("Overlay workspace selection is out of range.")
    return list(dict.fromkeys(str(options[index]) for index in indices))


def _custom_overlay_workspace_path() -> str | None:
    """Ask for an optional custom overlay workspace path.

    :return: A cleaned custom path, or ``None`` when no path is entered.
    :raises ValueError: If the custom-path prompt is cancelled.
    """
    try:
        import questionary
    except ImportError:
        questionary = None
    if questionary is not None and sys.stdin.isatty() and sys.stdout.isatty():
        value = questionary.path("Custom overlay workspace path:").ask()
        if value is None:
            raise ValueError("Custom overlay workspace prompt was cancelled.")
    else:
        value = input("Custom overlay workspace path (blank for none): ").strip()
    cleaned = _clean_entered_value(value)
    return cleaned or None


def _validate_overlay_workspace_values(
    values: list[str], primary: Path
) -> list[str]:
    """Validate and de-duplicate selected overlay workspace paths.

    :param values: Selected workspace paths in precedence order.
    :param primary: Resolved primary workspace path.
    :return: Cleaned overlay paths in their original order.
    :raises ValueError: If a path is duplicated or names the primary workspace.
    """
    overlays: list[str] = []
    seen: set[Path] = set()
    for value in values:
        cleaned = _clean_entered_value(value)
        if not cleaned:
            continue
        path = Path(cleaned).expanduser()
        resolved = path.resolve()
        if resolved == primary:
            raise ValueError("The primary workspace cannot also be an overlay.")
        if resolved in seen:
            raise ValueError(f"Overlay workspace '{path}' was selected more than once.")
        seen.add(resolved)
        overlays.append(cleaned)
    return overlays


def _validate_workspace_for_analysis(workspace: str | Path) -> tuple[Path, Path]:
    """Validate a workspace and return its root and normalized submissions path.

    :param workspace: Workspace directory to validate.
    :return: The expanded workspace root and its ``students`` directory.
    :raises FileNotFoundError: If the workspace or students directory is absent.
    """
    root = Path(workspace).expanduser()
    if not (root / "workspace.json").is_file():
        raise FileNotFoundError(
            f"Workspace '{root}' is not initialized; run create-workspace first."
        )
    students_root = root / "students"
    if not students_root.is_dir():
        raise FileNotFoundError(
            f"Workspace students directory '{students_root}' was not found."
        )
    return root, students_root


def _existing_submissions(workspace: str | Path) -> list[str]:
    """Find normalized submission identifiers in a grading workspace.

    :param workspace: Initialized grading workspace to inspect.
    :return: Sorted submission directory names containing submission metadata.
    """
    students_root = Path(workspace).expanduser() / "students"
    if not students_root.is_dir():
        return []
    return sorted(
        path.name
        for path in students_root.iterdir()
        if path.is_dir() and (path / "submission_metadata.json").is_file()
    )


def _select_submission_interactively(workspace: str | Path) -> list[str] | None:
    """Choose all submissions or several submissions for an interactive report.

    :param workspace: Initialized grading workspace containing submissions.
    :return: Selected identifiers, or ``None`` to report all submissions.
    :raises ValueError: If the selection is cancelled or invalid.
    """
    submissions = _existing_submissions(workspace)
    if not submissions:
        return None
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        selection = input("Grade all submissions? [Y/n]: ").strip().lower()
        if not selection or selection in {"y", "yes"}:
            return None
        return _select_submission_numbers(submissions, workspace)
    else:
        try:
            import questionary
        except ImportError:
            selection = input("Grade all submissions? [Y/n]: ").strip().lower()
            if not selection or selection in {"y", "yes"}:
                return None
            return _select_submission_numbers(submissions, workspace)
        grade_all = questionary.confirm(
            "Grade all submissions?", default=True
        ).ask()
        if grade_all is None:
            raise ValueError("Submission selection was cancelled.")
        if grade_all:
            return None
        selected = questionary.checkbox(
            "Select submissions to grade:",
            choices=[
                questionary.Choice(
                    format_submission_label(item, load_submission_names(workspace)),
                    value=item,
                )
                for item in submissions
            ],
        ).ask()
        if selected is None:
            raise ValueError("Submission selection was cancelled.")
        if not selected:
            raise ValueError("Select at least one submission.")
        return selected


def _select_submission_numbers(
    submissions: list[str], workspace: str | Path
) -> list[str]:
    """Select one or more submissions using comma-separated list numbers.

    :param submissions: Available normalized submission identifiers.
    :param workspace: Grading workspace containing the mapping CSV.
    :return: Selected submission identifiers.
    :raises ValueError: If the selection is invalid.
    """
    print("Select submissions (comma-separated numbers):")
    names = load_submission_names(workspace)
    for index, submission in enumerate(submissions, start=1):
        print(f"  {index}. {format_submission_label(submission, names)}")
    selection = input("Submission numbers: ").strip()
    if not selection:
        raise ValueError("Select at least one submission.")
    try:
        selected_indices = [int(value.strip()) - 1 for value in selection.split(",")]
    except ValueError as error:
        raise ValueError("Submission selections must be numbers separated by commas.") from error
    if any(index < 0 or index >= len(submissions) for index in selected_indices):
        raise ValueError("Submission selection is out of range.")
    return list(dict.fromkeys(submissions[index] for index in selected_indices))


def _rubric_parser(command_name: str, description: str) -> argparse.ArgumentParser:
    """Build the shared parser for commands that consume a workspace rubric.

    :param command_name: Subcommand name shown in argparse help output.
    :param description: Human-readable description of the operation.
    :return: Parser containing workspace, rubric, and submission options.
    """
    parser = argparse.ArgumentParser(
        prog=f"Grade Checker {command_name}",
        description=description,
    )
    parser.add_argument(
        "--workspace",
        help="Initialized grading workspace directory; prompts if omitted",
    )
    parser.add_argument(
        "--rubric",
        help="Authoritative rubric file; defaults to references/rubric.txt",
    )
    parser.add_argument(
        "--submission",
        action="append",
        help="Process one or more normalized submission identifiers; repeat the option",
    )
    return parser


def _checklist_parser() -> argparse.ArgumentParser:
    """Build the parser for per-submission rubric checklist generation.

    :return: Parser describing checklist generation options.
    """
    parser = _rubric_parser(
        "generate-rubric-checklists",
        "Generate editable Markdown rubric checklists for submissions.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Compatibility alias for --existing override",
    )
    notes_group = parser.add_mutually_exclusive_group()
    notes_group.add_argument(
        "--create-notes",
        dest="create_notes",
        action="store_true",
        default=None,
        help="Create or replace per-submission notes.txt files",
    )
    notes_group.add_argument(
        "--no-create-notes",
        dest="create_notes",
        action="store_false",
        help="Do not create or modify per-submission notes.txt files",
    )
    parser.add_argument(
        "--existing",
        choices=("cancel", "override", "new"),
        dest="existing_policy",
        help=(
            "Action when generated checklist or notes files exist: cancel, "
            "override, or create only missing files"
        ),
    )
    return parser


def _comments_parser() -> argparse.ArgumentParser:
    """Build the parser for compiling completed rubric comments.

    :return: Parser describing comment compilation options.
    """
    parser = _rubric_parser(
        "generate-comments",
        "Generate per-student comments and a cumulative Markdown summary.",
    )
    parser.add_argument(
        "--allow-incomplete",
        action="store_true",
        help="Compile checklists without a checked completion marker",
    )
    parser.add_argument(
        "--allow-stale-rubric",
        action="store_true",
        help="Compile checklists made from a different rubric digest",
    )
    return parser


def _select_rubric_interactively(workspace: str | Path) -> str:
    """Select an authoritative rubric file for a workspace.

    :param workspace: Workspace containing candidate rubric files.
    :return: Selected rubric path.
    :raises ValueError: If the selection is cancelled or invalid.
    :raises FileNotFoundError: If no rubric file can be selected.
    """
    root = Path(workspace).expanduser()
    candidates = sorted(
        path for path in (root / "references").glob("rubric*")
        if path.is_file() and path.suffix.lower() in {".txt", ".md"}
    )
    custom_label = "Enter a custom rubric path"
    options = [*candidates, custom_label]
    if not candidates and not sys.stdin.isatty():
        raise FileNotFoundError(
            f"No rubric file was found under '{root / 'references'}'; provide --rubric."
        )
    if sys.stdin.isatty() and sys.stdout.isatty():
        try:
            import questionary
        except ImportError:
            questionary = None
        if questionary is not None:
            selected = questionary.select(
                "Select the authoritative rubric:",
                choices=[str(path) for path in candidates] + [custom_label],
            ).ask()
            if selected is None:
                raise ValueError("Rubric selection was cancelled.")
            if selected == custom_label:
                return _custom_rubric_path()
            return selected
    print("Select the authoritative rubric:")
    for index, option in enumerate(options, start=1):
        print(f"  {index}. {option}")
    selection = input("Rubric number [1]: ").strip() or "1"
    try:
        selected_index = int(selection) - 1
    except ValueError as error:
        raise ValueError("Rubric selection must be a number.") from error
    if selected_index == len(candidates):
        return _custom_rubric_path()
    if 0 <= selected_index < len(candidates):
        return str(candidates[selected_index])
    raise ValueError("Rubric selection is out of range.")


def _custom_rubric_path() -> str:
    """Ask for a rubric path when the workspace candidates are insufficient.

    :return: Entered rubric path.
    :raises ValueError: If the prompt is cancelled or empty.
    """
    try:
        import questionary
    except ImportError:
        questionary = None
    if questionary is not None and sys.stdin.isatty() and sys.stdout.isatty():
        value = questionary.path("Authoritative rubric path:").ask()
        if value is None:
            raise ValueError("Rubric path selection was cancelled.")
    else:
        value = input("Authoritative rubric path: ").strip()
    cleaned = _clean_entered_value(value)
    if not cleaned:
        raise ValueError("An authoritative rubric path is required.")
    return cleaned


def _resolve_rubric_path(
    workspace: str | Path, supplied_path: str | None
) -> Path:
    """Resolve and validate the authoritative rubric path.

    :param workspace: Workspace used for a workspace-relative rubric path.
    :param supplied_path: Explicit rubric path, or ``None`` for discovery.
    :return: Absolute rubric path.
    :raises FileNotFoundError: If the selected or discovered rubric is absent.
    """
    root = Path(workspace).expanduser()
    if supplied_path:
        candidate = Path(supplied_path).expanduser()
        if not candidate.is_absolute() and not candidate.is_file():
            workspace_candidate = root / candidate
            if workspace_candidate.is_file():
                candidate = workspace_candidate
        if not candidate.is_file():
            raise FileNotFoundError(f"Rubric file '{candidate}' was not found.")
        return candidate.resolve()
    for candidate in (root / "references" / "rubric.txt", root / "references" / "rubric.md"):
        if candidate.is_file():
            return candidate.resolve()
    raise FileNotFoundError(
        f"No rubric file was found under '{root / 'references'}'; provide --rubric."
    )


def _resolve_selected_submissions(
    workspace: Path,
    supplied: Sequence[str] | None,
    interactive: bool,
) -> list[str]:
    """Resolve requested submission identifiers and validate their directories.

    :param workspace: Initialized workspace containing student directories.
    :param supplied: Explicit identifiers from repeated ``--submission`` flags.
    :param interactive: Whether omitted selections should be prompted for.
    :return: Unique submission identifiers in processing order.
    :raises ValueError: If a requested identifier is unavailable.
    """
    available = _existing_submissions(workspace)
    selected_values = (
        list(supplied)
        if supplied
        else _select_submission_interactively(workspace)
        if interactive
        else available
    )
    selected = available if selected_values is None else selected_values
    if not selected:
        raise ValueError(f"No submissions were found in '{workspace / 'students'}'.")
    unknown = [identifier for identifier in selected if identifier not in available]
    if unknown:
        raise ValueError(
            "Unknown submission(s): " + ", ".join(unknown) + "."
        )
    return list(dict.fromkeys(selected))


def _rubric_digest(text: str) -> str:
    """Calculate the stable content digest recorded in generated checklists.

    :param text: Authoritative rubric source text.
    :return: Lowercase SHA-256 digest of the exact source text.
    """
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _comments_run_time(run: RunRecord) -> str:
    """Format a comment-generation run's recorded start time for Markdown.

    :param run: Active run record containing an ISO-8601 ``started_at`` value.
    :return: Local timestamp with the recorded timezone name.
    :raises ValueError: If the run does not expose a valid start timestamp.
    """
    started_at = run.manifest.get("started_at")
    if not isinstance(started_at, str):
        raise ValueError("Comment-generation run has no valid start timestamp.")
    from datetime import datetime

    local_now = datetime.fromisoformat(started_at)
    return f"{local_now.strftime('%Y-%m-%d %H:%M:%S')} ({local_now.tzname() or 'local'})"


def _load_automated_findings(student_root: Path) -> list[AutomatedFinding]:
    """Load normalized automated rubric findings for one submission.

    :param student_root: Student directory containing the findings artifact.
    :return: Valid findings, or an empty list when reporting has not run.
    :raises ValueError: If the findings artifact is malformed.
    """
    path = student_root / "automated-findings.json"
    if not path.is_file():
        return []
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, list):
        raise ValueError(f"Automated findings in '{path}' must be a list.")
    findings: list[AutomatedFinding] = []
    for item in value:
        if not isinstance(item, dict) or not all(
            isinstance(item.get(key), str) for key in ("id", "source", "check", "status")
        ):
            raise ValueError(f"Automated finding in '{path}' is malformed.")
        values = item.get("values", {})
        evidence = item.get("evidence", [])
        if not isinstance(values, dict) or not isinstance(evidence, list):
            raise ValueError(f"Automated finding in '{path}' has invalid values or evidence.")
        findings.append({
            "id": str(item["id"]),
            "source": str(item["source"]),
            "check": str(item["check"]),
            "status": str(item["status"]),
            "values": {str(key): str(value) for key, value in values.items()},
            "evidence": [str(value) for value in evidence],
        })
    return findings


def _write_generated_file(path: Path, content: str) -> None:
    """Create a generated text file and its parent directories.

    :param path: Destination file to write.
    :param content: Complete UTF-8 text for the file.
    :raises OSError: If the destination cannot be created or written.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _ensure_student_notes_file(
    student_root: Path,
    checklist_path: Path,
) -> Path:
    """Create a per-student notes file without discarding existing notes.

    :param student_root: Directory containing one normalized student submission.
    :param checklist_path: Checklist that may contain legacy overall notes.
    :return: Path to the student's plain-text notes file.
    :raises OSError: If the notes file cannot be read or written.
    :raises ValueError: If a legacy checklist contains malformed rubric fields.
    """
    notes_path = student_root / "notes.txt"
    if notes_path.is_file():
        return notes_path

    legacy_notes = ""
    if checklist_path.is_file():
        legacy_notes = parse_completed_checklist(
            checklist_path.read_text(encoding="utf-8")
        ).overall_notes
    content = f"{legacy_notes.rstrip()}\n" if legacy_notes else ""
    _write_generated_file(notes_path, content)
    return notes_path


def _print_rubric_checklist_command(
    workspace: str,
    rubric: Path,
    submissions: Sequence[str] | None,
    overwrite: bool,
    create_notes: bool,
    existing_policy: str | None,
) -> None:
    """Print the CLI equivalent for checklist generation.

    :param workspace: Workspace selected during interactive execution.
    :param rubric: Authoritative rubric path selected during execution.
    :param submissions: Explicit submissions selected, or ``None`` for all.
    :param overwrite: Whether existing checklists were replaced.
    :param create_notes: Whether per-submission notes files were requested.
    :param existing_policy: Action selected for existing generated files.
    """
    command = [
        _python_executable(), "main.py", "generate-rubric-checklists",
        "--workspace", workspace, "--rubric", str(rubric),
    ]
    _append_repeated_options(command, "--submission", submissions or ())
    if overwrite:
        command.append("--overwrite")
    if create_notes:
        command.append("--create-notes")
    _append_option(command, "--existing", existing_policy)
    _print_equivalent_command(command)


def _select_create_notes_interactively() -> bool:
    """Ask whether checklist generation should create per-submission notes.

    :return: ``True`` when missing ``notes.txt`` files should be generated.
    :raises ValueError: If the interactive choice is cancelled or invalid.
    """
    try:
        import questionary
    except ImportError:
        questionary = None
    if questionary is not None and sys.stdin.isatty() and sys.stdout.isatty():
        selected = questionary.confirm(
            "Create notes.txt files for submissions?", default=False
        ).ask()
        if selected is None:
            raise ValueError("Notes-file selection was cancelled.")
        return bool(selected)
    selection = input("Create notes.txt files? [y/N]: ").strip().lower()
    if not selection or selection in {"n", "no"}:
        return False
    if selection in {"y", "yes"}:
        return True
    raise ValueError("Notes-file selection must be yes or no.")


def _confirm_incomplete_checklists_interactively(
    identifiers: Sequence[str],
) -> bool:
    """Ask whether incomplete checklists should be included in compilation.

    :param identifiers: Submission identifiers whose checklists are incomplete.
    :return: ``True`` when compilation should continue with those checklists.
    :raises ValueError: If the interactive choice is cancelled or invalid.
    """
    print(_colorize("Incomplete rubric checklists were found:", "yellow"))
    for identifier in identifiers:
        print(f"  {_colorize(identifier, 'cyan')}")
    prompt = "Compile comments with incomplete checklists?"
    try:
        import questionary
    except ImportError:
        questionary = None
    if questionary is not None and sys.stdin.isatty() and sys.stdout.isatty():
        selected = questionary.confirm(prompt, default=False).ask()
        if selected is None:
            raise ValueError("Incomplete-checklist selection was cancelled.")
        return bool(selected)
    selection = input(f"{prompt} [y/N]: ").strip().lower()
    if not selection or selection in {"n", "no"}:
        return False
    if selection in {"y", "yes"}:
        return True
    raise ValueError("Incomplete-checklist selection must be yes or no.")


def _print_rubric_file_conflicts(
    workspace: Path,
    conflicts: Mapping[str, Sequence[Path]],
) -> None:
    """Explain existing generated files affected by checklist generation.

    :param workspace: Workspace containing the student directories.
    :param conflicts: Student identifiers mapped to existing generated files.
    """
    print(_colorize("Existing rubric files were found.", "yellow"))
    print(
        "Cancel changes nothing. Override replaces the listed files. "
        "Create only missing files preserves them."
    )
    for identifier, paths in conflicts.items():
        print(f"  {_colorize(f'Submission {identifier}:', 'cyan')}")
        for path in paths:
            print(f"    {_display_workspace_path(workspace, path)}")


def _select_existing_rubric_policy(
    workspace: Path,
    conflicts: Mapping[str, Sequence[Path]],
) -> str:
    """Choose how interactive checklist generation handles existing files.

    :param workspace: Workspace containing the student directories.
    :param conflicts: Student identifiers mapped to existing generated files.
    :return: ``cancel``, ``override``, or ``new``.
    :raises ValueError: If the selection is cancelled or invalid.
    """
    _print_rubric_file_conflicts(workspace, conflicts)
    choices = (
        ("Cancel generation (no files changed)", "cancel"),
        ("Override existing rubric files", "override"),
        ("Create only missing rubric files", "new"),
    )
    try:
        import questionary
    except ImportError:
        questionary = None
    if questionary is not None and sys.stdin.isatty() and sys.stdout.isatty():
        selected = questionary.select(
            "How should existing rubric files be handled?",
            choices=[questionary.Choice(label, value=value) for label, value in choices],
        ).ask()
        if selected is None:
            raise ValueError("Existing rubric-file policy selection was cancelled.")
        return str(selected)
    print("Select an existing-rubric-file action:")
    for index, (label, _value) in enumerate(choices, start=1):
        print(f"  {index}. {label}")
    selection = input("Existing-rubric-file action number: ").strip()
    try:
        selected_index = int(selection) - 1
    except ValueError as error:
        raise ValueError("Existing-rubric-file action must be a number.") from error
    if selected_index < 0 or selected_index >= len(choices):
        raise ValueError("Existing-rubric-file action is out of range.")
    return choices[selected_index][1]


def generate_rubric_checklists(arguments: Sequence[str]) -> int:
    """Generate editable Markdown grading records for selected submissions.

    :param arguments: Arguments following ``generate-rubric-checklists``.
    :return: Zero after checklists are generated.
    :raises FileNotFoundError: If the workspace or rubric is unavailable.
    :raises ValueError: If the rubric or submission selection is invalid.
    """
    args = _checklist_parser().parse_args(list(arguments))
    interactive = not args.workspace or not args.rubric
    workspace_value = (
        _clean_entered_value(args.workspace)
        if args.workspace
        else _select_workspace_interactively()
    )
    workspace, _ = _validate_workspace_for_analysis(workspace_value)
    rubric_value = args.rubric or _select_rubric_interactively(workspace)
    rubric_path = _resolve_rubric_path(workspace, rubric_value)
    rubric_text = rubric_path.read_text(encoding="utf-8")
    rubric_digest = _rubric_digest(rubric_text)
    selected = _resolve_selected_submissions(workspace, args.submission, interactive)
    create_notes = args.create_notes
    if create_notes is None:
        create_notes = _select_create_notes_interactively() if interactive else False
    existing_policy = args.existing_policy
    if args.overwrite:
        if existing_policy is not None and existing_policy != "override":
            raise ValueError("--overwrite cannot be combined with a non-override --existing policy.")
        existing_policy = "override"
    conflicts: dict[str, list[Path]] = {}
    for identifier in selected:
        student_root = workspace / "students" / identifier
        existing_files: list[Path] = []
        checklist_path = student_root / "rubric-checklist.md"
        if checklist_path.is_file():
            existing_files.append(checklist_path)
        notes_path = student_root / "notes.txt"
        if create_notes and notes_path.is_file():
            existing_files.append(notes_path)
        if existing_files:
            conflicts[identifier] = existing_files
    if conflicts and existing_policy is None:
        if interactive:
            existing_policy = _select_existing_rubric_policy(workspace, conflicts)
        else:
            _print_rubric_file_conflicts(workspace, conflicts)
            raise ValueError(
                "Existing rubric files require --existing cancel, "
                "--existing override, or --existing new."
            )
    if conflicts and existing_policy == "cancel":
        print("Checklist generation cancelled; no files were changed.")
        return 1
    names = load_submission_names(workspace)
    created: list[Path] = []
    skipped: list[Path] = []
    notes_created: list[Path] = []
    with record_run(workspace, "generate-rubric-checklists", {
        "rubric": str(rubric_path),
        "overwrite": args.overwrite or existing_policy == "override",
        "create_notes": create_notes,
        "existing_policy": existing_policy or "none",
        "selected_submissions": selected,
    }) as run:
        run.record_inputs([
            rubric_path,
            *[
                workspace / "students" / identifier / "submission_metadata.json"
                for identifier in selected
            ],
        ])
        for identifier in selected:
            student_root = workspace / "students" / identifier
            checklist_path = student_root / "rubric-checklist.md"
            notes_path = student_root / "notes.txt"
            if create_notes and (
                not notes_path.is_file() or existing_policy == "override"
            ):
                if notes_path.is_file() and existing_policy == "override":
                    run.archive(notes_path, f"overridden/students/{identifier}/notes.txt")
                    notes_path.write_text("", encoding="utf-8")
                else:
                    notes_path = _ensure_student_notes_file(
                        student_root,
                        checklist_path,
                    )
                notes_created.append(notes_path)
                run.archive(notes_path, f"students/{identifier}/notes.txt")
            elif create_notes and notes_path.is_file():
                skipped.append(notes_path)
            if checklist_path.exists() and existing_policy != "override":
                skipped.append(checklist_path)
                continue
            rubric_target = rubric_path
            try:
                rubric_target = rubric_path.relative_to(workspace.resolve())
                student_target = student_root.resolve().relative_to(workspace.resolve())
                rubric_link = os.path.relpath(rubric_target, student_target)
            except ValueError:
                rubric_link = os.path.relpath(rubric_path, student_root)
            rubric_link = rubric_link.replace(os.sep, "/")
            checklist = render_rubric_checklist(
                rubric_text,
                rubric_link,
                display_submission_name(identifier, names),
                rubric_digest,
                _load_automated_findings(student_root),
                str(rubric_path),
            )
            if checklist_path.is_file() and existing_policy == "override":
                run.archive(
                    checklist_path,
                    f"overridden/students/{identifier}/rubric-checklist.md",
                )
            _write_generated_file(checklist_path, checklist)
            created.append(checklist_path)
            run.archive(
                checklist_path,
                f"students/{identifier}/rubric-checklist.md",
            )
        run.manifest["submissions"] = selected
        run.save()
    print(f"{_colorize('Source rubric:', 'green')} {_display_workspace_path(workspace, rubric_path)}")
    print(f"{_colorize('Checklists created:', 'green')} {len(created)}")
    if notes_created:
        print(f"{_colorize('Notes files created:', 'green')} {len(notes_created)}")
    if skipped:
        print(
            f"{_colorize('Existing rubric files preserved:', 'yellow')} "
            f"{len(skipped)} (use --overwrite to replace them)"
        )
    if interactive:
        _print_rubric_checklist_command(
            str(workspace), rubric_path,
            selected,
            args.overwrite,
            create_notes,
            existing_policy,
        )
    return 0


def _print_comments_command(
    workspace: str,
    rubric: Path,
    submissions: Sequence[str] | None,
    allow_incomplete: bool,
    allow_stale_rubric: bool,
) -> None:
    """Print the CLI equivalent for comment compilation.

    :param workspace: Workspace selected during interactive execution.
    :param rubric: Authoritative rubric path selected during execution.
    :param submissions: Explicit submissions selected, or ``None`` for all.
    :param allow_incomplete: Whether incomplete checklists are permitted.
    :param allow_stale_rubric: Whether stale rubric digests are permitted.
    """
    command = [
        _python_executable(), "main.py", "generate-comments",
        "--workspace", workspace, "--rubric", str(rubric),
    ]
    _append_repeated_options(command, "--submission", submissions or ())
    if allow_incomplete:
        command.append("--allow-incomplete")
    if allow_stale_rubric:
        command.append("--allow-stale-rubric")
    _print_equivalent_command(command)


def generate_comments(arguments: Sequence[str]) -> int:
    """Generate individual student comments and a cumulative summary table.

    :param arguments: Arguments following ``generate-comments``.
    :return: Zero after the individual comments and summary are written.
    :raises FileNotFoundError: If the workspace, rubric, or checklist is absent.
    :raises ValueError: If a checklist is incomplete, stale, or malformed.
    """
    args = _comments_parser().parse_args(list(arguments))
    interactive = not args.workspace or not args.rubric
    workspace_value = (
        _clean_entered_value(args.workspace)
        if args.workspace
        else _select_workspace_interactively()
    )
    workspace, _ = _validate_workspace_for_analysis(workspace_value)
    rubric_value = args.rubric or _select_rubric_interactively(workspace)
    rubric_path = _resolve_rubric_path(workspace, rubric_value)
    rubric_text = rubric_path.read_text(encoding="utf-8")
    expected_digest = _rubric_digest(rubric_text)
    selected = _resolve_selected_submissions(workspace, args.submission, interactive)
    summary_path = workspace / "comments-summary.md"
    legacy_comments_path = workspace / "comments.md"
    state_path = workspace / "comments-state.json"
    names = load_submission_names(workspace)
    checklist_paths: list[Path] = []
    checklists: list[CompletedRubricChecklist] = []
    incomplete_identifiers: list[str] = []
    for identifier in selected:
        checklist_path = workspace / "students" / identifier / "rubric-checklist.md"
        if not checklist_path.is_file():
            raise FileNotFoundError(
                f"Rubric checklist for '{identifier}' was not found at '{checklist_path}'."
            )
        checklist = parse_completed_checklist(
            checklist_path.read_text(encoding="utf-8")
        )
        checklist_paths.append(checklist_path)
        checklists.append(checklist)
        if not checklist.complete:
            incomplete_identifiers.append(identifier)
    if incomplete_identifiers and not args.allow_incomplete:
        if interactive:
            args.allow_incomplete = _confirm_incomplete_checklists_interactively(
                incomplete_identifiers
            )
        if not args.allow_incomplete:
            raise ValueError(
                "Incomplete rubric checklists were found; finish them or use "
                "--allow-incomplete."
            )
    with record_run(workspace, "generate-comments", {
        "rubric": str(rubric_path),
        "summary": str(summary_path),
        "allow_incomplete": args.allow_incomplete,
        "allow_stale_rubric": args.allow_stale_rubric,
        "selected_submissions": selected,
    }) as run:
        input_paths = [rubric_path]
        for checklist_path in checklist_paths:
            input_paths.append(checklist_path)
            notes_path = checklist_path.parent / "notes.txt"
            if notes_path.is_file():
                input_paths.append(notes_path)
            findings_path = checklist_path.parent / "automated-findings.json"
            if findings_path.is_file():
                input_paths.append(findings_path)
        if legacy_comments_path.is_file():
            input_paths.append(legacy_comments_path)
        run.record_inputs(input_paths)
        current_rows: list[CommentSummaryRow] = []
        for identifier, checklist_path, checklist in zip(
            selected, checklist_paths, checklists
        ):
            if checklist.rubric_digest != expected_digest and not args.allow_stale_rubric:
                raise ValueError(
                    f"Checklist '{checklist_path}' was generated from a different rubric; "
                    "regenerate it or use --allow-stale-rubric."
                )
            if not checklist.complete and not args.allow_incomplete:
                raise ValueError(
                    f"Checklist '{checklist_path}' is not marked complete; "
                    "finish it or use --allow-incomplete."
                )
            notes_path = checklist_path.parent / "notes.txt"
            notes_text = (
                notes_path.read_text(encoding="utf-8").strip()
                if notes_path.is_file()
                else None
            )
            comments_path = workspace / "students" / identifier / "comments.md"
            rubric_link = os.path.relpath(
                rubric_path, comments_path.parent
            ).replace(os.sep, "/")
            checklist_link = os.path.relpath(
                checklist_path, comments_path.parent
            ).replace(os.sep, "/")
            automated_findings = _load_automated_findings(checklist_path.parent)
            rubric = parse_rubric(rubric_text)
            if automated_findings:
                rubric = expand_automated_rubric(rubric, automated_findings)
            evaluation = evaluate_rubric(
                rubric, set(checklist.applied_rule_ids)
            )
            compiled = render_compiled_comments(
                rubric_text,
                checklist,
                display_submission_name(identifier, names),
                checklist_link,
                rubric_link,
                notes_text,
                automated_findings,
            )
            _write_generated_file(comments_path, compiled)
            run.archive(comments_path, f"students/{identifier}/comments.md")
            current_rows.append({
                "submission": identifier,
                "display_name": display_submission_name(identifier, names),
                "total_deduction": evaluation.deduction,
                "comment_path": f"students/{identifier}/comments.md",
            })
        state = load_comment_summary_state(state_path)
        cumulative_rows = merge_comment_summary_rows(
            state.get("rows", []), current_rows
        )
        history = state.get("history", [])
        if not isinstance(history, list):
            history = []
        run_time = _comments_run_time(run)
        history.append({
            "path": f"<workspace-path>/{run.summary.relative_to(workspace).as_posix()}",
            "ran_at": run_time,
            "submissions": [row["submission"] for row in current_rows],
        })
        state_path.write_text(
            json.dumps({"rows": cumulative_rows, "history": history}, indent=2)
            + "\n",
            encoding="utf-8",
        )
        write_comment_summary(
            workspace,
            run.summary,
            current_rows,
            run_time,
            title="Comment Generation Run Summary",
            processed_count=len(current_rows),
            total_count=len(current_rows),
            artifact_root=run.directory,
        )
        write_comment_summary(
            workspace,
            summary_path,
            cumulative_rows,
            run_time,
            title="Comments Summary",
            processed_count=len(current_rows),
            total_count=len(cumulative_rows),
            history=history,
        )
        if legacy_comments_path.is_file():
            run.archive(legacy_comments_path, "legacy/comments.md")
            legacy_comments_path.unlink()
        run.manifest["submissions"] = selected
        run.save()
    print(
        f"{_colorize('Generated comments summary:', 'green')} "
        f"{_display_workspace_path(workspace, summary_path)}"
    )
    if interactive:
        _print_comments_command(
            str(workspace), rubric_path,
            selected,
            args.allow_incomplete,
            args.allow_stale_rubric,
        )
    return 0


def _select_import_submissions(
    submissions: list[str], questionary: object | None
) -> list[str] | None:
    """Prompt for the archive submissions that should be imported.

    :param submissions: Source names discovered in the Canvas archive.
    :param questionary: Loaded questionary module, or ``None`` when unavailable.
    :return: Explicitly selected source names, or ``None`` to import all.
    :raises ValueError: If the selection is cancelled or empty.
    """
    if not submissions:
        raise ValueError("The student-canvas-submissions archive contains no submissions.")
    if questionary is not None and sys.stdin.isatty() and sys.stdout.isatty():
        import_all = questionary.confirm(
            "Import all submissions?", default=True
        ).ask()
        if import_all is None:
            raise ValueError("Submission selection was cancelled.")
        if import_all:
            return None
        selected = questionary.checkbox(
            "Select submissions to import:",
            choices=[questionary.Choice(item, value=item) for item in submissions],
        ).ask()
        if selected is None:
            raise ValueError("Submission selection was cancelled.")
        if not selected:
            raise ValueError("Select at least one submission to import.")
        return selected
    import_all = input("Import all submissions? [Y/n]: ").strip().lower()
    if not import_all or import_all in {"y", "yes"}:
        return None
    print("Select submissions to import (comma-separated numbers):")
    for index, submission in enumerate(submissions, start=1):
        print(f"  {index}. {submission}")
    selection = input("Submission numbers: ").strip()
    if not selection:
        raise ValueError("Select at least one submission to import.")
    try:
        selected_indices = [int(value.strip()) - 1 for value in selection.split(",")]
    except ValueError as error:
        raise ValueError("Submission selections must be numbers separated by commas.") from error
    if any(index < 0 or index >= len(submissions) for index in selected_indices):
        raise ValueError("Submission selection is out of range.")
    return list(dict.fromkeys(submissions[index] for index in selected_indices))


def _print_existing_import_conflicts(
    workspace: Path,
    conflicts: Sequence[ExistingImportConflict],
    raw_archive: Path | None,
) -> None:
    """Explain files affected by an existing-import decision.

    :param workspace: Workspace containing the existing import data.
    :param conflicts: Existing student workspaces discovered in the import.
    :param raw_archive: Existing raw archive path, if it would be replaced.
    """
    print(_colorize("Existing import data was found.", "yellow"))
    print(
        "Cancel changes nothing. Override replaces the listed student files "
        "and raw archive. Add only new submissions skips existing students "
        "and preserves the raw archive under a new filename."
    )
    if raw_archive is not None:
        print(
            f"  {_colorize('Raw archive:', 'cyan')} "
            f"{_display_workspace_path(workspace, raw_archive)}"
        )
    for conflict in conflicts:
        print(
            f"  {_colorize(f'Submission {conflict.identifier}:', 'cyan')} "
            f"{_display_workspace_path(workspace, conflict.workspace)}"
        )
        if conflict.files:
            for path in conflict.files:
                print(f"    {_display_workspace_path(workspace, path)}")
        else:
            print("    (empty directory)")


def _select_existing_import_policy(
    workspace: Path,
    conflicts: Sequence[ExistingImportConflict],
    raw_archive: Path | None,
) -> str:
    """Choose how an interactive import handles existing files.

    :param workspace: Workspace containing the existing import data.
    :param conflicts: Existing student workspaces discovered in the import.
    :param raw_archive: Existing raw archive path, if it would be replaced.
    :return: ``cancel``, ``override``, or ``new``.
    :raises ValueError: If the selection is cancelled or invalid.
    """
    _print_existing_import_conflicts(workspace, conflicts, raw_archive)
    choices = (
        ("Cancel import (no files changed)", "cancel"),
        ("Override existing submissions and files", "override"),
        ("Add only new submissions", "new"),
    )
    if sys.stdin.isatty() and sys.stdout.isatty():
        try:
            import questionary
        except ImportError:
            questionary = None
        if questionary is not None:
            selected = questionary.select(
                "How should existing import data be handled?",
                choices=[
                    questionary.Choice(label, value=value)
                    for label, value in choices
                ],
            ).ask()
            if selected is None:
                raise ValueError("Existing import policy selection was cancelled.")
            return str(selected)
    print("Select an existing-import action:")
    for index, (label, _value) in enumerate(choices, start=1):
        print(f"  {index}. {label}")
    selection = input("Existing-import action number: ").strip()
    try:
        selected_index = int(selection) - 1
    except ValueError as error:
        raise ValueError("Existing-import action must be a number.") from error
    if selected_index < 0 or selected_index >= len(choices):
        raise ValueError("Existing-import action is out of range.")
    return choices[selected_index][1]


def import_submissions(
    arguments: Sequence[str],
    command_path: Sequence[str] = ("import-student-canvas-submissions",),
    operation_name: str = "import-student-canvas-submissions",
) -> int:
    """Import student-canvas-submissions into an initialized grading workspace.

    :param arguments: Arguments following the selected import command.
    :param command_path: CLI tokens used to reconstruct an interactive command.
    :param operation_name: Hyphenated run-history command identifier.
    :return: Zero after a successful import.
    :raises FileNotFoundError: If the workspace or student-canvas-submissions
        file does not exist.
    :raises ValueError: If student-canvas-submissions is invalid or unsafe.
    """
    parser = _import_submissions_parser()
    args = parser.parse_args(list(arguments))
    interactive = not args.workspace or not args.student_canvas_submissions
    try:
        import questionary
    except ImportError:
        questionary = None
    workspace_value = (
        _clean_entered_value(args.workspace)
        if args.workspace
        else _select_workspace_interactively()
    )
    workspace_root = Path(workspace_value).expanduser()
    workspace_config = workspace_root / "workspace.json"
    if not workspace_config.is_file():
        raise FileNotFoundError(
            f"Workspace '{workspace_root}' is not initialized; run create-workspace first."
        )
    workspace_metadata = json.loads(workspace_config.read_text(encoding="utf-8"))
    configured_submission: dict[str, object] = {}
    configured_instructor_files: list[str] = []
    configuration_path = workspace_metadata.get("milestone_configuration")
    if isinstance(configuration_path, str) and configuration_path:
        milestone_config = config.load_config(
            str(workspace_metadata.get("milestone", "workspace")),
            Path(configuration_path),
        )
        submission_value = milestone_config.get("submission", {})
        if isinstance(submission_value, dict):
            configured_submission = submission_value
        instructor_value = milestone_config.get("files", [])
        if isinstance(instructor_value, list):
            configured_instructor_files = [
                str(item) for item in instructor_value if isinstance(item, str)
            ]
    if args.student_canvas_submissions:
        submissions_value = args.student_canvas_submissions
    elif questionary is None or not sys.stdin.isatty() or not sys.stdout.isatty():
        submissions_value = _clean_entered_value(
            input("Student-canvas-submissions ZIP: ")
        )
    else:
        submissions_value = questionary.path("Student-canvas-submissions ZIP:").ask()
        if submissions_value is None:
            raise ValueError("Student-canvas-submissions prompt was cancelled.")
        submissions_value = _clean_entered_value(submissions_value)
    configured_required = configured_submission.get("required_files", [])
    structured_submissions = bool(configured_submission)
    required_files = (
        [str(item) for item in configured_required if isinstance(item, str)]
        if isinstance(configured_required, list) else []
    )
    if args.required_files:
        required_files = args.required_files
        required_file = required_files[0]
    elif required_files:
        required_file = required_files[0]
    elif questionary is None or not sys.stdin.isatty() or not sys.stdout.isatty():
        interactive = True
        required_file = _clean_entered_value(input("Required student filename: "))
        required_files = [required_file]
    else:
        interactive = True
        required_file = questionary.text("Required student filename:").ask()
        if required_file is None:
            raise ValueError("Required filename prompt was cancelled.")
        required_file = _clean_entered_value(required_file)
        required_files = [required_file]
    cmake_file = (
        _clean_entered_value(args.cmake_file) if args.cmake_file else None
    )
    optional_files = args.optional_files
    configured_optional = configured_submission.get("optional_files", [])
    if optional_files is None and isinstance(configured_optional, list):
        optional_files = [str(item) for item in configured_optional if isinstance(item, str)]
    if optional_files is None:
        interactive = True
        if questionary is None or not sys.stdin.isatty() or not sys.stdout.isatty():
            optional_value = input("Optional files [README.md]: ")
        else:
            optional_value = questionary.text(
                "Optional files (comma-separated) [README.md]:"
            ).ask()
            if optional_value is None:
                raise ValueError("Optional files prompt was cancelled.")
            optional_value = optional_value.strip()
        optional_files = [
            _clean_entered_value(item)
            for item in optional_value.split(",")
            if _clean_entered_value(item)
        ] or ["README.md"]
    importer = SubmissionImporter(
        submissions_value,
        workspace_root,
        required_filename=required_file or None,
        optional_filenames=optional_files,
        required_filenames=required_files,
        structured_submissions=structured_submissions,
        instructor_filenames=configured_instructor_files,
    )
    selected_submissions = args.submissions
    if selected_submissions is None and sys.stdin.isatty() and sys.stdout.isatty():
        interactive = True
        selected_submissions = _select_import_submissions(
            importer.available_submissions(), questionary
        )
    if selected_submissions:
        available = importer.available_submissions()
        invalid = [item for item in selected_submissions if item not in available and importer._internal_name(item) not in available]
        if invalid:
            raise ValueError(
                "Unknown submission selection(s): " + ", ".join(invalid)
            )
    if not workspace_value or not submissions_value:
        raise ValueError("Workspace and student-canvas-submissions are required.")
    existing_policy = args.existing_policy
    importer = SubmissionImporter(
        submissions_value,
        workspace_root,
        required_filename=required_file or None,
        optional_filenames=optional_files,
        required_filenames=required_files,
        structured_submissions=structured_submissions,
        selected_submissions=selected_submissions,
        existing_policy=existing_policy or "cancel",
        instructor_filenames=configured_instructor_files,
    )
    conflicts = importer.existing_conflicts()
    raw_archive = importer.raw_archive_path()
    raw_conflict = (
        raw_archive.exists()
        and raw_archive.resolve() != Path(submissions_value).expanduser().resolve()
    )
    if conflicts or raw_conflict:
        conflict_archive = raw_archive if raw_conflict else None
        if existing_policy is None:
            if interactive:
                existing_policy = _select_existing_import_policy(
                    workspace_root, conflicts, conflict_archive
                )
            else:
                _print_existing_import_conflicts(
                    workspace_root, conflicts, conflict_archive
                )
                raise ValueError(
                    "Existing import data requires --existing cancel, "
                    "--existing override, or --existing new."
                )
        else:
            _print_existing_import_conflicts(
                workspace_root, conflicts, conflict_archive
            )
        if existing_policy == "cancel":
            print("Import cancelled; no files were changed.")
            return 1
        importer.existing_policy = existing_policy
    result = importer.import_submissions(operation_name=operation_name)
    _print_import_result(result)
    if interactive:
        _print_import_command(
            workspace_value,
            submissions_value,
            required_files,
            optional_files,
            selected_submissions,
            command_path,
            existing_policy if conflicts or raw_conflict else None,
            cmake_file,
        )
    return 0


def _import_teacher_parser(
    command_name: str = "import-teacher-zip",
    add_help: bool = True,
) -> argparse.ArgumentParser:
    """Build the parser for importing teacher materials.

    :param command_name: Command path shown in parser help and error messages.
    :param add_help: Whether the parser should add its own help option when it
        is used as a parent parser.
    :return: Parser describing teacher-archive import options.
    """
    parser = argparse.ArgumentParser(
        prog=f"Grade Checker {command_name}",
        description="Import a teacher ZIP and its student template into a workspace.",
        add_help=add_help,
    )
    parser.add_argument("--workspace", help="Initialized grading workspace directory")
    parser.add_argument("--teacher-zip", help="Teacher ZIP archive")
    parser.add_argument(
        "--template-zip",
        help="Exact path of the student-template ZIP inside the teacher archive; prompts if omitted",
    )
    parser.add_argument(
        "--cmake-list",
        help="Path to the CMakeLists.txt source file to add to the imported template",
    )
    return parser


def _print_teacher_import_result(result: TeacherImportResult) -> None:
    """Print a human-readable summary of imported teacher materials.

    :param result: Teacher import result to summarize.
    """
    print(
        f"{_colorize('Teacher archive preserved at:', 'green')} "
        f"{result.raw_archive}"
    )
    print(f"{_colorize('Template ZIP:', 'cyan')} {result.template_member}")
    print(
        f"{_colorize('Template files imported to:', 'cyan')} {result.template_root} "
        f"({len(result.template_files)} files)"
    )
    print(
        f"{_colorize('Teacher reference files imported to:', 'cyan')} "
        f"{result.reference_root} "
        f"({len(result.reference_files)} files)"
    )
    print(
        f"{_colorize('Import metadata written to:', 'cyan')} "
        f"{result.metadata_path}"
    )


def _print_teacher_import_command(
    workspace: str,
    teacher_zip: str,
    template_member: str,
    cmake_file: str,
    command_path: Sequence[str] = ("import-teacher-zip",),
) -> None:
    """Print the CLI form of a completed teacher-materials import.

    :param workspace: Workspace selected for the import.
    :param teacher_zip: Teacher archive selected for the import.
    :param template_member: Nested template ZIP member selected from the archive.
    :param command_path: CLI tokens identifying the import workflow.
    """
    _print_equivalent_command([
        _python_executable(), "main.py", *command_path,
        "--workspace", workspace,
        "--teacher-zip", teacher_zip,
        "--template-zip", template_member,
        "--cmake-list", cmake_file,
    ])


def import_teacher_zip(
    arguments: Sequence[str],
    command_path: Sequence[str] = ("import-teacher-zip",),
    operation_name: str = "import-teacher-zip",
) -> int:
    """Import teacher-only artifacts into an initialized grading workspace.

    :param arguments: Arguments following the selected import command.
    :param command_path: CLI tokens used to reconstruct an interactive command.
    :param operation_name: Hyphenated run-history command identifier.
    :return: Zero after a successful import.
    :raises FileNotFoundError: If the archive or workspace is absent.
    :raises ValueError: If either archive is invalid or unsafe.
    """
    args = _import_teacher_parser().parse_args(list(arguments))
    interactive = (
        not args.workspace or not args.teacher_zip or not args.template_zip or not args.cmake_list
    )
    try:
        import questionary
    except ImportError:
        questionary = None

    workspace_value = (
        _clean_entered_value(args.workspace)
        if args.workspace
        else _select_workspace_interactively()
    )
    if args.teacher_zip:
        teacher_zip_value = _clean_entered_value(args.teacher_zip)
    elif questionary is None or not sys.stdin.isatty() or not sys.stdout.isatty():
        teacher_zip_value = _clean_entered_value(input("Teacher ZIP: "))
    else:
        teacher_zip_value = questionary.path("Teacher ZIP:").ask()
        if teacher_zip_value is None:
            raise ValueError("Teacher ZIP prompt was cancelled.")
        teacher_zip_value = _clean_entered_value(teacher_zip_value)

    if not workspace_value or not teacher_zip_value:
        raise ValueError("Workspace and teacher ZIP are required.")

    importer = TeacherImporter(teacher_zip_value, workspace_value, args.template_zip or "")
    template_member = (
        _clean_entered_value(args.template_zip)
        if args.template_zip
        else _select_template_member(importer)
    )
    if args.cmake_list:
        cmake_file_value = _clean_entered_value(args.cmake_list)
    elif questionary is None or not sys.stdin.isatty() or not sys.stdout.isatty():
        cmake_file_value = _clean_entered_value(input("CMakeLists.txt source file: "))
    else:
        cmake_file_value = questionary.path("CMakeLists.txt source file:").ask()
        if cmake_file_value is None:
            raise ValueError("CMakeLists.txt source prompt was cancelled.")
        cmake_file_value = _clean_entered_value(cmake_file_value)
    result = TeacherImporter(
        teacher_zip_value, workspace_value, template_member, cmake_file_value
    ).import_teacher_archive(operation_name=operation_name)
    _print_teacher_import_result(result)
    if interactive:
        _print_teacher_import_command(
            workspace_value, teacher_zip_value, template_member, cmake_file_value,
            command_path
        )
    return 0


def _import_parser() -> argparse.ArgumentParser:
    """Build the consolidated parser for all supported import workflows.

    :return: Parser describing import object and source subcommands.
    """
    parser = argparse.ArgumentParser(
        prog="Grade Checker import",
        description="Import instructor files or student submissions.",
    )
    object_parsers = parser.add_subparsers(
        dest="object_type",
        title="import objects",
        metavar="OBJECT",
    )
    object_parsers.add_parser(
        "instructor-files",
        parents=[_import_teacher_parser("import instructor-files", add_help=False)],
        help="Import the instructor package of references and template files.",
        description=(
            "Import the instructor package containing the grading spreadsheet, "
            "reference solution, expected output, and student template."
        ),
    )
    student_parser = object_parsers.add_parser(
        "student-submissions",
        help="Import Canvas student submissions.",
        description="Import Canvas student submissions.",
    )
    source_parsers = student_parser.add_subparsers(
        dest="submission_type",
        title="student submission sources",
        metavar="SOURCE",
    )
    source_parsers.add_parser(
        "multiple-canvas-submissions",
        parents=[
            _import_submissions_parser(
                "import student-submissions multiple-canvas-submissions",
                add_help=False,
            )
        ],
        help="Import a Canvas bulk export containing multiple submissions.",
        description="Import a Canvas bulk export containing multiple submissions.",
    )
    source_parsers.add_parser(
        "single-canvas-submission",
        help="Import one Canvas submission (not implemented yet).",
        description="Import one Canvas submission (not implemented yet).",
    )
    return parser


def _select_import_option(
    prompt: str,
    choices: Sequence[tuple[str, str]],
) -> str:
    """Select one import option with keyboard or numbered navigation.

    :param prompt: Question displayed above the available import choices.
    :param choices: Display labels and stable command values in menu order.
    :return: Stable value associated with the selected choice.
    :raises ValueError: If the selection is cancelled, malformed, or out of
        range.
    """
    if not choices:
        raise ValueError("No import choices are available.")
    if sys.stdin.isatty() and sys.stdout.isatty():
        try:
            import questionary
        except ImportError:
            questionary = None
        if questionary is not None:
            selected = questionary.select(
                prompt,
                choices=[
                    questionary.Choice(label, value=value)
                    for label, value in choices
                ],
            ).ask()
            if selected is None:
                raise ValueError("Import selection was cancelled.")
            return str(selected)
    print(prompt)
    for index, (label, _value) in enumerate(choices, start=1):
        print(f"  {index}. {label}")
    selection = input("Selection number: ").strip()
    try:
        selected_index = int(selection) - 1
    except ValueError as error:
        raise ValueError("Import selection must be a number.") from error
    if selected_index < 0 or selected_index >= len(choices):
        raise ValueError("Import selection is out of range.")
    return choices[selected_index][1]


def _select_import_object_interactively() -> str:
    """Choose the kind of object to import from the consolidated menu.

    :return: ``instructor-files`` or ``student-submissions``.
    :raises ValueError: If the menu selection is cancelled or invalid.
    """
    return _select_import_option(
        "What would you like to import?",
        (
            ("Instructor files", "instructor-files"),
            ("Student submissions", "student-submissions"),
        ),
    )


def _select_submission_source_interactively() -> str:
    """Choose the Canvas submission source from the student-import menu.

    :return: ``multiple-canvas-submissions`` or ``single-canvas-submission``.
    :raises ValueError: If the menu selection is cancelled or invalid.
    """
    return _select_import_option(
        "Which kind of Canvas submission should be imported?",
        (
            (
                "Multiple Canvas submissions (bulk export)",
                "multiple-canvas-submissions",
            ),
            (
                "Single Canvas submission (not implemented yet)",
                "single-canvas-submission",
            ),
        ),
    )


def import_single_canvas_submission(arguments: Sequence[str]) -> int:
    """Report that the single-submission import workflow is not implemented.

    :param arguments: Arguments following the single-submission subcommand.
    :return: Non-zero status indicating that implementation is pending.
    :raises SystemExit: If an unsupported argument is supplied.
    """
    parser = argparse.ArgumentParser(
        prog="Grade Checker import student-submissions single-canvas-submission",
        description="Import one Canvas submission (not implemented yet).",
    )
    parser.parse_args(list(arguments))
    print(
        "Single Canvas submission import is not implemented yet. "
        "Use 'import student-submissions multiple-canvas-submissions' for a "
        "Canvas bulk export.",
        file=sys.stderr,
    )
    return 2


def import_command(arguments: Sequence[str]) -> int:
    """Dispatch the consolidated import command and its nested subcommands.

    :param arguments: Arguments following the top-level ``import`` command.
    :return: Status returned by the selected import workflow.
    :raises SystemExit: If command-line arguments fail parser validation.
    :raises ValueError: If an interactive menu is cancelled.
    """
    parser = _import_parser()
    command_arguments = list(arguments)
    interactive = sys.stdin.isatty() and sys.stdout.isatty()
    if not command_arguments:
        if not interactive:
            parser.error(
                "an import object is required in non-interactive mode"
            )
        command_arguments.append(_select_import_object_interactively())

    parsed = parser.parse_args(command_arguments)
    if parsed.object_type == "instructor-files":
        return import_teacher_zip(
            command_arguments[1:],
            command_path=("import", "instructor-files"),
            operation_name="import-instructor-files",
        )

    if parsed.object_type != "student-submissions":
        parser.error("an import object is required")

    if parsed.submission_type is None:
        if not interactive:
            parser.error(
                "a student submission source is required in non-interactive mode"
            )
        command_arguments.append(_select_submission_source_interactively())
        parsed = parser.parse_args(command_arguments)

    if parsed.submission_type == "multiple-canvas-submissions":
        return import_submissions(
            command_arguments[2:],
            command_path=(
                "import",
                "student-submissions",
                "multiple-canvas-submissions",
            ),
            operation_name="import-student-submissions-multiple-canvas-submissions",
        )
    if parsed.submission_type == "single-canvas-submission":
        return import_single_canvas_submission(command_arguments[2:])
    parser.error("a student submission source is required")
    return 2


def _select_template_member(importer: TeacherImporter) -> str:
    """Select a nested student-template ZIP from teacher-archive candidates.

    :param importer: Teacher archive importer used to discover candidates.
    :return: Selected nested ZIP member name.
    :raises ValueError: If no candidate exists or the selection is cancelled
        or invalid.
    """
    candidates = importer.find_template_members()
    if not candidates:
        raise ValueError("The teacher archive contains no nested ZIP template candidates.")
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("Select the student template ZIP:")
        for index, candidate in enumerate(candidates, start=1):
            print(f"  {index}. {candidate}")
        selection = input("Template ZIP number: ").strip()
        try:
            selected_index = int(selection) - 1
        except ValueError as error:
            raise ValueError("Template ZIP selection must be a number.") from error
        if selected_index < 0 or selected_index >= len(candidates):
            raise ValueError("Template ZIP selection is out of range.")
        return candidates[selected_index]

    try:
        import questionary
    except ImportError:
        return candidates[0] if len(candidates) == 1 else _select_template_member_numbered(candidates)
    selected = questionary.select(
        "Select the student template ZIP:", choices=candidates
    ).ask()
    if selected is None:
        raise ValueError("Template ZIP selection was cancelled.")
    return selected


def _select_template_member_numbered(candidates: list[str]) -> str:
    """Select a template ZIP using a numbered fallback prompt.

    :param candidates: Candidate nested template ZIP member names.
    :return: Selected member name.
    :raises ValueError: If the entered selection is invalid.
    """
    for index, candidate in enumerate(candidates, start=1):
        print(f"  {index}. {candidate}")
    selection = input("Template ZIP number: ").strip()
    try:
        selected_index = int(selection) - 1
    except ValueError as error:
        raise ValueError("Template ZIP selection must be a number.") from error
    if selected_index < 0 or selected_index >= len(candidates):
        raise ValueError("Template ZIP selection is out of range.")
    return candidates[selected_index]


def _report_parser() -> argparse.ArgumentParser:
    """Build the parser for the explicit reporting command.

    :return: Parser describing the legacy milestone reporting workflow.
    """
    parser = argparse.ArgumentParser(
        prog="Grade Checker report",
        description="Generate reports for an initialized grading workspace.",
    )
    parser.add_argument(
        "--workspace",
        help="Initialized grading workspace directory; prompts if omitted",
    )
    parser.add_argument(
        "--overlay-workspace",
        action="append",
        dest="overlay_workspaces",
        default=[],
        help=(
            "Workspace whose submissions overlay the reporting workspace for "
            "similarity analysis; may be repeated"
        ),
    )
    parser.add_argument(
        "--submission",
        action="append",
        help="Report one or more normalized submission identifiers; repeat the option",
    )
    analyzer_group = parser.add_mutually_exclusive_group()
    analyzer_group.add_argument(
        "--code-analyzer",
        help="CodeAnalyzer.cpp or its containing directory",
    )
    analyzer_group.add_argument(
        "--skip-code-analyzer",
        action="store_true",
        help="Skip similarity analysis instead of discovering CodeAnalyzer",
    )
    return parser


def _analyze_parser() -> argparse.ArgumentParser:
    """Build the parser for the standalone similarity-analysis command.

    :return: Parser describing workspace and CodeAnalyzer options.
    """
    parser = argparse.ArgumentParser(
        prog="Grade Checker analyze-similarity",
        description="Run CodeAnalyzer without running the grading reporter.",
    )
    parser.add_argument(
        "--workspace",
        help="Initialized grading workspace directory; prompts if omitted",
    )
    parser.add_argument(
        "--overlay-workspace",
        action="append",
        dest="overlay_workspaces",
        default=[],
        help=(
            "Workspace whose submissions overlay the primary workspace; may be "
            "repeated, with later workspaces taking precedence"
        ),
    )
    parser.add_argument(
        "--code-analyzer",
        help="CodeAnalyzer.cpp or its containing directory; discovers the default when omitted",
    )
    return parser


def _print_analyze_command(
    workspace: str,
    overlay_workspaces: Sequence[str],
    code_analyzer: str | Path | None,
) -> None:
    """Print the CLI form of a completed similarity-analysis operation.

    :param workspace: Primary workspace used as the base submission set.
    :param overlay_workspaces: Additional workspaces in low-to-high
        precedence order.
    :param code_analyzer: Selected CodeAnalyzer path, or ``None`` to use the
        repository's default discovery behavior.
    """
    command = [
        _python_executable(), "main.py", "analyze-similarity",
        "--workspace", workspace,
    ]
    _append_repeated_options(command, "--overlay-workspace", overlay_workspaces)
    _append_option(command, "--code-analyzer", str(code_analyzer) if code_analyzer else None)
    _print_equivalent_command(command)


def analyze(arguments: Sequence[str]) -> int:
    """Run CodeAnalyzer independently against workspace submissions.

    :param arguments: Arguments following ``analyze-similarity``.
    :return: Zero after the similarity report is written.
    :raises FileNotFoundError: If the workspace or analyzer cannot be found.
    :raises RuntimeError: If CodeAnalyzer compilation or execution fails.
    :raises ValueError: If the analyzer source is invalid.
    """
    args = _analyze_parser().parse_args(list(arguments))
    interactive = not args.workspace
    workspace_value = (
        _clean_entered_value(args.workspace)
        if args.workspace
        else _select_workspace_interactively()
    )
    overlay_values = list(args.overlay_workspaces)
    if interactive and not overlay_values:
        overlay_values = _select_overlay_workspaces_interactively(workspace_value)
    workspace, students_root = _validate_workspace_for_analysis(workspace_value)
    overlay_roots: list[Path] = []
    seen_workspaces = {workspace.resolve()}
    for overlay_value in overlay_values:
        overlay_workspace, overlay_students = _validate_workspace_for_analysis(
            overlay_value
        )
        resolved_overlay = overlay_workspace.resolve()
        if resolved_overlay in seen_workspaces:
            raise ValueError(
                f"Workspace '{overlay_workspace}' was supplied more than once."
            )
        seen_workspaces.add(resolved_overlay)
        overlay_roots.append(overlay_students)
    analyzer_path = (
        Path(args.code_analyzer).expanduser()
        if args.code_analyzer
        else WorkspaceReporter._find_repository_analyzer()
    )
    if analyzer_path is None:
        raise FileNotFoundError(
            "CodeAnalyzer was not found; provide --code-analyzer with its path."
        )
    output_path = workspace / "similarity-report.txt"
    analyzer = SimilarityAnalyzer(analyzer_path)
    source_roots = [students_root, *overlay_roots]
    with record_run(workspace, "analyze-similarity", {
        "code_analyzer": str(analyzer_path.resolve()),
        "overlay_workspaces": [str(root.parent.resolve()) for root in overlay_roots],
    }) as run:
        run.record_inputs(sorted(
            path for root in source_roots for path in root.glob("*/src-files/**/*")
            if path.is_file()
        ))
        with temporary_source_index(source_roots) as source_index:
            identifiers = sorted(path.name for path in source_index.iterdir() if path.is_dir())
            analyzer_output = analyzer.run(source_index, output_path)
        workspace_lines = "\n".join(
            f"  {root.parent}" for root in source_roots
        )
        output_path.write_text(
            "Similarity report\n=================\n"
            "Input workspaces (low to high precedence):\n"
            f"{workspace_lines}\n\n"
            f"{analyzer_output}",
            encoding="utf-8",
        )
        run.manifest["submissions"] = identifiers
        run.archive(output_path, "similarity-report.txt")
    print(
        f"{_colorize('Similarity report:', 'green')} "
        f"{_display_workspace_path(workspace, output_path)}"
    )
    if interactive:
        _print_analyze_command(
            str(workspace), overlay_values, args.code_analyzer
        )
    return 0


def _report_index_parser() -> argparse.ArgumentParser:
    """Build the parser for the generate-index-report command.

    :return: Parser describing generate-index-report options.
    """
    parser = argparse.ArgumentParser(
        prog="Grade Checker generate-index-report",
        description="Create a symlink index for reports in a grading workspace.",
    )
    parser.add_argument(
        "--workspace",
        help="Initialized grading workspace directory; prompts if omitted",
    )
    parser.add_argument(
        "--output",
        help="Index directory; defaults to <workspace>/report-index",
    )
    parser.add_argument(
        "--name-by",
        choices=("identifier", "mapped"),
        default=None,
        help="Name links by stable identifier or workspace-mapped name",
    )
    parser.add_argument(
        "--include-extension", action="store_true", default=None,
        help="Append each submission target's file extension to its link name",
    )
    return parser


def report_index(arguments: Sequence[str]) -> int:
    """Create a symlink index for all reports in a grading workspace.

    :param arguments: Arguments following ``generate-index-report``.
    :return: Zero after the index is created.
    """
    args = _report_index_parser().parse_args(list(arguments))
    interactive = (
        not args.workspace
        or (
            args.name_by is None and args.include_extension is None
            and sys.stdin.isatty() and sys.stdout.isatty()
        )
    )
    workspace = args.workspace or _select_workspace_interactively()
    name_mode, include_extension = _resolve_index_naming_options(
        args.name_by, args.include_extension
    )
    if name_mode == "identifier" and not include_extension:
        result = create_report_index(workspace, args.output)
    else:
        result = create_report_index(
            workspace, args.output, name_mode, include_extension
        )
    print(f"{_colorize('Report index:', 'green')} {result.directory}")
    print(f"{_colorize('Report links created:', 'cyan')} {len(result.links)}")
    if interactive:
        _print_index_command(
            "generate-index-report", str(workspace), args.output,
            name_mode, include_extension,
        )
    return 0


def _index_file_choices(workspace: str | Path) -> list[str]:
    """Collect standard report paths and submitted student directories.

    :param workspace: Initialized grading workspace to inspect.
    :return: Unique relative paths suitable for the index prompt.
    """
    choices = [
        "report.txt",
        "build-output.log",
        "runtime-output.log",
        "runtime-output.diff",
        "rubric-checklist.md",
        "comments.md",
        "notes.txt",
        "overrides.json",
    ]
    students_root = Path(workspace).expanduser() / "students"
    if students_root.is_dir():
        for student_root in sorted(
            path for path in students_root.iterdir() if path.is_dir()
        ):
            choices.extend(
                path.name for path in student_root.iterdir() if path.is_dir()
            )
        for metadata_path in sorted(students_root.glob("*/submission_metadata.json")):
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            required_files = metadata.get("required_files", [])
            if isinstance(required_files, list):
                choices.extend(
                    str(filename) for filename in required_files
                    if isinstance(filename, str) and filename
                )
    return list(dict.fromkeys(choices))


def _select_index_file_interactively(workspace: str | Path) -> list[str]:
    """Ask which standard files or student directories should be indexed.

    :param workspace: Initialized grading workspace to inspect.
    :return: Selected filepaths relative to each report directory.
    :raises ValueError: If the prompt is cancelled or no file is selected.
    """
    choices = _index_file_choices(workspace)
    try:
        import questionary
    except ImportError:
        questionary = None
    if questionary is not None and sys.stdin.isatty() and sys.stdout.isatty():
        selected = questionary.checkbox(
            "Files or directories to index (Space to toggle, Enter to continue):",
            choices=choices,
        ).ask()
        if selected is None:
            raise ValueError("File selection was cancelled.")
        if not selected:
            raise ValueError("At least one file must be selected.")
        return selected
    print("Select one or more files or directories to index (comma-separated):")
    for index, choice in enumerate(choices, start=1):
        print(f"  {index}. {choice}")
    selection = input("File number(s): ").strip()
    try:
        selected_indices = [int(value.strip()) - 1 for value in selection.split(",")]
    except ValueError as error:
        raise ValueError("File selection must be comma-separated numbers.") from error
    if not selected_indices or any(
        selected_index < 0 or selected_index >= len(choices)
        for selected_index in selected_indices
    ):
        raise ValueError("File selection is out of range.")
    return list(dict.fromkeys(choices[index] for index in selected_indices))


def _index_parser() -> argparse.ArgumentParser:
    """Build the parser for the general file index command.

    :return: Parser describing ``generate-index`` options.
    """
    parser = argparse.ArgumentParser(
        prog="Grade Checker generate-index",
        description="Create a symlink index for one or more files from each submission.",
    )
    parser.add_argument(
        "filepath_arg", nargs="*",
        help="File or directory paths relative to each student directory; prompts if omitted",
    )
    parser.add_argument(
        "--workspace",
        help="Initialized grading workspace directory; prompts if omitted",
    )
    parser.add_argument(
        "--file", "--filepath", dest="filepaths", action="append",
        help="Path relative to each report directory; repeat for multiple paths",
    )
    parser.add_argument(
        "--output",
        help="Index directory; defaults to <workspace>/<filename>-index",
    )
    parser.add_argument(
        "--name-by",
        choices=("identifier", "mapped"),
        default=None,
        help="Name links by stable identifier or workspace-mapped name",
    )
    parser.add_argument(
        "--include-extension", action="store_true", default=None,
        help="Append each submission target's file extension to its link name",
    )
    parser.add_argument(
        "--group-by-submission", action="store_true", default=None,
        help="Group multi-file links under identifier or mapped-name directories",
    )
    return parser


def generate_index(arguments: Sequence[str]) -> int:
    """Create an index for a selected file across all submission reports.

    :param arguments: Arguments following ``generate-index``.
    :return: Zero after the index is created.
    """
    args = _index_parser().parse_args(list(arguments))
    interactive = (
        not args.workspace
        or not (args.filepaths or args.filepath_arg)
        or (
            args.group_by_submission is None
            and len(args.filepaths or args.filepath_arg) > 1
            and sys.stdin.isatty() and sys.stdout.isatty()
        )
        or (
            args.name_by is None and args.include_extension is None
            and sys.stdin.isatty() and sys.stdout.isatty()
        )
    )
    workspace = args.workspace or _select_workspace_interactively()
    filepaths = args.filepaths or args.filepath_arg
    selected_filepaths = filepaths or _select_index_file_interactively(workspace)
    selected_filepaths = list(dict.fromkeys(selected_filepaths))
    if not selected_filepaths:
        raise ValueError("At least one file must be selected.")
    filepath: str | list[str] = (
        selected_filepaths[0]
        if len(selected_filepaths) == 1
        else selected_filepaths
    )
    group_by_submission = _resolve_index_grouping_option(
        args.group_by_submission, len(selected_filepaths) > 1
    )
    name_mode, include_extension = _resolve_index_naming_options(
        args.name_by, args.include_extension
    )
    if name_mode == "identifier" and not include_extension and not group_by_submission:
        result = create_file_index(workspace, filepath, args.output)
    else:
        result = create_file_index(
            workspace, filepath, args.output, name_mode, include_extension,
            group_by_submission,
        )
    print(f"{_colorize('Index:', 'green')} {result.directory}")
    print(f"{_colorize('Links created:', 'cyan')} {len(result.links)}")
    if interactive:
        _print_index_command(
            "generate-index", str(workspace), args.output,
            name_mode, include_extension, selected_filepaths, group_by_submission,
        )
    return 0


def _resolve_index_grouping_option(
    group_by_submission: bool | None, multiple_files: bool
) -> bool:
    """Resolve whether selected files should be grouped by submission.

    :param group_by_submission: Explicit command-line choice, if provided.
    :param multiple_files: Whether more than one filepath was selected.
    :return: True when links should be grouped under submission directories.
    :raises ValueError: If the interactive prompt is cancelled.
    """
    if not multiple_files or group_by_submission is not None:
        return bool(group_by_submission)
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return False
    try:
        import questionary
    except ImportError:
        return False
    selected = questionary.confirm(
        "Group selected files under submission directories?", default=False
    ).ask()
    if selected is None:
        raise ValueError("Index grouping selection was cancelled.")
    return bool(selected)


def _resolve_index_naming_options(
    name_mode: str | None, include_extension: bool | None
) -> tuple[str, bool]:
    """Resolve index naming options from flags or an interactive checklist.

    :param name_mode: Explicit identifier or mapped naming choice, if given.
    :param include_extension: Explicit extension choice, if given.
    :return: Resolved naming mode and extension setting.
    :raises ValueError: If the interactive prompt is cancelled.
    """
    if name_mode is not None or include_extension is not None:
        return name_mode or "identifier", bool(include_extension)
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return "identifier", False
    try:
        import questionary
    except ImportError:
        return "identifier", False
    selected = questionary.checkbox(
        "Choose symlink naming options (Space to toggle, Enter to continue):",
        choices=[
            questionary.Choice(
                "Use mapped student names",
                value="mapped",
            ),
            questionary.Choice(
                "Append original file extensions",
                value="extension",
            ),
        ],
    ).ask()
    if selected is None:
        raise ValueError("Index naming selection was cancelled.")
    return (
        "mapped" if "mapped" in selected else "identifier",
        "extension" in selected,
    )


def _log_index_parser(command: str, default_directory: str) -> argparse.ArgumentParser:
    """Build the parser shared by runtime-log and buildtime-log index commands.

    :param command: CLI command name shown in help and error messages.
    :param default_directory: Default workspace-relative output directory.
    :return: Parser describing log index options.
    """
    parser = argparse.ArgumentParser(
        prog=f"Grade Checker {command}",
        description=f"Create a symlink index for {command.removeprefix('generate-index-')} logs.",
    )
    parser.add_argument(
        "--workspace",
        help="Initialized grading workspace directory; prompts if omitted",
    )
    parser.add_argument(
        "--output",
        help=f"Index directory; defaults to <workspace>/{default_directory}",
    )
    parser.add_argument(
        "--name-by",
        choices=("identifier", "mapped"),
        default=None,
        help="Name links by stable identifier or workspace-mapped name",
    )
    parser.add_argument(
        "--include-extension", action="store_true", default=None,
        help="Append each submission target's file extension to its link name",
    )
    return parser


def _log_index(
    arguments: Sequence[str],
    command: str,
    default_directory: str,
    create_index: Callable[[str | Path, str | Path | None], ReportIndexResult],
    label: str,
) -> int:
    """Create a symlink index for one category of submission logs.

    :param arguments: Arguments following the selected CLI command.
    :param command: CLI command name used to parse arguments.
    :param default_directory: Default workspace-relative output directory.
    :param create_index: Index factory accepting workspace and output paths.
    :param label: Human-readable label printed after creation.
    :return: Zero after the index is created.
    """
    args = _log_index_parser(command, default_directory).parse_args(list(arguments))
    interactive = (
        not args.workspace
        or (
            args.name_by is None and args.include_extension is None
            and sys.stdin.isatty() and sys.stdout.isatty()
        )
    )
    workspace = args.workspace or _select_workspace_interactively()
    name_mode, include_extension = _resolve_index_naming_options(
        args.name_by, args.include_extension
    )
    if name_mode == "identifier" and not include_extension:
        result = create_index(workspace, args.output)
    else:
        result = create_index(
            workspace, args.output, name_mode, include_extension
        )
    print(f"{_colorize(f'{label} log index:', 'green')} {result.directory}")
    print(f"{_colorize('Log links created:', 'cyan')} {len(result.links)}")
    if interactive:
        _print_index_command(
            command, str(workspace), args.output,
            name_mode, include_extension,
        )
    return 0


def runtime_log_index(arguments: Sequence[str]) -> int:
    """Create a symlink index for all submission runtime logs.

    :param arguments: Arguments following the runtime log index command.
    :return: Zero after the index is created.
    """
    return _log_index(
        arguments, "generate-index-runtime-log", "runtime-log-index",
        create_runtime_log_index, "Runtime"
    )


def buildtime_log_index(arguments: Sequence[str]) -> int:
    """Create a symlink index for all submission buildtime logs.

    :param arguments: Arguments following the buildtime log index command.
    :return: Zero after the index is created.
    """
    return _log_index(
        arguments, "generate-index-buildtime-log", "buildtime-log-index",
        create_buildtime_log_index, "Buildtime"
    )


def _select_code_analyzer_interactively(
    default: Path | None, workspace: Path
) -> Path | None:
    """Ask whether an interactive report should run CodeAnalyzer.

    :param default: Analyzer discovered in the grader repository, if present.
    :param workspace: Workspace root used for consistent path display.
    :return: Selected analyzer path, or ``None`` to skip similarity analysis.
    """
    choices = []
    default_choice = "Use default CodeAnalyzer"
    if default is not None:
        display_path = _display_workspace_path(workspace, default)
        default_choice = f"Use default CodeAnalyzer ({display_path})"
        choices.append(default_choice)
    choices.extend(("Specify a custom CodeAnalyzer path", "Skip similarity analysis"))
    try:
        import questionary
    except ImportError:
        questionary = None
    if questionary is not None and sys.stdin.isatty() and sys.stdout.isatty():
        choice = questionary.select(
            "Similarity analyzer:", choices=choices, default=choices[0]
        ).ask()
    else:
        print("Similarity analyzer options:")
        for index, choice_text in enumerate(choices, start=1):
            print(f"  {index}. {choice_text}")
        choice = choices[int(input("Choose an option: ").strip() or "1") - 1]
    if choice == default_choice:
        return default
    if choice == "Specify a custom CodeAnalyzer path":
        if questionary is not None and sys.stdin.isatty() and sys.stdout.isatty():
            value = questionary.path("CodeAnalyzer path:").ask()
        else:
            value = input("CodeAnalyzer path: ").strip()
        if not value:
            raise ValueError("A custom CodeAnalyzer path is required.")
        return Path(value).expanduser()
    return None


def _print_report_command(
    workspace: str,
    submission: Sequence[str] | None,
    code_analyzer: str | Path | None,
    skip_code_analyzer: bool = False,
    overlay_workspaces: Sequence[str] = (),
) -> None:
    """Print the CLI form of a completed workspace-report operation.

    :param workspace: Workspace selected for reporting.
    :param submission: Selected submission identifiers, or ``None`` for all.
    :param code_analyzer: Selected CodeAnalyzer path, or ``None`` to use the
        command's default discovery behavior.
    :param skip_code_analyzer: Whether similarity analysis was disabled.
    :param overlay_workspaces: Additional workspaces in low-to-high
        similarity-analysis precedence order.
    """
    command = [
        _python_executable(), "main.py", "report", "--workspace", workspace,
    ]
    _append_repeated_options(command, "--submission", list(submission or []))
    _append_repeated_options(command, "--overlay-workspace", overlay_workspaces)
    if skip_code_analyzer:
        command.append("--skip-code-analyzer")
    else:
        _append_option(
            command, "--code-analyzer",
            str(code_analyzer) if code_analyzer else None,
        )
    _print_equivalent_command(command)


def report(arguments: Sequence[str]) -> int:
    """Generate reports for submissions in a grading workspace.

    :param arguments: Arguments following ``report``.
    :return: Zero after reporting completes.
    """
    args = _report_parser().parse_args(list(arguments))
    interactive_workspace = not args.workspace
    interactive = interactive_workspace
    workspace = (
        _clean_entered_value(args.workspace)
        if args.workspace
        else _select_workspace_interactively()
    )
    overlay_workspaces = list(args.overlay_workspaces)
    if interactive_workspace and not overlay_workspaces:
        overlay_workspaces = _select_overlay_workspaces_interactively(workspace)
    for overlay_workspace in overlay_workspaces:
        _validate_workspace_for_analysis(overlay_workspace)
    submission = args.submission
    if submission is None and interactive_workspace:
        submission = _select_submission_interactively(workspace)
    reporter = WorkspaceReporter(
        workspace, similarity_workspaces=overlay_workspaces
    )
    if args.skip_code_analyzer:
        reporter.disable_code_analyzer = True
    elif args.code_analyzer:
        reporter.code_analyzer_path = Path(args.code_analyzer).expanduser()
    elif interactive_workspace:
        reporter.code_analyzer_path = _select_code_analyzer_interactively(
            WorkspaceReporter._find_repository_analyzer(), Path(workspace)
        )
        reporter.disable_code_analyzer = reporter.code_analyzer_path is None
    result = reporter.report(submission=submission)
    _print_workspace_report_result(result)
    if interactive:
        _print_report_command(
            str(workspace), submission, reporter.code_analyzer_path,
            reporter.disable_code_analyzer, overlay_workspaces,
        )
    return 0


def _runtime_diff_parser() -> argparse.ArgumentParser:
    """Build the parser for the standalone runtime-output diff command.

    :return: Parser describing workspace and submission-selection options.
    """
    parser = argparse.ArgumentParser(
        prog="Grade Checker diff-runtime-output",
        description=(
            "Diff existing student runtime output against the TA-generated "
            "output reference."
        ),
    )
    parser.add_argument(
        "--workspace",
        help="Initialized grading workspace directory; prompts if omitted",
    )
    parser.add_argument(
        "--submission",
        action="append",
        help="Diff one or more normalized submission identifiers; repeat the option",
    )
    return parser


def _print_runtime_diff_command(
    workspace: str, submissions: Sequence[str] | None
) -> None:
    """Print the CLI form of a completed runtime-output diff operation.

    :param workspace: Workspace selected for the operation.
    :param submissions: Selected submission identifiers, or ``None`` for all.
    """
    command = [
        _python_executable(), "main.py", "diff-runtime-output", "--workspace", workspace,
    ]
    _append_repeated_options(command, "--submission", submissions or ())
    _print_equivalent_command(command)


def diff_runtime_output(arguments: Sequence[str]) -> int:
    """Diff existing student runtime logs against the TA output reference.

    :param arguments: Arguments following ``diff-runtime-output``.
    :return: Zero after all selected runtime diffs are generated.
    :raises FileNotFoundError: If the selected workspace is not initialized.
    :raises ValueError: If a requested submission is unavailable.
    """
    args = _runtime_diff_parser().parse_args(list(arguments))
    interactive = not args.workspace
    workspace_value = (
        _clean_entered_value(args.workspace)
        if args.workspace
        else _select_workspace_interactively()
    )
    workspace = Path(workspace_value).expanduser()
    if not (workspace / "workspace.json").is_file():
        raise FileNotFoundError(
            f"Workspace '{workspace}' is not initialized; run create-workspace first."
        )
    selected = _resolve_selected_submissions(
        workspace, args.submission, interactive
    )
    results = WorkspaceReporter(workspace).diff_runtime_output(selected)
    print(
        f"{_colorize('Runtime diff artifacts generated:', 'green')} "
        f"{len(results)}"
    )
    for result in results:
        print(
            f"  {_colorize(result.status + ':', 'cyan')} "
            f"{_display_workspace_path(workspace, result.artifact)}"
        )
    if interactive:
        _print_runtime_diff_command(str(workspace), selected)
    return 0


def _print_workspace_report_result(result: WorkspaceReportResult) -> None:
    """Print the locations of reports generated for a workspace.

    :param result: Workspace report result to summarize.
    """
    print(f"{_colorize('Workspace path prefix:', 'cyan')} {result.workspace}")
    print(
        f"{_colorize('Workspace reports generated:', 'green')} "
        f"{len(result.reports)}"
    )
    for report_path in result.reports:
        print(
            f"  {_colorize('Report:', 'cyan')} "
            f"{_display_workspace_path(result.workspace, report_path)}"
        )
    print(
        f"{_colorize('Runtime diff artifacts generated:', 'cyan')} "
        f"{len(result.runtime_diffs)}"
    )
    for diff_path in result.runtime_diffs:
        print(
            f"  {_colorize('Runtime diff:', 'cyan')} "
            f"{_display_workspace_path(result.workspace, diff_path)}"
        )
    print(
        f"{_colorize('Summary report:', 'cyan')} "
        f"{_display_workspace_path(result.workspace, result.summary)}"
    )
    print(
        f"{_colorize('Similarity report:', 'cyan')} "
        f"{_display_workspace_path(result.workspace, result.similarity_report)}"
    )


def _display_workspace_path(workspace: Path, path: Path) -> str:
    """Render a workspace path using a short, recoverable display form.

    :param workspace: Absolute workspace root printed as the path prefix.
    :param path: Path inside the workspace to render.
    :return: Path rendered relative to the workspace with a
        ``<workspace-path>/`` hint.
    """
    relative = Path(os.path.relpath(path, workspace)).as_posix()
    return f"<workspace-path>/{relative}"


def _run_report(milestone: str, cfg: config.Config) -> None:
    """Run the existing repository reporting workflow.

    :param milestone: Base milestone name used by the reporter.
    :param cfg: Loaded milestone configuration consumed by the reporter.
    """
    from core.reporter2 import Reporter2

    print(_colorize("main: Entered Reporter.", "cyan"))
    reporter = Reporter2(milestone, cfg)
    reporter._report()
    reporter.report()


def _legacy_parser() -> argparse.ArgumentParser:
    """Build the parser for the legacy milestone workflow.

    :return: Parser describing milestone, fetch, grade, and report options.
    """
    parser = argparse.ArgumentParser(prog="Grade Checker")
    parser.add_argument("milestone")
    parser.add_argument(
        "-f", "--fetch", action="store_true", help="Fetch GitHub(R) repos."
    )
    parser.add_argument(
        "-g", "--grade", action="store_true", help="Grade fetched repos."
    )
    parser.add_argument(
        "-r", "--report", action="store_true",
        help="Grade and report fetched repos.",
    )
    return parser


def _select_legacy_arguments() -> list[str]:
    """Collect legacy milestone workflow choices through terminal prompts.

    :return: Argument tokens that reproduce the selected legacy workflow.
    :raises ValueError: If a workflow choice is unknown or empty.
    """
    milestone = input("Milestone configuration: ").strip()
    if not milestone:
        raise ValueError("A milestone configuration is required.")
    operation_value = input(
        "Operations (fetch, grade, report; comma-separated) [report]: "
    ).strip().lower()
    operations = [item.strip() for item in operation_value.split(",") if item.strip()]
    if not operations:
        operations = ["report"]
    invalid = [item for item in operations if item not in {"fetch", "grade", "report"}]
    if invalid:
        raise ValueError(
            "Unknown operation(s): " + ", ".join(invalid)
        )
    flags = {
        "fetch": "--fetch",
        "grade": "--grade",
        "report": "--report",
    }
    return [milestone, *(flags[item] for item in dict.fromkeys(operations))]


def _run_legacy_workflow(
    command_arguments: Sequence[str], interactive: bool = False
) -> int:
    """Run the legacy milestone fetch, grade, and report workflow.

    :param command_arguments: Milestone and workflow flags to execute.
    :param interactive: Whether the arguments came from the interactive entry
        point and therefore require a copyable equivalent afterward.
    :return: Zero after the selected workflow completes.
    """
    parser = _legacy_parser()
    args = parser.parse_args(list(command_arguments))

    # EXPECTS: _milestoneX-hugh.json
    match = re.search(r"^(\w+)-.*$", args.milestone)
    if match is None:
        raise ValueError(
            "Milestone configuration must use the '<milestone>-<profile>' form."
        )
    milestone = match[1]

    cfg = config.load_config(args.milestone)

    if args.fetch:
        from core.fetch import Fetcher

        fetcher = Fetcher(milestone, cfg)
        fetcher.fetch()

    if args.grade:
        from core.build import Build
        from core.grader import Grader
        from core.shell import Shell

        shell = Shell()
        grader = Grader(shell, milestone, cfg)

        name = ""   # pwd and regex capture project root
        score = cfg["grading"]["points"]
        # BUG: The score is initialized but never updated, displayed, returned,
        # or written to a report in this code path.

        if cfg["options"]["build"]:
            build = Build(milestone, cfg)
            out, res = build.make_run()

            if not res:
                # score -= cfg["grading"]["build"]
                print(_colorize("Build unsuccessful. Report:", "red"))
                print(out)

        # BUG: All substantive grading checks below are commented out, so
        # --grade currently performs a build only.
            else:
                print(_colorize("Build successful. Report:", "green"))
                print(out)

    if args.report:
        # Compatibility path for existing scripts. New invocations should use
        # Use the canonical report command instead.
        _run_report(milestone, cfg)

    if interactive:
        _print_equivalent_command([_python_executable(), "main.py", *command_arguments])
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the grading CLI, including consolidated imports and legacy commands.

    :param argv: Arguments to parse, or ``sys.argv[1:]`` when omitted.
    :return: Zero after the selected command completes.
    """
    command_arguments = list(sys.argv[1:] if argv is None else argv)
    if command_arguments and command_arguments[0] == "create-workspace":
        return create_workspace(command_arguments[1:])
    if command_arguments and command_arguments[0] == "import":
        return import_command(command_arguments[1:])
    if command_arguments and command_arguments[0] in {
        "import-student-canvas-submissions", "import-submissions"
    }:
        return import_submissions(command_arguments[1:])
    if command_arguments and command_arguments[0] in {
        "import-teacher-zip", "import-teacher"
    }:
        return import_teacher_zip(command_arguments[1:])
    if command_arguments and command_arguments[0] == "report":
        return report(command_arguments[1:])
    if command_arguments and command_arguments[0] in {
        "diff-runtime-output", "diff-output"
    }:
        return diff_runtime_output(command_arguments[1:])
    if command_arguments and command_arguments[0] == "generate-rubric-checklists":
        return generate_rubric_checklists(command_arguments[1:])
    if command_arguments and command_arguments[0] == "generate-comments":
        return generate_comments(command_arguments[1:])
    if command_arguments and command_arguments[0] == "analyze-similarity":
        return analyze(command_arguments[1:])
    if command_arguments and command_arguments[0] == "generate-index-report":
        return report_index(command_arguments[1:])
    if command_arguments and command_arguments[0] == "generate-index":
        return generate_index(command_arguments[1:])
    if command_arguments and command_arguments[0] in {
        "generate-index-runtime-log", "generate-index-runtime"
    }:
        return runtime_log_index(command_arguments[1:])
    if command_arguments and command_arguments[0] in {
        "generate-index-buildtime-log", "generate-index-buildtime"
    }:
        return buildtime_log_index(command_arguments[1:])
    if not command_arguments and sys.stdin.isatty() and sys.stdout.isatty():
        return _run_legacy_workflow(_select_legacy_arguments(), interactive=True)
    return _run_legacy_workflow(command_arguments)


if __name__ == "__main__":
    raise SystemExit(main())

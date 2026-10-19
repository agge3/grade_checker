"""Record workspace operations and preserve their results for later review."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shutil
from typing import Literal, TypeAlias, TypedDict
import warnings

from core.markdown import relative_markdown_link
from core.workspace import WORKSPACE_VERSION


RunOption: TypeAlias = str | int | float | bool | None | Sequence[str]


class InputRecord(TypedDict):
    """Identify an input by its location and content at execution time."""

    path: str
    sha256: str


class RunManifest(TypedDict):
    """Describe one operation independently of its command-specific summary."""

    schema_version: int
    run_id: str
    command: str
    application_version: str
    started_at: str
    finished_at: str | None
    status: Literal["running", "completed", "failed", "cancelled"]
    options: dict[str, RunOption]
    submissions: list[str]
    inputs: list[InputRecord]
    artifacts: list[str]
    warnings: list[str]
    error: str | None


@dataclass
class RunRecord:
    """Collect the inputs, completed submissions, and artifacts of an operation."""

    workspace: Path
    directory: Path
    manifest: RunManifest

    @property
    def summary(self) -> Path:
        """Locate the human-readable result belonging to this operation.

        :return: Path of this run's summary, whether or not it exists yet.
        """
        return self.directory / "summary.md"

    def record_inputs(self, paths: Sequence[Path]) -> None:
        """Remember the exact content identities of existing input files.

        :param paths: Files used by the operation; each must be readable.
        :raises OSError: If an input cannot be read.
        """
        for path in paths:
            digest = hashlib.sha256()
            with path.open("rb") as source:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    digest.update(chunk)
            resolved = path.resolve()
            location = (
                resolved.relative_to(self.workspace.resolve()).as_posix()
                if resolved.is_relative_to(self.workspace.resolve())
                else str(resolved)
            )
            self.manifest["inputs"].append({"path": location, "sha256": digest.hexdigest()})
        self.save()

    def archive(self, source: Path, destination: str) -> Path:
        """Preserve an output file under this run before a later command replaces it.

        :param source: Existing output file to preserve.
        :param destination: Relative filename inside this run's directory.
        :return: Location of the preserved copy.
        :raises ValueError: If the destination escapes the run directory.
        :raises OSError: If the source cannot be read or the copy cannot be written.
        """
        target = self.directory / destination
        if not target.resolve().is_relative_to(self.directory.resolve()):
            raise ValueError("Run artifacts must remain inside their run directory.")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        self.manifest["artifacts"].append(target.relative_to(self.directory).as_posix())
        self.save()
        return target

    def save(self) -> None:
        """Persist current progress so interrupted operations remain discoverable.

        :raises OSError: If run metadata cannot be written.
        """
        temporary = self.directory / "run.json.tmp"
        temporary.write_text(json.dumps(self.manifest, indent=2) + "\n", encoding="utf-8")
        temporary.replace(self.directory / "run.json")

    def finish(self) -> None:
        """Save the final outcome and refresh the workspace history index.

        :raises OSError: If metadata, the summary, or the index cannot be written.
        """
        if self.summary.exists():
            lines = [self.summary.read_text(encoding="utf-8").rstrip(), "", "## Run Record", ""]
        else:
            lines = [
                f"# {self.manifest['command']}", "",
                "## Completed submissions", "",
                *(f"- {name}" for name in self.manifest["submissions"]),
                "", "## Run Record", "",
            ]
        lines.extend([
            f"Status: {self.manifest['status']}  ",
            f"Started: {self.manifest['started_at']}  ",
            f"Finished: {self.manifest['finished_at']}", "",
            relative_markdown_link("Run details", self.directory / "run.json", self.summary),
        ])
        if self.manifest["error"]:
            lines.extend(["", "## Error", "", self.manifest["error"]])
        if self.manifest["warnings"]:
            lines.extend(["", "## Run warnings", "", *self.manifest["warnings"]])
        if self.manifest["artifacts"]:
            lines.extend(["", "## Archived artifacts", ""])
            lines.extend(
                "- " + relative_markdown_link(name, self.directory / name, self.summary)
                for name in self.manifest["artifacts"]
            )
        self.summary.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if "summary.md" not in self.manifest["artifacts"]:
            self.manifest["artifacts"].append("summary.md")
        self.save()
        write_history_index(self.workspace)


def write_history_index(workspace: Path) -> Path:
    """List all recorded operations and retain links to older report snapshots.

    :param workspace: Workspace containing a runs directory.
    :return: Path of the regenerated Markdown history index.
    :raises OSError: If the history index cannot be written.
    """
    root = workspace / "runs"
    index = root / "index.md"
    lines = [
        "# Workspace Run History", "",
        "Each entry records one operation. Completed means the command finished; "
        "individual submissions may still have warnings or failed checks.", "",
        "| Started | Command | Outcome | Completed submissions | Results |",
        "| --- | --- | --- | --- | --- |",
    ]
    for manifest_path in sorted(root.glob("*/run.json")):
        try:
            record = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(record, dict) or not all(
                isinstance(record.get(key), str)
                for key in ("started_at", "command", "status")
            ) or not isinstance(record.get("submissions"), list):
                raise ValueError("Invalid run metadata")
        except (OSError, ValueError) as error:
            warnings.warn(f"Cannot index run '{manifest_path}': {error}", stacklevel=2)
            continue
        target = manifest_path.parent / "summary.md"
        if not target.exists():
            target = manifest_path
        result_link = relative_markdown_link(manifest_path.parent.name, target, index)
        cells = [record["started_at"], record["command"], record["status"],
                 str(len(record["submissions"])), result_link]
        lines.append("| " + " | ".join(cell.replace("|", "\\|").replace("\n", " ") for cell in cells) + " |")
    legacy = sorted(path for path in root.glob("*.md") if path != index)
    if legacy:
        lines.extend(["", "## Legacy report summaries", ""])
        lines.extend("- " + relative_markdown_link(path.name, path, index) for path in legacy)
    temporary = root / "index.md.tmp"
    temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    temporary.replace(index)
    return index


@contextmanager
def record_run(
    workspace: Path, command: str, options: Mapping[str, RunOption]
) -> Iterator[RunRecord]:
    """Track one operation, including failures after work has begun.

    :param workspace: Workspace receiving history; an importer may initialize it.
    :param command: Canonical command name, containing letters and hyphens only.
    :param options: Resolved settings shared by CLI and interactive execution.
    :return: Context manager yielding a record for command-specific evidence.
    :raises ValueError: If the command name or workspace metadata is invalid.
    :raises OSError: If history cannot be created or updated.
    """
    if not command or any(
        character not in "abcdefghijklmnopqrstuvwxyz-" for character in command
    ):
        raise ValueError("A run command must contain lowercase letters and hyphens only.")
    configuration = workspace / "workspace.json"
    if configuration.is_file():
        metadata = json.loads(configuration.read_text(encoding="utf-8"))
        if not isinstance(metadata, dict) or not isinstance(
            metadata.get("workspace_version", 2), int
        ):
            raise ValueError(f"Invalid workspace metadata in '{configuration}'.")
        if metadata.get("workspace_version", 2) < WORKSPACE_VERSION:
            metadata["workspace_version"] = WORKSPACE_VERSION
            temporary = workspace / "workspace.json.tmp"
            temporary.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
            temporary.replace(configuration)
    started = datetime.now().astimezone()
    root = workspace / "runs"
    root.mkdir(parents=True, exist_ok=True)
    name = f"{started.strftime('%Y%m%d-%H%M%S-%f')}-{command}"
    directory = root / name
    suffix = 1
    while True:
        try:
            directory.mkdir()
            break
        except FileExistsError:
            suffix += 1
            directory = root / f"{name}-{suffix}"
    record = RunRecord(workspace, directory, RunManifest(
        schema_version=1, run_id=directory.name, command=command,
        application_version=(Path(__file__).resolve().parents[1] / "VERSION").read_text(encoding="utf-8").strip(),
        started_at=started.isoformat(), finished_at=None, status="running",
        options=dict(options), submissions=[], inputs=[], artifacts=[], warnings=[], error=None,
    ))
    record.save()
    write_history_index(workspace)
    try:
        yield record
    except BaseException as error:
        record.manifest["status"] = "cancelled" if isinstance(error, KeyboardInterrupt) else "failed"
        record.manifest["error"] = f"{type(error).__name__}: {error}"
        record.manifest["finished_at"] = datetime.now().astimezone().isoformat()
        try:
            record.finish()
        except OSError as history_error:
            warnings.warn(f"Could not finalize failed run: {history_error}", stacklevel=2)
        raise
    else:
        record.manifest["status"] = "completed"
        record.manifest["finished_at"] = datetime.now().astimezone().isoformat()
        record.finish()

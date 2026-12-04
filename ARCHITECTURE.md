# Grade Checker Architecture

The application is organized as a command-line orchestration layer around
repository fetching, source inspection, building, grading, and reporting.

In the application, a milestone corresponds to the Canvas assignment being
graded. “Milestone” is retained in configuration names, command-line
arguments, and paths as an implementation term for an assignment.

## Main components

```text
main.py
  |
  +-- config.py ---------------- loads and validates milestone JSON into a
  |                              typed Config object
  |
  +-- core.fetch.Fetcher ------- finds GitHub repositories and clones them
  |
  +-- core.workspace ----------- creates empty grading workspace layouts and
  |                                records workspace configuration
  |
  +-- core.submission_importer -- preserves student-canvas-submissions and normalizes
                                   submissions into isolated workspaces
  +-- core.markdown ------------ builds portable relative links for Markdown output
  +-- core.run_history --------- records operation outcomes and archives results
  +-- core.rubric -------------- parses structured deduction rubrics, applies
  |                              aggregation caps, and renders checklists
  +-- core.teacher_importer ---- preserves the teacher ZIP and extracts the
                                  selected template and grading references
  |
  +-- core.build.Build --------- copies support files, configures CMake,
  |                              builds, and runs each submission
  |
  +-- core.grader.Grader ------- locates C++ files and performs source checks
  |       |
  |       +-- FileProcessor ----- normalizes file collections and opens files
  |       +-- tools.util -------- shared path, naming, and formatting helpers
  |
  +-- core.workspace_reporter -- aggregates workspace results and writes
                                 Markdown summaries and text reports
  +-- core.reporter2.Reporter2 - aggregates legacy build/grading results and
                                 writes text reports
```

## Command flow

All user-facing commands are available in two equivalent forms. Interactive
invocations collect omitted values through terminal prompts and print a
shell-quoted equivalent command after successful completion. Fully specified
invocations use the same command handlers without prompts. The no-argument
entry point provides the interactive form of the legacy milestone workflow.
Human-facing terminal messages use shared TTY-aware colors; redirected output,
reports, and logs remain free of ANSI escape sequences.
Workspace selectors display discovered workspace paths as angle-bracketed,
relative paths while retaining the selected absolute path internally. The
selector also identifies `<workspace-path>/` as the alias for the selected
workspace root.

The scripted legacy workflow's required command-line argument identifies a
milestone configuration. For example, `milestone2-hugh` is converted to
`milestone2` for grading paths, and `config.load_config("milestone2-hugh")` loads
`milestones/_milestone2-hugh.json`.

The interactive `create-workspace` command initializes an empty grading
workspace below the application root's `grading-workspaces/` directory. It
creates `raw/`, `students/`, `build-workspaces/`, `runs/`, and
`references/`, then records the selected milestone and directory mapping in
`workspace.json`. CSV identifier mappings in the default
`grading-workspaces/` directory, or a custom path, can be selected during
creation and are recorded as the workspace's external mapping source; the
mapping file is not copied. Student-canvas-submissions import and normalization are separate
operations handled later by `core.submission_importer`.

The consolidated `import` command first selects an object type:
`instructor-files` imports the complete teacher package, while
`student-submissions` selects either `multiple-canvas-submissions` or the
currently unavailable `single-canvas-submission` source. In an interactive
terminal, both levels use keyboard-navigable selectors; scripted invocations
provide the same subcommands explicitly. The former long import commands
remain compatibility aliases.

The `import student-submissions multiple-canvas-submissions` command requires
an initialized workspace, then uses `SubmissionImporter` to place the raw
student-canvas-submissions under `raw/` and
normalized student records under `students/`. Each student record stores
source files under `src-files/`, UML artifacts under `uml-diagrams/`, and
provenance plus manual-review warnings in metadata at its root. Structured
submission rules are optional milestone configuration under
`submission.required_files` and `submission.optional_files`; the legacy
`files` setting remains reserved for instructor/template files. The importer
does not add `CMakeLists.txt` to student required files implicitly. Teacher
import copies the selected template without imposing files outside the teacher ZIP
format, and
student import treats extracted template files as instructor-owned files while
keeping student `required_files` separate.
Rejected files matching the configured top-level `files` list are grouped into
one instructor-file warning. Other rejected files with separator-delimited,
case-insensitive `test` or `extra` tokens are grouped into one potential
extra-credit warning; all remaining rejected files retain individual warnings.
The normalized metadata stores both file lists, and importer automated findings
expose them as `ignored_instructor_files` and `potential_extra_credit_files`
display variables for checklist templates. Accepted required and optional files
take precedence over both classifications.
also updates the workspace-level cumulative `import-summary.md` and
`import-state.json` with the latest per-submission import statuses and
manual-review warnings. `warning` status values in the summary table link to the
corresponding detailed warning sections; warning counts remain plain text.
Before writing, the importer preflights existing student workspaces and raw
archives. Interactive runs show the exact affected files and offer cancel,
override, or add-new behavior. Override archives replaced student files in the
student files and raw archives in the run record; add-new skips existing
submissions and chooses a new raw-archive filename when necessary.
Non-interactive runs require an explicit policy.
Submission names link to their
corresponding student directories with paths relative to the summary, and
run-history entries
link to archived import snapshots; the reporting workflow continues to own
`report-summary.md`. The workspace also
contains the user-editable
external identifier mapping from stable submission identifiers to optional
human-readable names. The mapping source path is recorded in `workspace.json`
and is read directly; existing workspaces with a local
`submission-identifiers.csv` remain supported. If neither is present, the
workspace's parent directory is checked for a shared
`submission-identifiers.csv`. Stable identifiers remain
directory and command-line keys, while user-facing output uses mapped names
when available.
Canvas-derived stable identifiers retain only the student name and first
numeric metadata component; `[LATE]`, later numeric metadata, and the uploaded
filename are not part of the identifier.

When reporting runs, `WorkspaceReporter` creates an isolated
`build-workspaces/{identifier}/` directory. It copies the imported teacher
template there first, then overlays the student files so matching template
files are replaced by the student's version. Submission metadata records both
file sources and any replacements.

The `import instructor-files` command requires an initialized workspace and
the exact member name of the nested student-template ZIP. `TeacherImporter` copies
the outer archive to `raw/`, extracts non-template artifacts under
`references/teacher/`, extracts the template under `references/template/`, and
copies a separately selected CMakeLists source to
`references/template/CMakeLists.txt`, and records provenance in
`references/teacher_metadata.json`. Unsafe archive paths
are rejected and `.grader-ignore` template files are skipped. The package
contains the grading spreadsheet, reference solution, expected output, and
other instructor files; rubric creation remains a separate manual workflow.

Reporting is exposed through the explicit `report` command. With no workspace
argument it offers initialized workspaces through a keyboard-navigable
selection prompt. `WorkspaceReporter` prepares each submission's build
workspace at report time, overlays student files on the teacher template, and
writes per-submission reports directly under `students/{identifier}/`. The
cumulative Markdown workspace summary is written to `report-summary.md` at the
workspace root. Each invocation also writes a Markdown snapshot containing
only the submissions processed by that invocation at
`runs/<timestamp>-report/summary.md`. The
report command can process all submissions or one or more normalized submission
identifiers. Each
submission report retains the legacy report sections (file headers, configured
methods, method documentation, GTest/extra-credit status, and output-check
status) while linking to
the separate build and runtime logs. It also records one Git-style unified
diff artifact beside the report comparing `generatedOutputFile.txt` with the
TA-generated output reference used by the output check. Missing references,
skipped execution, unreadable inputs, and identical output are recorded as
explicit diff statuses without stopping other submissions. It clearly marks
checks that are not executed by the workspace workflow. The
legacy `<milestone> --report` flag remains a compatibility path for repository
reporting and does not use the workspace workflow.

Workspace method reporting treats a configured method as present only when the
student source contains an implementation body; declarations alone do not
satisfy the method check. Method existence remains separate from method
documentation evidence. Both sections place overall and per-class summaries
before missing and found groups, in that order. Documentation evidence is collected from the
method header (including immediately preceding header comments) and comments
inside the method body, with source line numbers rendered using the report's
existing indentation. Header comments use `(line N):` on their section label;
each body-comment block uses the same marker on the preceding line. A
subsection is omitted when it has no evidence.

The `diff-runtime-output` command reuses the reporter's generated-file
comparison logic without rebuilding or rerunning submissions. It reads each
selected `students/<submission>/generatedOutputFile.txt`, regenerates
`runtime-output.diff`, records a `diff-runtime-output` run, and archives each
artifact. `diff-output` is a compatibility alias.

The generated Markdown summaries use links relative to the document that
contains them. Submission names link to their `students/{identifier}/`
directories, and run-history entries link to their Markdown snapshots under
`runs/`; therefore moving the workspace preserves those links.

### Shared operation history

`core.run_history.record_run()` owns the lifecycle shared by
`SubmissionImporter.import_submissions()`,
`TeacherImporter.import_teacher_archive()`, `WorkspaceReporter.report()`,
`WorkspaceReporter.diff_runtime_output()`, and the standalone
`analyze-similarity` handler. Recording in the import/report/diff backends
keeps interactive invocations, CLI aliases, and Python calls equivalent.
The reporter's embedded similarity check belongs to its report run and does not
create a second history entry. Help, symlink-index commands, and the legacy
repository workflow are outside this history.

Each run receives an exclusively created timestamp/command directory. The
version-1 `run.json` schema contains `schema_version`, `run_id`, `command`,
`application_version` (read from `VERSION`), `started_at`, `finished_at`, `status`,
`options`, `submissions`, `inputs`, `artifacts`, `warnings`, and `error`.
`options` stores resolved command settings; `submissions` lists completed work,
while requested selection remains in `options`. Input records contain `path`
and `sha256`; in-workspace paths are relative to the workspace, external paths
are absolute. Artifact paths are relative to the run directory. Imports hash
their source ZIP; reports hash workspace/configuration files, teacher references,
and the metadata/source files of processed students. Standalone analysis hashes
source files from its input workspaces. These identities do not constitute full
input backups or a complete reproducibility manifest.

Runs start as `running` and finish as `completed`, `failed`, or `cancelled`.
An operation can complete with failed grading checks. Completed submissions and
their artifacts are saved incrementally, so exceptions preserve partial progress;
an in-progress student's partial files may remain only in the current workspace.
A hard process termination can leave a `running` record. Metadata and the
derived `runs/index.md` use temporary files and replacement to avoid truncated
JSON/index writes; operations within a workspace must still run sequentially.
Malformed history records produce warnings instead of disappearing silently.

History summaries are rendered at their own destination to keep relative links
correct. Archived metadata, reports, and logs are copied before a later invocation
can replace their current versions, and are linked from the run summary. The
root import and report summaries aggregate the latest known row per student;
each lists its own operation history. `import-state.json` and
`report-state.json` store the mutable aggregation state, while `runs/index.md`
lists all recorded operation types and older flat report snapshots.

Workspace schema version 3 adds the shared run directories and moves mutable
report aggregation state to `report-state.json` at the workspace root and adds
import aggregation state at `import-state.json`. New
workspaces use version 3; recorded operations upgrade older workspace metadata
in place while preserving other settings. Reporting reads the legacy
`runs/summary-state.json` only when the new state file is absent, then writes the
new location. Legacy files and links are preserved. Corrupt aggregation state
raises an error to avoid losing prior results. Older grader versions should not
write to upgraded workspaces because they do not maintain the new state location.

The [four-operation example](docs/examples/RUN_HISTORY_SCENARIO.md) is exercised
through real CLI handlers in `tests/unit/run_history_unit.py`.

Similarity analysis can combine related workspaces without copying or
modifying either one. `main.py analyze-similarity --workspace BASE
--overlay-workspace UPDATE` passes the primary workspace's `students/` area and
each overlay's `students/` area to `core.similarity.temporary_source_index()`.
The index keeps one directory per normalized submission identifier; later
roots replace matching identifiers and contribute new identifiers. The
temporary index contains only supported C/C++ source files, and the resulting
report is stored in the primary workspace. The `report` command uses the same
overlay behavior for its cohort-level similarity report while keeping grading
scope in the primary workspace.

Each generated `students/<submission>/` directory contains the student's
`src-files/`, metadata, report, `runtime-output.diff`,
`generatedOutputFile.txt` when produced, logs, rubric checklist,
and optional overrides.

The reporter compares `generatedOutputFile.txt` with the first TA-generated
output reference selected from `references/teacher/`, using the same reference
selection as the existing output check. It stores the result as
`students/<submission>/runtime-output.diff` using Git's `--no-index` unified
annotations with workspace-relative `a/` and `b/` paths. The student-side
annotation identifies `generatedOutputFile.txt`; `runtime-output.log` remains
the separate execution diagnostic. An identical
comparison is an empty artifact; skipped execution, a missing reference,
binary content, and unreadable inputs contain an explicit diagnostic comment
block. The per-run
archive stores the artifact alongside the report, and both Markdown summaries
link to the current or archived artifact as appropriate.

Runtime stdout is compared with the first TA-provided output reference under
`references/teacher/`. The result is recorded as an exact match, a
blank-line-only difference, or a manual-review difference in each summary,
along with the count of differing non-empty lines.
Case-only, whitespace-only, and combined case/whitespace differences are
accepted and identified separately.

The `generate-index-report` command calls
`core.report_index.create_report_index()` to
create relative symlinks under `<workspace>/report-index` for each
`students/<submission>/report.txt`, plus the workspace summary and similarity
report when present. Existing symlinks are refreshed; real files are never
overwritten.

The general `generate-index` command accepts one or more filepaths relative to
each submission report directory and creates relative symlinks for each
existing match. A single filepath uses `<workspace>/<filename>-index`; a
multi-file invocation uses `<workspace>/index` by default and appends each
original filename to the submission identifier to keep links distinct.
The optional `--group-by-submission` layout instead creates one directory per
submission, named by the selected identifier or mapped name, with the original
target filenames as links inside it.
Required student files are resolved from the matching student's `src-files/`
directory. The interactive command offers the standard report files and
required files recorded in submission metadata through a multi-select prompt.
For multiple interactive selections, grouping is prompted separately before
the mapped-name and extension choices.
Index commands support identifier-based or mapped-name link labels, with an
option to append the original target file extension to submission link names.
Interactive invocations expose both choices through a multi-select prompt.
The `generate-index-runtime-log` and `generate-index-buildtime-log` commands
remain shortcuts for the two log filenames, using
`<workspace>/runtime-output.log-index` and `<workspace>/build-output.log-index`.

`load_config()` validates the JSON and returns a `Config` object. `Config`
implements the mapping interface, so existing consumers can use expressions
such as `cfg["options"]["build"]`. The typed `cfg.data` property exposes the
declared `ConfigData` structure, which is composed of `TypedDict` definitions
for options, grading settings, fetching settings, extra credit, and method
definitions.

Structured manual deduction rubrics are independent workspace documents. The
`core.rubric` module parses their two-space indentation grammar into a
non-scoring rubric container, flat top-level rubric sections, nested rule
groups, and leaf rules. A section may own rules directly and/or rule groups;
each rule or group has one parent, and sections cannot nest. Section and group
aggregation expressions such as `sum(cap=20)` and
`select(1, highest_deduction)` define how deductions combine, with no
assignment-level cap. The CLI renders the source into one editable
`students/<submission>/rubric-checklist.md` and `notes.txt` per submission.
Checklists contain rule-selection checkboxes and a separate Markdown
completion task for every rubric section, allowing sections to be completed
independently in one all-sections checklist. Completion is true only when every
section task is checked. Links point directly to the source rubric; the
top-level link uses its absolute path, while rule and section links retain
rubric anchors. Grader text is kept
in `notes.txt` instead of the checklist. `generate-comments` evaluates selected checklists
and notes files, writes one `students/<submission>/comments.md` per
submission, and maintains the cumulative `comments-summary.md` and
`comments-state.json`. The summary keeps the latest row for every submission,
reports the effective deduction after caps, links to individual comments, and
links to historical generation runs. Each run archives its individual comments
under its run directory. Interactive compilation identifies incomplete
checklists and asks whether to include them; non-interactive compilation
requires the explicit `--allow-incomplete` option. An older workspace-level
`comments.md` is archived as a legacy artifact during the first new generation
run.

Rubrics may also declare expandable `auto_rule` templates. `WorkspaceReporter`
writes normalized per-submission results to
`students/<submission>/automated-findings.json`; checklist generation expands
matching templates into one compact rule line per finding. Failed automated
findings are checked by default, all findings remain visible, and a grader can
uncheck a failed rule to override only its deduction while retaining the
automated result and evidence. The rubric template supplies the generated rule
title, deduction, placeholders, and student-facing comments; reporters and
importers do not author student-facing prose.

The optional VS Code integration in `rubric-language-extension/` adds a TextMate
grammar for immediate rubric syntax coloring and launches a bundled TypeScript
language server over IPC. The server validates the editor-facing structural
grammar, publishes failures as LSP diagnostics, and supplies context-aware
completions for declaration, aggregation, condition, and student-facing comment
templates, rubric-section declarations, and section aggregations. The extension
adds paired theme-aware decorations so text after `>`
appears lighter than internal comments. Rolldown bundles the extension and
server into a standalone `.vsix`; the installed extension does not require
Python or a Grade Checker checkout. The Python parser remains authoritative for
grading and is covered by the existing parser tests.

Configuration is passed explicitly to application components. `Fetcher`,
`Build`, `Grader`, and `Reporter2` receive the configuration they need instead
of reading a mutable module-level `_config` variable. This makes separate
configuration instances possible and keeps configuration state visible in the
call graph.

The supported flags are independent and may be combined:

1. `--fetch` creates or clears the configured repository directory, finds
   matching organization repositories through the GitHub API, filters them by
   username and date, and clones them.
2. `--grade` creates a `Grader`, optionally builds each target, and is intended
   to run source checks. In the current implementation, most grading calls in
   `main.py` are commented out, so this path primarily performs a build.
3. `--report` creates `Reporter2`, processes repositories, optionally copies
   instructor files, builds and runs submissions, parses milestone-specific
   output, performs source checks, and writes one text report per repository.

The explicit workspace reporting command accepts `--code-analyzer` or the
explicit opt-out `--skip-code-analyzer`. It
compiles and runs the unchanged instructor `CodeAnalyzer.cpp` from a temporary
staging directory, supplying its hard-coded JSON filename with a temporary
source-only `inputRoot` containing one directory per student. The source index
contains only C/C++ files from each student's `src-files/`; metadata, reports,
templates, and build output are excluded. The resulting report is preserved
under `similarity-report.txt` at the workspace root.
Without an explicit path, the reporter checks the repository root for an
optional `CodeAnalyzer/CodeAnalyzer.cpp` or `CodeAnalyzer.cpp`; absence of both
leaves similarity analysis marked as not run.

The standalone `analyze-similarity` command runs `core.similarity.SimilarityAnalyzer`
against the temporary source-only index derived from `students/` and writes
`similarity-report.txt`
without rebuilding submissions or rewriting the grading summary.

## Configuration model

`core.workspace.create_workspace()` owns workspace initialization and writes
the workspace-level `workspace.json` metadata. `SubmissionImporter` is a
separate later-stage component: it preserves student-canvas-submissions under
`raw/`, creates normalized directories under `students/`, and records
provenance and warnings in `submission_metadata.json`. The importer supports
direct Canvas files, flat student ZIPs, and the preferred ZIP layout with one
top-level project directory. Source files and directly contained class- or
sequence-named UML matches are imported separately, whether those UML files
are in a UML directory or beside the project sources, while each non-preferred
layout remains flagged for manual review. Configured source and optional names
are normalized before layout detection, so Canvas numeric suffixes such as
`-1` and `-2` remain importable at a submitted ZIP root. Repeated `--submission` options filter discovered groups by
source name or normalized identifier; interactive terminal runs first ask
whether all groups should be imported and show a checklist only when needed,
while non-interactive runs import every group by default. macOS archive
metadata is ignored before layout detection.

Milestone JSON files provide the application’s dependency-injection data. The
loader maps their contents to the typed `ConfigData` structure:

- `prof`, `org`, `glob`, and `clone` control repository discovery.
- `classes` and `methods` describe the C++ interfaces expected from students.
- `options` controls copying, building, output checking, and output display.
- `grading` provides point categories.
- `extra_credit` controls optional shell-script checks.
- `fetch` controls whether the repository destination is cleared first.
- `files` lists instructor-provided files, which `Build.copy_fhs()` can add to
  a submission. During student import, rejected matches are grouped into an
  instructor-file warning and recorded in submission metadata.

## File and build layout

Fetched repositories are normally stored under:

```text
repos/{milestone}-{prof}/
```

Instructor support files are stored under:

```text
project_fhs/{milestone}-{prof}/
```

For Unix-like systems, `Build` creates a `build/` directory inside each
submission, runs CMake and Make, then executes the target discovered from
`CMakeLists.txt`. The `scripts/` directory contains shell helpers used for
file discovery and extra-credit checks.

## Current implementation boundaries

`main.py`, `config.py`, `core/build.py`, `core/fetch.py`,
`core/submission_importer.py`, `core/grader.py`, and `core/reporter2.py` form
the intended current application. `grader_v.py`,
`core/new_fetch.py`, `core/script_runner.py`, `core/spreadsheet.py`, and the
`old/` directory are experimental, obsolete, or incomplete implementations and
are not part of the normal `main.py` workflow.

The current codebase still contains API mismatches between `Reporter2`,
`Build`, and `Grader`, as well as incomplete scoring paths. These limitations
are documented in source comments and should be resolved before treating the
reporting workflow as production-ready.

# Grade Checker

## Versioning and changelogs

The current application version is stored in [`VERSION`](VERSION). User-facing changes are tracked in
[`CHANGELOG.md`](CHANGELOG.md) under `Unreleased` while development continues.

The AI maintainer is expected to update the `Unreleased` changelog as part of
normal work. It must ask before changing the application version or preparing a
numbered release. A release may contain features and bug fixes together; the
version reflects the largest user-facing impact of the combined changes.

The `workspace_version` value in generated `workspace.json` files is separate
and changes only when the workspace file layout or metadata schema changes.

## Usage
### Setup:
#### python
```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

The interactive workspace selector uses `questionary`, which is installed by
the requirements above.

### Interactive and scripted commands

Every user-facing command has an interactive equivalent. Omit the values you
want to choose through prompts; after a successful interactive run, Grade
Checker prints a shell-safe `Equivalent command` that can be copied for a
repeatable scripted run. Fully specified commands do not prompt.

This applies to workspace creation, the consolidated import workflow, reporting,
similarity analysis, report indexes, file indexes, and the runtime/buildtime
index shortcuts. Running `python3 main.py` with no arguments interactively
opens the legacy milestone workflow and asks for the milestone and operations.

Human-facing terminal output uses color when supported. Color is omitted for
redirected output and when `NO_COLOR` is set; reports, logs, and other
machine-readable files never contain terminal escape sequences.

#### env
```bash
USERNAME=${github_username}
PAT=${github_personal_access_token} # generate from github settings
ORGANIZATION=${organization_for_grading}
FETCH_DATE=${cutoff_date_to_fetch_repos_after}  # format: YYYY-MM-DD
TRIM_REPO=${xxx}
# xxx having to modify fetch date for initial submissions (and later
# resubmissions) here is awkward, but WORKS. better solution is bake the dates
# into the json config for (1) initial submission and (2) resubmission, so they
# don't need to be adjusted.
```

### fetch repos:
```bash
# xxx could add this cleanup into the infra, but that would be destructive and
# doesn't allow easy "dry" runs. either way, this should be automated into the
# infra. SOLUTION: add a "reset" to the _milestoneX.jsons
rm -rvf repos/milestone${num}-${prof}   # clear old repos
mkdir -p repos/milestone${num}-${prof} # make dir to fetch repos into
python main.py milestone${num}-${prof} -f
# xxx naming mismatch in fetch vs. reports dirs is because of changing infra
# that was hacked instead of reconciled. this should be aligned. problem lies in
# different config expansions
```

#### update to new org
update in .env and update per milestone in milestones/_milestone${num}-${prof}

### grade and report:
```bash
rm -rvf repos/milestone${num}   # clear old reports
mkdir -p repos/milestone${num}/reports
python main.py milestone${num}-${prof} -r
```

### Create a grading workspace

Initialize an empty grading workspace interactively:

```bash
python3 main.py create-workspace
```

During interactive creation, CSV files found directly in
`grading-workspaces/` are offered with an arrow-key selector. You can choose a
default, enter another file, or continue without a mapping. A selected file
is recorded as the workspace's external mapping source; it is not copied into
the workspace. For scripted creation, provide it explicitly:

```bash
python3 main.py create-workspace \
  --output grading-workspaces/milestone2 \
  --identifier-file student-identifiers.csv
```

The identifier file must have the columns
`submission_identifier,human_readable_name`. The source path is recorded in
`workspace.json`, so moving or deleting the source file requires updating the
workspace configuration or recreating the workspace.

For scripted use, provide the values as options:

```bash
python3 main.py create-workspace \
  --output grading-workspaces/milestone2 \
  --milestone milestone2-hugh
```

### Import files and submissions

After creating a workspace, start the consolidated import workflow
interactively:

```bash
python3 main.py import
```

The first arrow-key prompt selects the import object. Choose `instructor-files`
for the teacher package or `student-submissions` for Canvas submissions. The
student-submissions path then offers `multiple-canvas-submissions` for the bulk
Canvas export and `single-canvas-submission`, which is reserved for a future
implementation.

The instructor package contains the grading spreadsheet, reference solution,
expected output, student template, and other instructor reference files. The
rubric is not part of this package; users create and provide it through the
separate rubric workflow.

After the prompts are complete, the CLI prints an equivalent shell command so
the same import can be rerun quickly without interactive prompts.

When run in a terminal, use the Up/Down arrow keys to choose an existing
initialized workspace under `grading-workspaces/`, or select the custom-path
option to enter any workspace directory manually. Non-interactive terminals
use a numbered selection instead.

For scripted use:

```bash
python3 main.py import student-submissions multiple-canvas-submissions \
  --workspace grading-workspaces/milestone2 \
  --student-canvas-submissions student-canvas-submissions.zip \
  --required-file milestone2.cpp \
  --submission student_123
```

The student importer does not implicitly require or prompt for `CMakeLists.txt`.
The teacher importer copies the selected template according to the teacher ZIP's
format; student `required_files` continue to describe only files students must submit.

Repeat `--submission` to import several selected submissions. If the option is
omitted in an interactive terminal, the importer first asks whether all
submissions should be imported and displays a checklist only when the answer is
no. Non-interactive runs continue to import all submissions by default.

If an import would reuse an existing submission workspace or raw archive, the
interactive workflow lists the affected files and offers three choices: cancel
without changes, override the listed files, or add only new submissions. The
override choice archives replaced student files in that import's run history;
the add-new choice skips existing submissions and preserves a conflicting raw
archive under a new filename. Scripted runs can select a policy explicitly:

```bash
python3 main.py import student-submissions multiple-canvas-submissions \
  --workspace grading-workspaces/milestone2 \
  --student-canvas-submissions student-canvas-submissions.zip \
  --required-file milestone2.cpp \
  --existing new
```

Without `--existing`, a non-interactive conflicting import stops before any
files are changed.

The importer is also available from Python as
`core.submission_importer.SubmissionImporter`. It preserves the input ZIP under
`raw/`, creates normalized student directories under `students/`, and writes
`submission_metadata.json` beside each student's `src-files/` directory. For
structured milestones, required and optional student files are read from the
milestone configuration's `submission` section:

```json
"submission": {
  "required_files": ["HashTable.cpp", "HashTable.hpp"],
  "optional_files": ["README.md"]
}
```

The milestone's top-level `files` list and the imported teacher template
identify instructor-provided files. When a student submits one of those files, the importer leaves it out of the
normalized student workspace and emits one grouped warning listing all such
files. Other ignored files whose names contain `test` or `extra` as
separator-delimited, case-insensitive tokens are grouped into one potential
extra-credit warning. All remaining ignored files retain individual warnings
so the TA can review them selectively. For example, `extra_tests.cpp` matches,
while `contest.cpp`, `extraordinary.cpp`, and `test2.cpp` do not. The lists are
stored as `ignored_instructor_files` and `potential_extra_credit_files` in
`submission_metadata.json`; importer checklist findings expose the same lists
as the `ignored_instructor_files` and `potential_extra_credit_files` variables.

Milestone 2 supports three submission formats. Direct Canvas files are
imported with a no-ZIP warning; a ZIP with files at its archive root is
imported with a flat-layout warning; and a ZIP with one top-level project
directory is the preferred layout. Configured source files are copied to
`src-files/`, direct class- or sequence-named UML matches are copied to
`uml-diagrams/` whether they are in a project UML directory or directly beside
the project sources, and additional files are warned about. Missing or
misplaced UML files are retained as manual-review warnings in
`submission_metadata.json`; they do not prevent source grading. macOS metadata
such as `__MACOSX`, `.DS_Store`, and `._*` entries is ignored during layout
detection. Canvas-generated source and optional filenames with a numeric
suffix such as `-1` or `-2` are normalized to their configured names before
layout detection and copying, including files at a submitted ZIP's root.

Each import updates cumulative `import-summary.md` and `import-state.json` files
at the workspace root. The summary keeps the latest import status, required-file
counts, UML status, copied-file counts, and manual-review warnings for every
known submission. A `warning` value in the Import status column links directly
to that submission's detailed warning section; the Warnings column remains a
plain count. Submission names and run-history entries use relative Markdown
links.

The workspace may use an external identifier mapping with the columns
`submission_identifier,human_readable_name`. Fill in the second column to give
submissions readable names. The selected source path is recorded in
`workspace.json`; the mapping file itself is not copied. Existing workspaces
with a local `submission-identifiers.csv` continue to work. The Canvas-
generated identifier remains the stable directory and command-line key, while
user-facing import and reporting output uses the readable name when available.
When a workspace has no local mapping, Grade Checker also checks for
`submission-identifiers.csv` in the workspace's parent directory, which lets
related workspaces share one mapping.

Legacy milestones continue to support the existing single-file recovery path.

When Canvas exports multiple files submitted by the same student, the importer
groups files with the same Canvas-generated metadata prefix into one normalized
submission workspace. Internal identifiers contain only the student name and
the first numeric Canvas metadata component. The optional `[LATE]` marker,
per-file numeric metadata, and uploaded filename are ignored for that
identifier. The required file and allowed optional files are copied there;
other files are retained in the source metadata and reported as warnings.

When reporting runs, each submission receives an isolated directory under
`build-workspaces/`. The teacher template is copied there first and the
student files are overlaid afterward. Submission metadata records the teacher
files, student files, and any template files replaced by the student.

For the instructor package, provide the package and the nested student
template member:

```bash
python3 main.py import instructor-files \
  --workspace grading-workspaces/milestone2 \
  --teacher-zip teacher-materials.zip \
  --template-zip student-template.zip \
  --cmake-list CMakeLists.txt
```

The previous `import-student-canvas-submissions`, `import-submissions`,
`import-teacher-zip`, and `import-teacher` commands remain compatibility
aliases for existing scripts.

### Instructor package contents

The instructor import preserves the teacher archive under `raw/`, extracts all
other teacher files under `references/teacher/`, extracts the selected template
under `references/template/`, and writes `references/teacher_metadata.json`.
Pass `--cmake-list` with a separate local `CMakeLists.txt` source; interactive
imports prompt for it separately. That file is copied to
`references/template/CMakeLists.txt`. Template files ending in `.grader-ignore` are excluded. The importer treats the
spreadsheet, solution, expected output, and other non-template files as one
instructor package; it does not import or generate a rubric.

### Reporting

Run the workspace reporter interactively:

```bash
python3 main.py report
```

It selects an initialized workspace, prepares each submission's build
workspace at report time, and writes per-submission reports directly inside
each `students/<submission>/` directory. The summary is written to
`report-summary.md` at the workspace root and contains submission,
build, and runtime statuses plus method, method-documentation, and required-file
counts. For scripted runs, provide the workspace directly. Each reporting
command also writes a submission-only snapshot under
`runs/<timestamp>-report/summary.md`;
`report-state.json` keeps the latest known row for every submission.

For each submission, reporting runs the executable, then compares the
student-generated `build/generatedOutputFile.txt` with the first imported
TA-generated output reference under
`references/teacher/` (the existing reference-selection rule looks for output
filenames ending in `.txt`, `.log`, or `.out`). It writes a Git-style unified
diff as `students/<submission>/runtime-output.diff`, beside the complete
`runtime-output.log` execution diagnostic. The generated file is preserved as
`students/<submission>/generatedOutputFile.txt`. The per-submission report records the comparison status,
and both Markdown summaries link directly to the diff artifact. Identical
output produces an empty `.diff`; skipped execution, missing references, and
binary or unreadable comparison inputs receive explicit diagnostic content
instead of stopping the whole report. Source files are not used for this
comparison.

To regenerate only the runtime diff artifacts from existing generated output
files, without
building or rerunning submissions, use:

```bash
python3 main.py diff-runtime-output \
  --workspace grading-workspaces/milestone2
```

Repeat `--submission` to limit the command to selected normalized identifiers.
`diff-output` is also accepted as a short alias.

Generated Markdown summaries use relative links: each student name links to
that student's `students/<submission>/` directory, and the cumulative summary's
run history links to the corresponding snapshot under `runs/`. This keeps the
links working when the workspace is moved.

### Workspace run history

Open `runs/index.md` for the chronological history of student imports, teacher
imports, reports, runtime-output diffs, and standalone similarity analysis. Each operation creates
`runs/<timestamp>-<command>/` with:

- `run.json`: application version, resolved options, start/end timestamps with
  UTC offsets, outcome, completed submission identifiers, input SHA-256 hashes,
  warnings, errors, and an inventory of archived artifacts.
- `summary.md`: the result of that invocation, with links to its metadata and
  archived artifacts.
- Command-specific evidence: submission metadata for imports; reports, build
  and runtime logs, submission metadata, and similarity output for reports;
  teacher metadata or standalone similarity output for their respective commands.

The workspace-root `import-summary.md` and `report-summary.md` are cumulative
current views backed by `import-state.json` and `report-state.json`. They keep
the latest known row for each submission and link to prior run snapshots. These
current views can change; completed run artifacts are retained. A `completed` operation can
still contain failed builds, skipped checks, or import warnings. Exceptions
record a `failed` operation with the submissions completed before the error;
keyboard interruption records `cancelled`. A forcibly terminated process may
leave a `running` record. Prompt cancellation and validation errors before an
operation starts do not create a record. Help and index-generation commands are
not recorded, nor is the legacy repository-grading workflow.

Workspace schema version 3 introduces this layout. Existing workspaces are
upgraded when a recorded operation starts. On the first new report,
`runs/summary-state.json` is used if `report-state.json` does not exist; new report
state is written only to `report-state.json`. Import state is written to
`import-state.json` when imports run. Old state and flat Markdown snapshots
remain in place, and their history links are retained. Older application versions
do not maintain the new history/state layout; continue using the updated grader
after a workspace is upgraded.

History preserves results and input identities, not full input backups or an
automatic replay mechanism. Summary-table links still open current student
directories; use **Archived artifacts** for the historical report and logs.
Raw archives with the same filename can still be replaced by later imports.
Keep the original inputs if exact replay is required. Operations within one
workspace should run sequentially; concurrent updates to current state are not
supported.

See [the two-import, two-report example](docs/examples/RUN_HISTORY_SCENARIO.md).

### Manual rubric workflow

Generate one editable Markdown checklist per submission from the authoritative
rubric:

```bash
python3 main.py generate-rubric-checklists \
  --workspace grading-workspaces/milestone2 \
  --rubric grading-workspaces/milestone2/references/rubric.txt
```

Structured rubrics use a non-scoring `rubric` container and flat top-level
`rubric-section` declarations. Each section has its own deduction aggregation
and can contain rules directly, nested rule groups, or both. A section cannot
contain another section, and assignment totals are not configured on the
rubric container. For example:

```text
rubric: milestone2 | Milestone 2
  rubric-section: output | Program output | sum(cap=20)
    rule: format | Incorrect output format | deduction=2
      comment_if: applied
        > Match the required output format.
    group: test-cases | Test cases | sum
      rule: case1 | Test case 1 fails | deduction=5
        comment_if: applied
          > Test case 1 failed.
  rubric-section: documentation | Documentation | sum
    rule: missing | Documentation is incomplete | deduction=1
      comment_if: applied
        > Add the required documentation.
```

Each generated checklist includes every section. Its section-completion task
list items are separate from rule-selection checkboxes, so a grader can finish
sections independently in the same checklist. Comment generation groups
feedback under those rubric sections. The checklist is considered complete
when every section-completion item is checked.

The command writes a checklist to `students/<submission>/rubric-checklist.md`
and, when requested with `--create-notes`, a plain-text notes file at
`students/<submission>/notes.txt`. In interactive mode, the command asks
whether notes files should be created. Existing generated files are handled
with `--existing cancel`, `--existing override`, or `--existing new`; override
replaces both checklists and requested notes files.

Rubrics may define expandable automated rules. Reporting writes normalized
results to `students/<submission>/automated-findings.json`; checklist generation
expands one rubric template into a compact checklist entry for each matching
finding. Each rule entry shows its ID, title, and deduction on the first line;
the containing group's aggregation remains on the group line. The automated result and evidence appear on a nested metadata line;
other finding variables are intentionally omitted from the checklist unless a
rubric title or comment explicitly references them. Importer warning findings
provide `ignored_instructor_files` and `potential_extra_credit_files` as
comma-separated display values. Every
result is visible, failed deductions are checked
automatically, and unchecking a failed line overrides only that deduction while
retaining the original automated result and evidence. The generated comment
text still comes from the rubric template.

The repository includes a reusable Milestone 4 rubric template at
`milestones/milestone4-rubric.txt`. Copy it into the workspace as
`references/rubric.txt` before generating checklists. It covers importer
warnings, build failures, missing configured methods, and missing method
documentation using the reporter findings described in each submission report.

After all graders finish, compile the comments for every student:

```bash
python3 main.py generate-comments \
  --workspace grading-workspaces/milestone2 \
  --rubric grading-workspaces/milestone2/references/rubric.txt
```

This creates `comments-summary.md` at the workspace root, individual comments
at `students/<submission>/comments.md`, and cumulative state in
`comments-state.json`. The summary keeps the latest row for every student,
including the display name, effective total deduction after rubric caps, and a
link to that student's comments. Each generation run is also retained in the
summary's run history and in `runs/<timestamp>-generate-comments/`, including
archived copies of the generated student comments.

Compilation rejects unfinished checklists or checklists generated from a
changed rubric unless the corresponding `--allow-incomplete` or
`--allow-stale-rubric` option is supplied. When run interactively, compilation
lists unfinished checklists and asks whether to include them; declining leaves
the existing cumulative summary unchanged. If an older workspace-level
`comments.md` exists, the first new run archives it as a legacy artifact and
migrates the workspace to the summary-and-individual-comments layout.

Each individual comments file is grouped by the rubric's top-level sections.
Section and rule-group comments are indented blockquotes without deductions; rule
comments and rule-specific additional comments with positive deductions use
`> (-N)` before the comment text; zero-deduction comments omit that prefix.
Sections whose cap actually reduces the deduction use
`(capped: -N, total: -M)` to show both the effective capped deduction and the
pre-cap total; other sections use `(total: -N)`. Sections with no active
comments or rule-specific additional comments are omitted.

### VS Code rubric language support

The repository includes a standalone VS Code extension under
`rubric-language-extension/`. It highlights `rubric.txt`, `rubric.md`, and
`.rubric` files, validates the rubric grammar, and provides completion snippets.
It also provides hierarchical document symbols and folding ranges, so VS Code
Sticky Scroll, Outline, breadcrumbs, and code folding understand rubric
sections, groups, and rules.
Invalid syntax appears as an editor diagnostic on the relevant source line.

Build and install the self-contained extension:

```bash
cd rubric-language-extension
npm install
npm run package
code --install-extension rubric-language-0.1.0.vsix
```

For extension development, open this repository in VS Code and press `F5` using
**Run Grade Checker Rubric Extension**. The launch configuration uses the
TypeScript language server from `rubric-language-extension/` and does not need
Python or a project virtual environment.

The extension server is written in TypeScript and bundled with Rolldown, so the
installed `.vsix` has no Python runtime or Grade Checker checkout requirement.
The TextMate grammar is in `rubric-language-extension/syntaxes/`, and the
extension offers snippets for rubrics, rubric sections, groups, rules,
conditional comments, aggregations, and student-facing comment templates.

### Submission report contents

Each `students/<submission>/` directory contains `src-files/`, metadata,
reports, a `runtime-output.diff` artifact, logs, a rubric checklist, and
optional overrides for that student.

The reporter compares `generatedOutputFile.txt` with the first TA-provided
output reference in `references/teacher/`. The summary records whether it is
an `exact match`, differs only by empty lines, or requires `manual review`.
It also reports the number of differing substantive lines; empty-line-only
differences count as zero.
Case-only, whitespace-only, and combined case/whitespace differences are
accepted and listed separately in the comparison column.

```bash
python3 main.py report --workspace grading-workspaces/milestone2
```

To report one normalized submission from a scripted run:

```bash
python3 main.py report \
  --workspace grading-workspaces/milestone2 \
  --submission student01
```

Repeat `--submission` to report a selected group of submissions.

To create a directory of convenient symlinks to the generated reports:

```bash
python3 main.py generate-index-report
```

The command interactively selects an initialized workspace when
`--workspace` is omitted. For scripted use, provide the workspace explicitly:

```bash
python3 main.py generate-index-report \
  --workspace grading-workspaces/milestone2
```

This creates `report-index/` by default, with one link per submission report
plus links to `report-summary.md` and `similarity-report.txt` when those files exist.
Links are relative, so the workspace can be moved. Re-running the command
refreshes existing symlinks and does not overwrite real files.
Use `--name-by mapped` to use `submission-identifiers.csv` display names for
submission links. Add `--include-extension` to append the original target
extension to each link name.

The general index command accepts one or more file or directory paths relative
to each student's directory:

```bash
python3 main.py generate-index rubric-checklist.md \
  --workspace grading-workspaces/milestone2
```

It can also be supplied with `--file` (or `--filepath`). With no filepath, the
interactive command offers standard report files (`report.txt`, both logs,
`rubric-checklist.md`, `comments.md`, `notes.txt`, and `overrides.json`), directories found in student submissions
(such as `src-files/` and `uml-diagrams/`), and configured required student
submission files. Required student files are linked from each student's
`src-files/` directory.
Repeat `--file` to index multiple paths in one directory. For a multi-file
index, links use names such as `student01-rubric-checklist.md` and
`student01-overrides.json` so the targets remain distinct. The default output
directory for a multi-file index is `index/`.
Pass `--group-by-submission` to put those links under directories instead,
such as `index/student01/rubric-checklist.md` and `index/student01/overrides.json`.
The directory name follows `--name-by identifier` or `--name-by mapped`.
When selecting files interactively, grouping is asked in its own prompt before
the mapped-name and extension options.
All index commands accept `--name-by identifier` (the default) or
`--name-by mapped`. Add `--include-extension` when link names should include
the original target extension, such as `Ada Lovelace.cpp` or
`Ada Lovelace.txt`.
When these flags are omitted in an interactive terminal, an arrow-navigable
checklist lets you independently select mapped names and extension appending.

The previous specialized log commands remain available as shortcuts:

```bash
python3 main.py generate-index-runtime-log \
  --workspace grading-workspaces/milestone2
python3 main.py generate-index-buildtime-log \
  --workspace grading-workspaces/milestone2
```

These create `runtime-output.log-index/` and `build-output.log-index/` by
default, respectively, with one link per submission. The aliases
`generate-index-runtime` and `generate-index-buildtime` are also supported.
Use `--output` to choose a different index directory.

These create `runtime-log-index/` and `buildtime-log-index/` by default,
respectively, with one link per submission. The aliases
`generate-index-runtime` and `generate-index-buildtime` are also supported.
The general command defaults to `index/`. Use `--output` to choose a different
index directory.

When `report` is run without `--workspace`, the interactive workflow asks
whether to report all submissions or select one or more from the workspace.
Reporting all submissions is the default.

The reporter first looks for an optional `CodeAnalyzer/CodeAnalyzer.cpp` or
`CodeAnalyzer.cpp` in the root of the grader repository. If it is not present,
similarity analysis is recorded as not run. An explicit path can also be
provided:

```bash
python3 main.py report \
  --workspace grading-workspaces/milestone2 \
  --code-analyzer /path/to/CodeAnalyzer
```

Use `--skip-code-analyzer` in a scripted run when similarity analysis should
be disabled explicitly.

To run only the similarity analyzer, without rebuilding submissions or
rewriting `report-summary.md`, use:

```bash
python3 main.py analyze-similarity \
  --workspace grading-workspaces/milestone2 \
  --code-analyzer /path/to/CodeAnalyzer
```

The standalone command writes `similarity-report.txt` at the primary workspace
root and discovers the repository's default `CodeAnalyzer.cpp` when
`--code-analyzer` is omitted. To combine an original-submission workspace with
resubmissions or additional submissions, repeat `--overlay-workspace`; later
overlays replace matching normalized submission identifiers and add new ones:

```bash
python3 main.py analyze-similarity \
  --workspace grading-workspaces/originals \
  --overlay-workspace grading-workspaces/resubmissions \
  --code-analyzer /path/to/CodeAnalyzer
```

The report records the workspaces in precedence order. The same
`--overlay-workspace` option is available on `report`; it changes only the
similarity-analysis input, while per-submission grading reports remain scoped
to the primary workspace. In the interactive workflow, available sibling
workspaces are selected with an arrow-key multi-select; a custom path can also
be entered.

Each submission report directory includes an editable `rubric-checklist.md` for
the grader's manual rule checks, plus a plain-text `notes.txt` file for overall
TA notes. The checklist's top-level source link uses the absolute path to the
authoritative rubric, which contains the reusable comment templates. Rule and
section links retain anchors into the rubric.
The generated `report.txt` contains automated findings and
evidence, including file-header, configured-method, and method-documentation
details, GTest/extra-credit configuration status, and output-check status.
Configured methods require an implementation body in the student source; a
declaration without a body does not satisfy the method check. Method and
method-documentation findings are summarized before their listings and grouped
into missing entries followed by found entries. Method documentation evidence shows
the source line numbers for the method header and any comments inside the
method body; header sections use `(line N):` on the section label and body
comment blocks use the same marker on the preceding line. Empty evidence
subsections are omitted. Full build and runtime output remain available in the
linked log files.
Run `generate-comments` after all checklists are complete to create the
per-student comments and cumulative `comments-summary.md`. Structured
corrections belong in `overrides.json`.

Console output and reports show the absolute workspace path once as a path
prefix; paths inside the workspace are then displayed as `<workspace-path>/...`.
Workspace-selection prompts display discovered workspaces as angle-bracketed
paths relative to the current directory (for example,
`<grading-workspaces/milestone2>`) and explain
that `<workspace-path>/` refers to the selected workspace root.

Use the explicit workspace reporting command for new invocations. Without a
workspace, it presents the available grading workspaces as a
keyboard-navigable selection prompt:

```bash
python3 main.py report
```

For scripted runs, provide the workspace directly:

```bash
python3 main.py report --workspace grading-workspaces/milestone2
```

The older `python3 main.py milestone2-hugh --report` form remains supported for
existing scripts. Running `python3 main.py` interactively also supports the
legacy fetch, grade, and report workflow and prints its equivalent command when
it completes.

### To run all tests:
```bash
python -m tests.<type_of_test>.run  # General
python -m tests.unit.run    # Specific example
```

### To run specific tests:
```bash
python -m tests.<type_of_test>.<test_name>  # General
python -m tests.unit.shell_unit # Specific example
```

## Organization
* `root`
  * `main.py` - Main entry point.
  * `main.ps1` - Bootstrapping for Windows setup.
  * `config.py` - Reads in Grade Checker's configuration file and handles
                  different grading configurations.
  * `core`
    * `build.py` - Cross platform CXX project auto-building.
    * `shell.py` - Cross platform shell. Most notably, handles git bash on
                   Windows to call bash scripts.
    * `file_processor.py` - Iterator for different file collections.
    * `grader.py` - Main driver for Grade Checker; handles "grading".
    * `rubric.py` - Parses structured deduction rubrics and renders checklists.
    * `reporter2.py` - Aggregates build and grading results and writes reports.
    * `new_fetch.py` - Incomplete alternative fetcher retained for experiments.
  * `tools`
    * `util.py` - Global utility functions.
  * `scripts` - Bash scripts for things that can be done easier with UNIX shell.
    * `check-ec.sh` - Check for extra credit, specified by the following
                      parameters: `--smart_ptrs`, `--templates`, or `--gtest`.
    * `check-static.sh` - Check for static or globals.
    * `check-stl.sh` - Check for usage of the CXX STL.
    * `check-for.sh` - Checks for provided arguments.
    * `find_hpp.sh` - Search for `.hpp` files of a class, accounting for
                      different file naming conventions.
    * `find_cpp.sh` - Search for `.cpp` files of a class, accounting for
                      different file naming conventions.
  * `milestones` - JSON configuration files Grade Checker parses in for each
                   milestone's configuration.
  * `_milestoneX` - Each milestone's configuration file.

## Architecture

See [ARCHITECTURE.md](ARCHITECTURE.md) for the component diagram, command flow,
configuration model, file layout, and current implementation boundaries.

See [docs/GRADING_WORKFLOW.md](docs/GRADING_WORKFLOW.md) for the grading
context, TA workflow, application requirements, edge cases, and open design
decisions.

See [docs/RUBRIC_GRAMMAR.md](docs/RUBRIC_GRAMMAR.md) for the structured manual
deduction rubric grammar, aggregation rules, conditional comments, and
generated checklist workflow. The example source rubric, linked guidance, and
editable per-submission checklist are in [docs/examples](docs/examples).

## TODO
 * m3 onwards has a master _milestoneX.json schema change to allow for multiple
   files. refactor previous milestones to use new multiple file schema
 * decide on a cmake (current that floats around is stable), and stick to it.
   should be distributed with student files. target platform is windows w/
   visual studio, so cmake is unsupported. HOWEVER, grade_checker is run on
   *nix, so baking the *nix cmake file with the student files, then using that
   should be what's done

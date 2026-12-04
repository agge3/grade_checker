# Changelog

All notable changes to Grade Checker are documented here. Commit references
are included so each summarized entry can be traced back to the repository
history.

Version boundaries:

- v2.0 begins at `ce5e296`.
- v2.1 begins at `5905f9d`.
- v2.2 begins at `2c315bd`.

## [Unreleased]

Changes for the next release are recorded here as work is completed. The AI
maintainer must not move these entries into a numbered release or change
`VERSION` without asking for approval.

### Added

- Added flat top-level rubric sections with section-level deduction
  aggregations, independent checklist completion markers, and section-grouped
  generated comments. The rubric container no longer caps the assignment total.

- Restored rubric-language completion templates for automated `auto_rule`
  declarations and their `source`, `check`, and `for` metadata keywords.

- Added the legacy `--cmake-file` compatibility option to student imports.

- Added hierarchical rubric document symbols and folding ranges to the VS Code
  language server, enabling Sticky Scroll, Outline, breadcrumbs, and folding
  for groups, rules, and automated rules.

- Added a self-contained `rubric-language-extension/` VS Code extension with a
  TypeScript rubric language server, bundled diagnostics and completions, and
  `.vsix` packaging that does not require Python or a Grade Checker checkout.
- Added a reusable Milestone 4 automated rubric template covering import
  warnings, build failures, missing configured methods, and missing method
  documentation.
- Added expandable automated rubric rules that generate per-finding checklist
  entries from reporter results, including method existence and documentation
  checks. Failed findings are checked by default, while the original result
  and evidence remain visible when a TA overrides the deduction.

### Changed

- Rubric checklist entries now hide rule identifiers and show deductions as
  parenthesized negative values before rule titles.

- Migrated structured rubrics in the m3, m3-revision, and m4 grading workspaces
  to `rubric` and `rubric-section` declarations, recording local modification
  and migration timestamps in source comments.

- Rubric checklists now use an absolute path for the top-level source-rubric
  link, while rule and section links retain their anchors.

- Added generated per-student `comments.md` files to the interactive standard
  choices for `generate-index`.

- Changed `generate-comments` to write individual per-student comment files
  and a cumulative `comments-summary.md` table with effective deductions,
  student links, comment links, and retained run history. Older aggregate
  `comments.md` output is archived during migration.

- Student imports no longer implicitly require or prompt students for
  `CMakeLists.txt`; teacher imports accept templates without it and classify
  extracted template files as instructor-owned student-import inputs.

- Teacher imports now collect a separate CMakeLists source path through the
  `--cmake-list` option or an interactive prompt, then add that file to the
  imported template.

- Student submission imports now group ignored instructor-provided files and
  potential extra-credit files into separate warnings, retain individual
  warnings for other ignored files, and expose the grouped filename lists to
  importer checklist findings.

- Interactive comment compilation now prompts before including incomplete
  checklists; non-interactive compilation remains strict unless
  `--allow-incomplete` is supplied.

- Rubric checklist generation now offers explicit notes-file creation and
  importer-style cancel, override, or create-only-missing handling for
  existing checklists and requested `notes.txt` files.

- Rubric checklist rule entries now show the rule ID, title, and deduction on
  the primary line; group aggregations remain on group lines, while automated
  results and evidence are rendered on a separate nested line.
- Rubric group declarations now have local identifiers, and leaf rule IDs are
  scoped by their full group path (for example, `overall.output.missing`).
- Rubric checklists now use linked rule identifiers and contain only
  selection/completion checkboxes; blank student, submission, and additional
  comment fields were removed.
- Rubric checklist and comment generation no longer creates the derived
  `references/rubric-comments.md` guidance file; outputs link to the source
  rubric instead.
- Import-summary `warning` status values now link directly to the detailed
  manual-review warning sections for the affected submissions.
- Student submission imports now preflight existing workspaces and raw archives,
  explain affected files, and support cancel, override-with-history, or
  add-new-only handling.
- Consolidated import entry points under `import instructor-files` and
  `import student-submissions multiple-canvas-submissions`, with interactive
  object/source selectors and a visible placeholder for the future
  `single-canvas-submission` workflow. The previous long import commands remain
  compatibility aliases.
- Workspace-selection prompts now show discovered workspaces as
  angle-bracketed paths relative to the current directory and explain the
  `<workspace-path>/` workspace alias.
- Interactive equivalent commands now use the active Python interpreter,
  including virtual-environment interpreters, instead of assuming `python3`.
- Compiled rubric comments are now grouped by top-level rubric sections, with
  indented `> (-N)` prefixes for rule comments and `(capped: -N, total: -M)` or
  `(total: -N)` deduction summaries in section headings. The capped form is
  used only when the cap reduces the deduction, empty sections are omitted, and
  comments follow their section headings directly.
- Configured workspace methods now count only when the student source contains
  an implementation body; declarations, pure virtual methods, defaulted
  methods, and deleted methods no longer satisfy method-existence checks.

### Fixed

- Zero-deduction rubric comments no longer render a misleading `(-0)` prefix.

- Fixed student-import filename normalization treating files with different
  extensions, such as `.h` and `.cpp`, as duplicate submissions.
- Restored TextMate syntax highlighting for three-field groups and expandable
  automated rubric declarations (`auto_rule`, metadata fields, and
  `create_rule`); added extension regression coverage for supported rubric
  declaration keywords.

### Deprecated

### Removed

### Breaking

- Rubric validation now requires every leaf rule to include at least one
  student-facing `comment_if` template; updated the Milestone 3 rubric and
  generated guidance to supply title-based comments where needed.

## [2.4.0] - 2026-10-20

### Added

- Added shared workspace run history for student imports, teacher imports,
  reports, and standalone similarity analysis, including resolved settings,
  input hashes, archived evidence, and failure/partial-progress records.
- Added a worked example and regression coverage for two import/report cycles.
- Added overlay workspaces for combined similarity analysis, allowing later
  resubmissions to replace matching normalized submissions while preserving
  original-only and additional submissions.
- Added a documented structured rubric grammar with nested aggregation caps,
  mutually exclusive selections, conditional comments, deduction calculation,
  and generated Markdown checklists.
- Added `generate-rubric-checklists` and `generate-comments` commands for
  completing per-submission Markdown checklists and compiling comments after
  grading.
- Added per-submission Git-style `runtime-output.diff` artifacts to the
  workspace `report` command and a standalone `diff-runtime-output` command.
  Each artifact compares captured student stdout with the imported
  TA-generated output, links from Markdown summaries, and records explicit
  diagnostics for skipped execution, missing references, binary content, and
  unreadable comparisons.
- Added a local VS Code rubric-language extension with TextMate syntax
  highlighting and parser-backed LSP diagnostics for rubric source files.
- Added context-aware VS Code completion snippets for rubric declarations,
  aggregations, conditional comments, and student-facing comment templates.


### Changed

- Made `>` the only marker for student-facing rubric comment templates; `//`
  and block comments are now treated as internal TA notes and excluded from
  generated student-facing comments.
- Rubric indentation now accepts one tab per level, including valid mixed
  tab-and-space indentation.
- Student-facing comment text after `>` now uses a lighter theme-aware gray
  than internal `//` and block comments in the VS Code extension.
- Import summaries now accumulate the latest status for every known submission,
  matching report-summary behavior with persisted import state and run-history
  links.
- Workspace schema version 3 stores each operation in its own run directory
  and moves cumulative reporting state to `report-state.json`, preserving
  existing history and using the legacy state on the first new report.
- Updated rubric examples to use per-submission checklists as the combined
  grading record, with relative links to rubric guidance and space for
  student-specific and overall TA comments.
- Rubric source comments now support `//`, `/* ... */`, and JSDoc-style
  `/** ... */` syntax; Markdown `#` remains reserved for generated checklists.
- Replaced automatically generated per-submission `notes.md` files with the
  rubric checklist as the combined manual grading record.
- Moved submission-level notes out of the rubric checklist into a per-student
  `notes.txt` file, while preserving rule-specific comments in the checklist.
- Updated workspace reports to summarize methods and method documentation
  before listing them, group missing entries before found entries, and show
  line-numbered method-header and method-body documentation evidence.

### Fixed

- Runtime-output comparisons now use each student's generated
  `generatedOutputFile.txt` instead of captured executable stdout; stdout is
  retained separately as an execution diagnostic.

- Fixed structured student imports dropping class and sequence UML files placed
  directly beside the project source files.
- Fixed structured student imports dropping configured source and optional files
  with Canvas numeric suffixes such as `-1` and `-2` at a submitted ZIP root.
- Report history now rejects malformed cumulative state instead of silently
  discarding prior results.
- Teacher archives already stored in the workspace's `raw/` directory can be
  imported without attempting to copy the file onto itself.
- Reporting honors an explicit similarity-analysis skip even when the workspace
  has a configured analyzer, keeping recorded options consistent with execution.

### Deprecated

### Removed

### Breaking

## [2.3.0] - 2026-10-13

### Added

- Added an AI-managed versioning workflow with approval-gated releases.
- Added relative links from generated Markdown summaries to submission
  directories and reporting-run snapshots.
- Added parent-directory fallback for shared student identifier mappings.

### Changed

- Updated workspace and project documentation for ongoing version tracking.
- Added interactive equivalents and copyable CLI output to existing commands,
  with terminal-aware color for human-facing command output.

### Fixed

- Fixed the import command's equivalent CLI output so importing all
  submissions does not emit redundant individual `--submission` options.
- Prevented Canvas late markers from leaking into normalized submission
  directory names.

### Deprecated

### Removed

### Breaking

## [2.2.0] - 2026-10-13

### Added

- Added student names to TA notes and highlighted the supplied template in
  reports (`31ab6d1`).
- Added directory targets and multi-file support to the report index generator
  (`c87d662`, `bb6d5b6`).
- Added support for importing all submissions or selecting individual
  submissions (`31c5d1b`).

### Changed

- Updated Milestone 2 configuration files (`ac971ce`).
- Updated external student identifier mappings (`ea0e6a5`).

### Fixed

- Fixed reporter method-header discovery (`2c315bd`).

## [2.1.0] - 2026-09-28

### Added

- Added runtime-output comparison flags for case and whitespace differences
  (`5905f9d`).
- Added structured Milestone 2 submission and UML importing (`fae7f9f`).
- Added import summaries for student submissions (`4570c57`).
- Added human-readable student identifier mappings (`1a59ecc`).
- Added mapped-name and extension options for generated report indexes
  (`e06a15e`).

### Changed

- Unified student submissions and reports in the workspace model (`6161328`).
- Improved handling of multi-file submissions (`6417bc4`).
- Renamed the legacy summary output to `report-summary.md` (`e221f5b`).
- Improved report command-line output and summary formatting
  (`21c58d4`, `47bf43f`).
- Improved method search behavior (`4b55509`).

## [2.0.0] - 2026-09-14

### Added

- Redesigned the milestone configuration system (`ce5e296`).
- Added the grading workflow design and documented decisions for submission
  layouts, teacher files, extra files, reports, manual review, late work, and
  changing grading rules (`199ec2e`, `9cd181f`, `02ded90`, `89b2b5e`,
  `c545b70`, `89f689c`, `fcc641a`, `78165ae`).
- Added the code-analyzer design and integrated code-analyzer support into the
  grading workflow (`6f95a0c`, `f42aba0`).
- Added grading workspace creation and a submission importer with interactive
  and command-line workflows (`5a355a0`, `f395766`, `59a9f85`, `705efa2`,
  `501d32d`, `4e5e7dc`, `9b586de`).
- Added copyable commands after interactive operations (`c60cb05`).
- Added teacher archive and template importing plus workspace reporting
  (`f879944`, `1284bac`, `6240d2b`, `3e8f1fd`, `de9a02b`).
- Added report formatting, single-submission reporting, and improved path
  display (`735809d`, `7cd04f7`, `ed2a684`, `c41a5cf`, `130e928`).
- Added report indexes, interactive index generation, generic file indexing,
  and submission report links (`9e339c5`, `43e9af9`, `9319a8d`, `66f0b40`).
- Added runtime output diffing and cumulative report summaries (`8041fbd`,
  `c28b265`).

### Changed

- Improved report messages for student ZIP submissions (`aee5668`).
- Improved method and file-header formatting, report summaries, Markdown
  output, and console output (`3b46862`, `1c32460`, `bcfbb40`, `f0b45ac`,
  `24741a7`).
- Updated architecture and project-agent documentation (`31bf772`, `da30b29`).

### Fixed

- Fixed importing submission files with numeric filename suffixes (`3a24849`).

### Removed

- Excluded generated code-analyzer files from version control (`68dc022`).

# Grade Checker Project Instructions

## Project context

This repository contains a Python command-line grader for C++ code
submissions. The main workflow is coordinated by `main.py` and uses the modules
under `core/`, shared helpers under `tools/`, shell utilities under `scripts/`,
and milestone configuration files under `milestones/`.

## Before making changes

- Inspect the relevant source, configuration, tests, and call sites first.
- Preserve existing user changes and avoid modifying unrelated files.
- Treat `main.py`, `config.py`, `core/`, `tools/`, `scripts/`, and
  `ARCHITECTURE.md` as the active project areas.
- Treat `old/`, `grader_v.py`, and clearly marked prototypes as legacy unless
  the task explicitly targets them.

## Python conventions

- Use 4-space indentation and readable snake_case names.
- Prefer `pathlib.Path` for new filesystem path handling.
- Use Python typing whenever practical, including type hints for function
  parameters, return values, attributes, and important local data structures.
- Prefer precise types such as `list[str]`, `dict[str, int]`, unions, enums,
  `TypedDict`, `Protocol`, and type aliases over vague types.
- Avoid `Any` unless the value is genuinely unknowable or dynamically shaped;
  document why it is necessary when used.
- Keep type annotations consistent with the project’s supported Python version.
- Add a Sphinx-style docstring to every function you create, including private
  helper functions.
- Each new function docstring must explain, in code-agnostic terms, what the
  function is intended to accomplish and how it should be used.
- Each new function docstring must document every parameter with `:param
  name:`, including expected meaning and relevant constraints.
- Document the result with `:return:` when the function returns a value, and
  document expected failures with `:raises:` when applicable.
- Keep docstrings focused on behavior, inputs, outputs, and usage rather than
  narrating implementation details line by line.
- Add docstrings to new public classes when practical.
- Prefer small, focused functions over expanding monolithic workflows.
- Do not introduce global mutable state when a passed configuration object will
  work.
- Use context managers for files and other resources.
- Do not silently ignore invalid input; raise a useful exception or report a
  clear warning.

## Shell conventions

- Quote paths and user/configuration-derived values.
- Use arrays for command arguments rather than unsafe string concatenation.
- Check the exit status of build, copy, fetch, and grading commands.
- Avoid destructive commands unless they are explicitly required and their
  target is validated.
- Make scripts work from any working directory by resolving paths relative to
  the script or repository root where appropriate.

## Grader-specific rules

- Keep `Build`, `Grader`, `Fetcher`, and `Reporter2` constructor signatures and
  call sites consistent.
- Keep the milestone JSON schema documented when it changes.
- Do not award points based only on substring matches when a more precise check
  is practical.
- Ensure missing files, failed builds, disabled checks, and empty submissions
  have explicit behavior.
- Keep scoring separate from report formatting.
- Make report paths consistent with the repository input layout.

## CLI interaction and output policy

- Every user-facing command, including legacy commands and command aliases,
  must have an interactive equivalent. Interactive mode must be usable from a
  terminal without requiring the user to preassemble every required argument;
  it should collect the same choices represented by the command-line options.
- Interactive and non-interactive execution must share the same underlying
  command behavior so that the two forms remain equivalent. Keep interactive
  prompts out of non-interactive or redirected runs unless the command
  explicitly documents a deterministic fallback.
- After a successful interactive command completes, print a complete,
  copyable CLI equivalent that includes the selected values and all relevant
  non-default options. Build this command from argument tokens and shell-quote
  user- or configuration-derived values; do not reconstruct it with unsafe
  string interpolation. Do not print a misleading equivalent after
  cancellation or failure.
- Use color in human-facing command output whenever the destination supports
  it. Detect terminal capability and respect `NO_COLOR` or an equivalent
  opt-out; never emit ANSI escape sequences into redirected output,
  machine-readable files, reports, or logs. Use consistent colors for shared
  meanings such as success, informational output, warnings, errors, paths,
  and headings.
- Keep command results, interactive prompts, CLI-equivalent output, and
  machine-readable report data separate. Add tests covering interactive
  selection, equivalent-command reconstruction, TTY and non-TTY output, and
  color opt-out behavior whenever a command is added or changed.

## Versioning and changelog workflow

- Treat `VERSION` as the single source of truth for the current application
  version.
- The project is currently on the v2.2 line. For historical classification,
  v2.0 contains commits before
  `5905f9d025fdc33a7f21d5ff437f78768270912f`, v2.1 contains that commit through
  the commit before `2c315bda4c13a62924eb2c4c8bc75c4d47c2ec73`, and v2.2 starts
  at `2c315bda4c13a62924eb2c4c8bc75c4d47c2ec73`.
- Treat `CHANGELOG.md` as the running record of user-visible changes. Add
  completed work to its `Unreleased` section during the same change that
  introduces it.
- Do not silently change `VERSION`, move entries out of `Unreleased`, or create
  a release tag. At the end of a change that affects behavior, explicitly tell
  the user the current version, summarize the pending unreleased changes, and
  ask whether this is a good release point.
- When the user approves a release, select the version from the overall impact
  of the release rather than the order in which work was done:
  - increment the major number for incompatible CLI, workspace, report, or
    grading behavior;
  - increment the minor number for a new feature or meaningful workflow
    improvement;
  - increment the patch number for corrections, documentation-only changes,
    or internal changes that do not alter the user workflow.
- If a release mixes feature work and bug fixes, use the highest applicable
  impact (normally a minor release) and record both kinds of changes under
  their appropriate changelog headings.
- When a release is approved, update `VERSION`, move the `Unreleased` entries
  into a dated version section, and recreate an empty `Unreleased` section.
  Creating a Git tag remains a separate action that requires explicit user
  approval.
- Keep the existing `workspace_version` in `workspace.json` separate from the
  application version. Change it only when the on-disk workspace schema
  changes.

## Documentation conventions

- Keep architecture documentation in `ARCHITECTURE.md`.
- Keep user-facing setup and usage instructions in `README.md`.
- Whenever a change affects architecture, configuration, public APIs,
  workflows, directory layout, or user-facing behavior, update the relevant
  documentation in the same change.
- Keep `ARCHITECTURE.md` synchronized with component names, data flow,
  configuration flow, and API relationships.
- Keep `README.md` synchronized with setup and usage behavior.
- Review documentation for references to renamed or removed files, functions,
  classes, and commands before finishing.
- Treat stale documentation as an incomplete task.
- Use Markdown headings with a blank line before their content.
- Prefer concise explanations, diagrams, and examples where they clarify the
  workflow.
- Document known limitations with a clear explanation rather than leaving only
  ambiguous comments such as `xxx` or `TODO`.
## Testing and verification

- Run the relevant unit tests after code changes.
- Run `python3 -m py_compile` or an equivalent syntax check for changed Python
  files.
- Run `git diff --check` before finishing.
- Report tests that could not run, including missing dependencies or known
  legacy test/API mismatches.
- Do not claim a fix is verified if only static inspection was performed.

## Change discipline

- Make the smallest change that satisfies the request.
- Do not rewrite working code solely for stylistic reasons.
- When documenting a bug without fixing it, use a nearby `BUG:` comment that
  explains the actual failure and affected behavior.
- Summarize changed files and verification results in the final response.

## Definition of done

- Code conventions were followed.
- New functions have type hints and Sphinx-style docstrings.
- Related documentation was updated when behavior or structure changed.
- Relevant tests or syntax checks were run.
- `git diff --check` passes.
- The final response identifies changed documentation files.

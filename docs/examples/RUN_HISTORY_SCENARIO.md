# Two imports and two reports

This scenario uses fictional submissions and executes the real import and report
commands. The generated workspace is
`grading-workspaces/run-history-example/`; open its
[history index](../../grading-workspaces/run-history-example/runs/index.md).
The example workspace is local generated data and is not committed to Git.

| Order | Operation | Submissions processed | Result |
| --- | --- | --- | --- |
| 1 | Import batch 1 | `alice_101`, `bob_102` | Both imported; Bob's unexpected attachment is recorded as a warning. |
| 2 | Report all | `alice_101`, `bob_102` | First reporting snapshot and two cumulative rows. |
| 3 | Import batch 2 | `carol_103` | A new import snapshot; the root import summary now describes Carol. |
| 4 | Report Carol | `carol_103` | Second reporting snapshot contains Carol; cumulative reporting retains all three students. |

All four operations complete. This example intentionally has no teacher template,
so build and runtime checks are **skipped**, and similarity analysis is explicitly
disabled. It demonstrates history retention without requiring a compiler or
pretending those checks passed.

## Commands represented by the example

The workspace and its two fixture ZIPs under `raw/` are prepared first. These are
the four commands executed against them (from the repository root):

```bash
python3 main.py import student-submissions multiple-canvas-submissions \
  --workspace grading-workspaces/run-history-example \
  --student-canvas-submissions grading-workspaces/run-history-example/raw/batch-1.zip \
  --required-file submission.cpp --optional-file README.md \
  --submission alice_101 --submission bob_102

python3 main.py report \
  --workspace grading-workspaces/run-history-example --skip-code-analyzer

python3 main.py import student-submissions multiple-canvas-submissions \
  --workspace grading-workspaces/run-history-example \
  --student-canvas-submissions grading-workspaces/run-history-example/raw/batch-2.zip \
  --required-file submission.cpp --optional-file README.md --submission carol_103

python3 main.py report \
  --workspace grading-workspaces/run-history-example \
  --submission carol_103 --skip-code-analyzer
```

The importer rejects existing student directories. Use a fresh workspace when
recreating this scenario; do not replay its imports over the generated example.
The fixture helper `create_example_scenario(Path(...))` in
`tests/unit/run_history_unit.py` prepares a fresh workspace and executes all four
operations, and the regression test verifies the resulting artifacts and links.

## What to inspect

- [Run history](../../grading-workspaces/run-history-example/runs/index.md): all
  four operations, each linked to its own summary and archived evidence.
- [Latest import](../../grading-workspaces/run-history-example/import-summary.md):
  Carol only. Alice and Bob remain in the first import's historical summary.
- [Cumulative report](../../grading-workspaces/run-history-example/report-summary.md):
  all three students, with links to the two reporting runs.
- [Reporting state](../../grading-workspaces/run-history-example/report-state.json):
  three latest-result rows and two reporting-history entries.

Each run's `run.json` records its application version, resolved options, input
hashes, timestamps, outcome, completed submissions, warnings, and artifact paths.
Report runs retain their own copies of reports and logs even when the current
student files are later replaced. Historical summaries distinguish links to
current student directories from links to **Archived artifacts**.

Run history is evidence of previous operations, not a full backup or automatic
replay system. Retain exact source archives and configurations separately when
full reproducibility is needed.

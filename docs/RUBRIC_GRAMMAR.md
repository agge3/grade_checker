# Structured Rubric Grammar

This document defines the rubric format used by Grade Checker for structured
manual deductions. A rubric is an indented tree: groups combine child
deductions, and rules identify individual student issues.

The authoritative rubric should live in the grading workspace. A Markdown
checklist is generated for each submission as the grader's editable manual
grading record. It links to generated rubric guidance for the reusable comment
templates; changing the grading rules still requires changing the source rubric.

## Design rules

- Use two spaces or one tab for each indentation level. Mixed tabs and spaces
  are accepted when their combined width is an even number of spaces.
- The document must contain one root group.
- A group contains child groups, child rules, and optional comments.
- A rule is a leaf deduction and must contain at least one student-facing
  comment template.
- Deduction values are non-negative magnitudes. deduction=2 means subtract
  2 points.
- A group aggregation controls how its child deductions combine.
- A cap is part of the aggregation, such as sum(cap=20).
- A comment is feedback text, not another scoring level.
- Group and rule identifiers are local to their immediate scope. A rule's
  absolute identifier concatenates every ancestor group ID and its own ID with
  `.`; for example, `overall.output.missing`.
- The same stable local identifiers should be reused when a rubric is updated.
- Automated rule templates can expand into one visible checklist rule per
  reporter or importer finding.

## Grammar

Group declarations use this form:

~~~text
group: IDENTIFIER | TITLE | AGGREGATION
~~~

Supported aggregations are:

~~~text
sum
sum(cap=20)
select(1, highest_deduction)
~~~

sum adds every applied child deduction. sum(cap=N) adds every child deduction
and limits the result to N. select(N, highest_deduction) applies at most N
child deductions, selecting the largest deductions first. A select group
therefore represents mutually exclusive or limited-choice rules without
requiring another scoring category.

Group IDs must be non-empty and may not contain `.`. Leaf deductions use this
form:

For compatibility with older rubrics, the former `group: TITLE | AGGREGATION`
form remains accepted; such legacy groups contribute no identifier component.
New rubrics should always use the three-field form above.

~~~text
rule: IDENTIFIER | TITLE | deduction=N
~~~

The identifier should name one observable issue, for example OF-03-EXTRA.
Different rules may have the same deduction amount; their identifiers and
titles distinguish the issues.

## Automated rule templates

Automated rules keep the check implementation in the reporter or importer and
keep deduction policy and student-facing wording in the rubric. A template can
expand once for every matching finding:

~~~text
auto_rule: MISSING-METHOD | A method is missing
  source: reporter
  check: method.exists
  for: required_methods
  create_rule: MISSING-METHOD-{method.key} | Missing {method.signature} | deduction=1
    comment_if: applied
      > Missing {method.qualified_name}
~~~

`source` and `check` select normalized automated findings; `for` documents the
collection being expanded. Each finding creates a concrete checklist rule.
Placeholders such as `{method.key}`, `{method.signature}`, and
`{method.qualified_name}` are substituted from finding values. Failed findings
are checked by default, while passing findings remain visible and unchecked.
The checkbox controls only whether the deduction applies, so unchecking a
failed finding records a TA override without erasing the original automated
result or its evidence.

Finding metadata is also available through `{finding.id}`, `{finding.key}`,
`{finding.source}`, `{finding.check}`, and `{finding.status}`. `{finding.key}`
is normalized for use in a generated rule identifier, while `{finding.id}`
retains the original identifier for display or evidence.
Importer warning findings also provide the comma-separated values
`{ignored_instructor_files}` and `{potential_extra_credit_files}` when those
lists were detected during submission import.

## Conditional comments

Comments are children of the group or rule to which they belong. Groups may
contain comments, and every rule must contain at least one student-facing
comment template. Student-facing comment templates use `>` as their canonical
marker:

~~~text
comment_if: CONDITION
  > Comment template text.
~~

Internal TA notes use `//`, `/* ... */`, or JSDoc-style block comments and are
ignored by student-facing guidance and compiled comments. They may appear
before declarations, after declarations, or inside a `comment_if` block:

~~~text
comment_if: applied
  // Internal note for the TA; it is not shown to students.
  > A one-line student-facing template.

comment_if: selected
  /**
   * Internal grading note.
   */
  > A selected-rule student-facing template.
~~~

Supported conditions are:

- applied: the rule was applied.
- selected: the rule was selected by a select group.
- any_child_applied: at least one child deduction was applied after the
  group's aggregation rules were resolved.

Comments outside a `comment_if` block are ignored, so source notes may be
placed before declarations or after declarations on the same line. The `#`
marker is not part of the rubric grammar and belongs to the generated Markdown
student checklist. A comment may contain placeholders such as {expected},
{actual}, or {component} for the grader to fill in.
A `comment_if` block must contain at least one `>` line; a block containing
only internal notes has no student-facing template and is invalid. A rule with
no student-facing `comment_if` block is also invalid.

## Canonical example

~~~text
group: overall | Overall Program Output | sum(cap=50)
  comment_if: any_child_applied
    > The overall program output incurred one or more deductions.

  group: test-cases | Test Cases Failed | sum
    comment_if: any_child_applied
      > One or more required test cases failed.

    rule: O-TC1 | Test case 1 produces an incorrect result | deduction=10
      comment_if: applied
        > Test case 1: expected {expected}; observed {actual}.

    rule: O-TC2 | Test case 2 produces an incorrect result | deduction=10
      comment_if: applied
        > Test case 2: expected {expected}; observed {actual}.

  group: output-format | Output Format | sum(cap=20)
    comment_if: any_child_applied
      > The program output did not follow the required format.

    group: format-conflict | Format Conflict | select(1, highest_deduction)
      rule: OF-01 | Required component is missing | deduction=2
        comment_if: selected
          > Missing required component: {component}.

      rule: OF-02 | Component has an incorrect value | deduction=1
        comment_if: selected
          > {component} was {actual}; expected {expected}.

      rule: OF-03 | Component has an incorrect format | deduction=1
        comment_if: selected
          > {component} used {actual_format}; expected {required_format}.
~~~

For this example, the output deduction is:

~~~text
test_case_deduction = sum(applied test-case rules)
format_deduction = sum(applied format rules, cap=20)
overall_deduction = sum(test_case_deduction, format_deduction, cap=50)
~~~

## Checklist generation and comment compilation

The reusable functions are `core.rubric.calculate_deduction`,
`core.rubric.render_rubric_guidance`, `core.rubric.render_rubric_checklist`,
and `core.rubric.render_compiled_comments`. `calculate_deduction` accepts the
parsed root group and the identifiers of applied leaf rules, then recursively
applies the declared aggregations and caps.

Run the workflow from the repository root with:

```bash
python3 main.py generate-rubric-checklists \
  --workspace grading-workspaces/milestone2 \
  --rubric grading-workspaces/milestone2/references/rubric.txt \
  --create-notes
```

This writes an editable `students/<submission>/rubric-checklist.md` and, when
`--create-notes` is supplied, a plain-text `students/<submission>/notes.txt`
for each selected submission. The checklist
contains standard Markdown checkboxes, a completion marker, relative links to
the guidance, and rule metadata. Each rule's first line contains its ID, title,
deduction; the containing group's aggregation remains on the group line.
Automated findings are shown on a nested metadata line. The metadata line contains only the automated result and
evidence; other finding variables are omitted. Submission-level notes are
entered in `notes.txt`. The generated source digest prevents
comments from being compiled against a changed rubric accidentally.

After every grader has completed the checklists, compile the student comments:

```bash
python3 main.py generate-comments \
  --workspace grading-workspaces/milestone2 \
  --rubric grading-workspaces/milestone2/references/rubric.txt
```

The command requires every selected checklist to be marked complete and to
match the current rubric. In interactive mode, the command lists incomplete
checklists and asks whether to include them; non-interactive runs require
`--allow-incomplete` for that exception. Use `--allow-stale-rubric` only when
intentionally reviewing a checklist generated from an older rubric. The
the command writes one `students/<submission>/comments.md` file per selected
submission and maintains the cumulative `comments-summary.md` and
`comments-state.json` at the workspace root. The summary retains the latest
row for every student, shows the effective total deduction after caps, and
links to each student's individual comments. Per-run summaries and archived
comment files are retained under `runs/`. The per-submission checklists and
`notes.txt` files remain the sources of manual grading decisions and comments.
Compiled comments are grouped by the rubric root's immediate child groups.
Group-level comments are rendered as indented blockquotes without deductions;
rule-level and rule-specific additional comments use `> (-N)` before the
comment text. A section heading reports both the effective capped deduction and
the pre-cap total only when its cap reduces the deduction; otherwise it reports
the total:
sections with no active comments or rule-specific additional comments are
omitted.

~~~text
## Program output (capped: -50, total: -55)
  > The output section had one or more issues.
    > (-3) Missing end of table message
~~~

## VS Code editing support

The repository includes a local VS Code extension in `vscode-rubric/`. It
provides syntax coloring for rubric declarations and sends open or changed
documents to `tools/rubric_language_server.py`. The server calls the same
`core.rubric.parse_rubric()` function used by Grade Checker and reports parser
errors as editor diagnostics. It also provides completion snippets for groups,
rules, conditional comments, aggregations, and `>` student-facing comment
templates. Student-facing text after `>` is rendered in a lighter gray than
internal `//` and block comments. See the setup instructions in the main
`README.md` before launching the extension development host.

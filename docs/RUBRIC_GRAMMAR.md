# Structured Rubric Grammar

This document defines the rubric format used by Grade Checker for structured
manual deductions. A rubric is an indented tree: groups combine child
deductions, and rules identify individual student issues.

The authoritative rubric should live in the grading workspace. A Markdown
checklist is generated for each submission as the grader's editable manual
grading record. It links to generated rubric guidance for the reusable comment
templates; changing the grading rules still requires changing the source rubric.

## Design rules

- Use exactly two spaces for each indentation level.
- The document must contain one root group.
- A group contains child groups, child rules, and optional comments.
- A rule is a leaf deduction and may contain optional comments.
- Deduction values are non-negative magnitudes. deduction=2 means subtract
  2 points.
- A group aggregation controls how its child deductions combine.
- A cap is part of the aggregation, such as sum(cap=20).
- A comment is feedback text, not another scoring level.
- The same stable rule identifier should be reused when a rubric is updated.

## Grammar

Group declarations use this form:

~~~text
group: TITLE | AGGREGATION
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

Leaf deductions use this form:

~~~text
rule: IDENTIFIER | TITLE | deduction=N
~~~

The identifier should name one observable issue, for example OF-03-EXTRA.
Different rules may have the same deduction amount; their identifiers and
titles distinguish the issues.

## Conditional comments

Comments are children of the group or rule to which they belong. Their text
uses familiar source-code comment tokens:

~~~text
comment_if: CONDITION
  // Comment template text.
~~

Block comments and JSDoc comments may contain one or more template lines:

~~~text
comment_if: applied
  /* A one-line template. */

comment_if: selected
  /**
   * A multiline template.
   * The leading JSDoc asterisks are removed.
   */
~~~

Supported conditions are:

- applied: the rule was applied.
- selected: the rule was selected by a select group.
- any_child_applied: at least one child deduction was applied after the
  group's aggregation rules were resolved.

Comments outside a `comment_if` block are ignored, so source notes may be
placed before declarations or after declarations on the same line. The `#`
marker is not part of the rubric grammar; it belongs to the generated Markdown
student checklist. A comment may contain placeholders such as {expected},
{actual}, or {component} for the grader to fill in.

## Canonical example

~~~text
group: Overall Program Output | sum(cap=50)
  comment_if: any_child_applied
    // The overall program output incurred one or more deductions.

  group: Test Cases Failed | sum
    comment_if: any_child_applied
      // One or more required test cases failed.

    rule: O-TC1 | Test case 1 produces an incorrect result | deduction=10
      comment_if: applied
        // Test case 1: expected {expected}; observed {actual}.

    rule: O-TC2 | Test case 2 produces an incorrect result | deduction=10
      comment_if: applied
        // Test case 2: expected {expected}; observed {actual}.

  group: Output Format | sum(cap=20)
    comment_if: any_child_applied
      // The program output did not follow the required format.

    group: Format Conflict | select(1, highest_deduction)
      rule: OF-01 | Required component is missing | deduction=2
        comment_if: selected
          // Missing required component: {component}.

      rule: OF-02 | Component has an incorrect value | deduction=1
        comment_if: selected
          // {component} was {actual}; expected {expected}.

      rule: OF-03 | Component has an incorrect format | deduction=1
        comment_if: selected
          // {component} used {actual_format}; expected {required_format}.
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
  --rubric grading-workspaces/milestone2/references/rubric.txt
```

This writes the reusable guidance to
`references/rubric-comments.md` and an editable
`students/<submission>/rubric-checklist.md` for each selected submission. The
checklist contains standard Markdown checkboxes, a completion marker, relative
links to the guidance, additional comments for each selected rule, and an
`Overall TA Notes` section. The generated source digest prevents comments from
being compiled against a changed rubric accidentally.

After every grader has completed the checklists, compile the student comments:

```bash
python3 main.py generate-comments \
  --workspace grading-workspaces/milestone2 \
  --rubric grading-workspaces/milestone2/references/rubric.txt
```

The command requires every selected checklist to be marked complete and to
match the current rubric. Use `--allow-incomplete` or `--allow-stale-rubric`
only when intentionally reviewing an exception. The aggregate output is
`comments.md` at the workspace root, while the per-submission checklists remain
the source of manual grading decisions and student-specific comments.

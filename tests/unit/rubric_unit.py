"""Tests for structured rubric parsing, aggregation, and rendering."""

import unittest

from core.rubric import (
    Aggregation,
    RubricGroup,
    aggregate_deductions,
    calculate_deduction,
    evaluate_rubric,
    parse_completed_checklist,
    parse_rubric,
    render_compiled_comments,
    render_rubric_checklist,
    render_rubric_guidance,
)


RUBRIC_TEXT = """\
group: Overall Program Output | sum(cap=50)
  comment_if: any_child_applied
    > The overall program output incurred one or more deductions.
  group: Test Cases Failed | sum
    rule: TC-01 | Test case 1 fails | deduction=10
      comment_if: applied
        > Expected {expected}; observed {actual}.
  group: Output Format | sum(cap=20)
    group: Format Conflict | select(1, highest_deduction)
      rule: OF-01 | Missing component | deduction=2
        comment_if: selected
          > Missing component: {component}.
      rule: OF-02 | Wrong value | deduction=1
        comment_if: selected
          > Wrong value for {component}: {actual}; expected {expected}.
"""


class RubricTests(unittest.TestCase):
    """Verify the structured rubric grammar and checklist renderer."""

    def test_scopes_rule_ids_by_group_path(self) -> None:
        """Build absolute rule IDs from local group and rule identifiers."""
        rubric_text = """\
group: overall | Overall | sum
  group: output | Output | sum
    rule: missing | Missing output | deduction=2
      comment_if: applied
        > Explain the missing output.
  group: documentation | Documentation | sum
    rule: missing | Missing documentation | deduction=1
      comment_if: applied
        > Explain the missing documentation.
"""
        rubric = parse_rubric(rubric_text)

        self.assertEqual(rubric.identifier, "overall")
        self.assertEqual(rubric.children[0].identifier, "output")
        output_rule = rubric.children[0].children[0]
        documentation_rule = rubric.children[1].children[0]
        self.assertEqual(output_rule.identifier, "overall.output.missing")
        self.assertEqual(
            documentation_rule.identifier,
            "overall.documentation.missing",
        )
        self.assertEqual(
            calculate_deduction(rubric, {"overall.output.missing"}),
            2,
        )

        checklist = render_rubric_checklist(rubric_text, "rubric.md")
        self.assertIn("[**overall.output.missing**]", checklist)
        self.assertIn("[**overall.documentation.missing**]", checklist)

    def test_rubric_sections_render_independent_completion_markers(self) -> None:
        """Track completion per top-level section in one complete checklist."""
        rubric_text = """\
rubric: assignment | Assignment
  rubric-section: implementation | Implementation | sum(cap=4)
    rule: missing | Missing implementation | deduction=3
      comment_if: applied
        > Add the implementation.
  rubric-section: extra | Extra credit | sum
    rule: note | Extra credit reviewed | deduction=0
      comment_if: applied
        > Extra credit reviewed.
"""
        checklist = render_rubric_checklist(rubric_text, "rubric.txt")
        self.assertIn(
            "- [ ] Section complete <!-- RUBRIC-SECTION: assignment.implementation -->",
            checklist,
        )
        self.assertIn(
            "- [ ] Section complete <!-- RUBRIC-SECTION: assignment.extra -->",
            checklist,
        )

        partly_complete = parse_completed_checklist(
            checklist.replace(
                "- [ ] Section complete <!-- RUBRIC-SECTION: assignment.implementation -->",
                "- [x] Section complete <!-- RUBRIC-SECTION: assignment.implementation -->",
            )
        )
        self.assertFalse(partly_complete.complete)
        self.assertEqual(
            partly_complete.completed_section_ids,
            {"assignment.implementation"},
        )

        complete = parse_completed_checklist(
            checklist
            .replace("- [ ] Section complete", "- [x] Section complete")
            .replace(
                "[ ] [**assignment.implementation.missing**]",
                "[x] [**assignment.implementation.missing**]",
            )
        )
        self.assertTrue(complete.complete)
        self.assertEqual(len(complete.section_ids), 2)
        comments = render_compiled_comments(
            rubric_text,
            complete,
            "Ada Lovelace",
            "checklist.md",
            "rubric.txt",
        )
        self.assertIn("## Implementation (total: -3)", comments)
        self.assertIn("(-3) Add the implementation.", comments)

    def test_rubric_sections_cannot_nest(self) -> None:
        """Reject a section declaration nested inside another rubric section."""
        rubric_text = """\
rubric: assignment | Assignment
  rubric-section: parent | Parent | sum
    rubric-section: child | Child | sum
      rule: issue | Issue | deduction=1
        comment_if: applied
          > Explain the issue.
"""
        with self.assertRaisesRegex(ValueError, "cannot contain another section"):
            parse_rubric(rubric_text)

    def test_parse_preserves_groups_rules_and_comments(self) -> None:
        """Parse the example tree with its aggregation and comment metadata."""
        rubric = parse_rubric(RUBRIC_TEXT)

        self.assertEqual(rubric.title, "Overall Program Output")
        self.assertEqual(rubric.aggregation, Aggregation("sum", cap=50))
        self.assertEqual(len(rubric.comments), 1)
        self.assertIsInstance(rubric.children[0], RubricGroup)
        self.assertEqual(rubric.children[0].title, "Test Cases Failed")

    def test_aggregate_applies_caps_after_summing(self) -> None:
        """Limit a capped sum only after all applicable deductions are added."""
        aggregation = Aggregation("sum", cap=20)

        self.assertEqual(aggregate_deductions(aggregation, [10, 10, 5]), 20)

    def test_select_chooses_the_largest_allowed_deductions(self) -> None:
        """Apply only the configured number of mutually exclusive rules."""
        aggregation = Aggregation(
            "select",
            count=1,
            selection="highest_deduction",
        )

        self.assertEqual(aggregate_deductions(aggregation, [1, 3, 2]), 3)

    def test_calculate_deduction_composes_nested_caps_and_selection(self) -> None:
        """Apply the parent cap after combining test and format deductions."""
        rubric = parse_rubric(RUBRIC_TEXT)

        self.assertEqual(
            calculate_deduction(rubric, {"TC-01", "OF-01", "OF-02"}),
            12,
        )

    def test_render_guidance_and_editable_checklist(self) -> None:
        """Render linked guidance and an editable per-submission record."""
        guidance = render_rubric_guidance(
            RUBRIC_TEXT,
            "rubric.txt",
        )
        checklist = render_rubric_checklist(
            RUBRIC_TEXT,
            "../../references/rubric-comments.md",
            "Ada Lovelace",
            "a" * 64,
            source_rubric_path="/work/references/rubric.txt",
        )

        self.assertIn("# Rubric Guidance", guidance)
        self.assertIn("When `applied`:", guidance)
        self.assertIn("# Rubric Checklist — Ada Lovelace", checklist)
        self.assertIn("> [Source rubric](/work/references/rubric.txt)", checklist)
        self.assertIn("<!-- RUBRIC-SHA256: " + "a" * 64 + " -->", checklist)
        self.assertIn("[**OF-01**](../../references/rubric-comments.md#of-01)", checklist)
        self.assertIn("Overall notes: [notes.txt](notes.txt)", checklist)
        self.assertIn("[ ] [**OF-01**]", checklist)
        self.assertIn("deduction `2`", checklist)
        self.assertNotIn("OF-01**](../../references/rubric-comments.md#of-01) Missing component — deduction `2` — aggregation", checklist)
        self.assertNotIn("Additional comment:", checklist)
        self.assertNotIn("Student:", checklist)
        self.assertNotIn("Submission:", checklist)
        self.assertNotIn("## Overall TA Notes", checklist)

    def test_parse_completed_checklist_and_compile_comments(self) -> None:
        """Parse checked rules and compile active plus grader-entered comments."""
        checklist = render_rubric_checklist(
            RUBRIC_TEXT,
            "../../references/rubric-comments.md",
            "Ada Lovelace",
            "a" * 64,
        )
        checklist = (
            checklist.replace("- [ ] Section complete", "- [x] Section complete")
            .replace("[ ] [**TC-01**]", "[x] [**TC-01**]")
            .replace("[ ] [**OF-01**]", "[x] [**OF-01**]")
        )
        checklist = checklist.replace(
            "Test case 1 fails — deduction `10`\n",
            "Test case 1 fails — deduction `10`\n"
            "  - Additional comment: observed wrong value\n",
        )
        parsed = parse_completed_checklist(checklist)
        self.assertTrue(parsed.complete)
        self.assertEqual(parsed.applied_rule_ids, {"TC-01", "OF-01"})
        self.assertEqual(parsed.additional_comments["TC-01"], "observed wrong value")
        self.assertEqual(parsed.overall_notes, "")

        evaluation = evaluate_rubric(parse_rubric(RUBRIC_TEXT), set(parsed.applied_rule_ids))
        self.assertEqual(evaluation.deduction, 12)
        self.assertEqual(evaluation.selected_rule_ids, {"TC-01", "OF-01"})
        compiled = render_compiled_comments(
            RUBRIC_TEXT,
            parsed,
            "Ada Lovelace",
            "checklist.md",
            "guidance.md",
            "Final review complete.",
        )
        self.assertIn("observed wrong value", compiled)
        self.assertIn("Final review complete.", compiled)
        self.assertNotIn("OF-02 —", compiled)

    def test_compiled_comments_use_sections_and_capped_summaries(self) -> None:
        """Group compiled comments by root sections with deduction prefixes."""
        rubric_text = """\
group: Root | sum
  group: Output | sum(cap=3)
    comment_if: any_child_applied
      > Output section summary.
    rule: R-01 | Missing output | deduction=2
      comment_if: applied
        > Explain the missing output.
    rule: R-02 | Wrong output | deduction=2
      comment_if: applied
        > Explain the wrong output.
  group: Documentation | sum
    rule: R-03 | Missing documentation | deduction=1
      comment_if: applied
        > Explain the missing documentation.
"""
        checklist_text = (
            render_rubric_checklist(rubric_text, "guidance.md")
            .replace("- [ ] Section complete", "- [x] Section complete")
            .replace("[ ] [**R-01**]", "[x] [**R-01**]")
            .replace("[ ] [**R-02**]", "[x] [**R-02**]")
        )
        checklist_text = checklist_text.replace(
            "Missing output — deduction `2`\n",
            "Missing output — deduction `2`\n"
            "  - Additional comment: Specific grader detail\n",
        )
        checklist = parse_completed_checklist(checklist_text)

        compiled = render_compiled_comments(
            rubric_text,
            checklist,
            "Ada Lovelace",
            "checklist.md",
            "guidance.md",
            "Final review complete.",
        )

        self.assertIn(
            "## Output (capped: -3, total: -4)",
            compiled,
        )
        self.assertIn("  > Output section summary.", compiled)
        self.assertIn("    > (-2) Explain the missing output.", compiled)
        self.assertIn("    > (-2) Explain the wrong output.", compiled)
        self.assertIn("    > (-2) Specific grader detail", compiled)
        self.assertNotIn("(-3) Output section summary.", compiled)
        self.assertNotIn("## Documentation (total: -0)", compiled)
        self.assertIn("## Output (capped: -3, total: -4)\n  >", compiled)
        self.assertIn("## Overall TA Notes\nFinal review complete.", compiled)

        below_cap_checklist = parse_completed_checklist(
            render_rubric_checklist(rubric_text, "guidance.md").replace(
                "[ ] [**R-01**]", "[x] [**R-01**]"
            )
        )
        below_cap_compiled = render_compiled_comments(
            rubric_text,
            below_cap_checklist,
            "Ada Lovelace",
            "checklist.md",
            "guidance.md",
            "Final review complete.",
        )
        self.assertIn("## Output (total: -2)", below_cap_compiled)
        self.assertNotIn("## Output (capped:", below_cap_compiled)

    def test_compiled_comments_omit_zero_deduction_prefixes(self) -> None:
        """Render zero-deduction comments without a misleading ``(-0)`` prefix."""
        rubric_text = """\
group: Root | sum
  rule: R-00 | Informational note | deduction=0
    comment_if: applied
      > This note does not deduct points.
"""
        checklist_text = render_rubric_checklist(
            rubric_text, "rubric.md"
        ).replace("[ ] [**R-00**]", "[x] [**R-00**]")

        compiled = render_compiled_comments(
            rubric_text,
            parse_completed_checklist(checklist_text),
            "Ada Lovelace",
            "checklist.md",
            "rubric.md",
        )

        self.assertIn("> This note does not deduct points.", compiled)
        self.assertNotIn("(-0)", compiled)

    def test_select_evaluation_retains_only_selected_rule_comments(self) -> None:
        """Use the highest selected deduction when mutually exclusive rules overlap."""
        rubric = parse_rubric(RUBRIC_TEXT)
        evaluation = evaluate_rubric(rubric, {"OF-01", "OF-02"})

        self.assertEqual(evaluation.deduction, 2)
        self.assertEqual(evaluation.selected_rule_ids, {"OF-01"})

    def test_rejects_invalid_comment_text(self) -> None:
        """Reject a comment block that uses the checklist hash marker."""
        invalid = """\
group: Root | sum
  rule: R-01 | An issue | deduction=1
    comment_if: applied
      # This belongs to the generated student checklist, not the rubric.
"""

        with self.assertRaisesRegex(ValueError, "must start with >"):
            parse_rubric(invalid)

    def test_rejects_rule_without_student_facing_comment(self) -> None:
        """Reject a leaf rule that has no student-facing comment template."""
        rubric_text = "group: Root | sum\n  rule: R-01 | An issue | deduction=1\n"

        with self.assertRaisesRegex(ValueError, "must include at least one"):
            parse_rubric(rubric_text)

    def test_supports_greater_than_student_facing_comments(self) -> None:
        """Parse the canonical greater-than comment-template marker."""
        rubric_text = """\
group: Root | sum
  rule: R-01 | An issue | deduction=1
    comment_if: applied
      > Explain the issue to the student.
"""

        rubric = parse_rubric(rubric_text)
        rule = rubric.children[0]

        self.assertEqual(rule.comments[0].lines, ("Explain the issue to the student.",))

    def test_expands_automated_rule_templates_and_defaults_failures_checked(self) -> None:
        """Expand one method template into visible pass and fail rules."""
        rubric_text = """\
group: Root | sum
  auto_rule: MISSING-METHOD | A method is missing
    source: reporter
    check: method.exists
    for: required_methods
    create_rule: MISSING-METHOD-{method.key} | Missing {method.signature} | deduction=1
      comment_if: applied
        > Missing {method.qualified_name}
"""
        findings = [
            {
                "id": "method.exists:A",
                "source": "reporter",
                "check": "method.exists",
                "status": "pass",
                "values": {
                    "method.key": "A",
                    "method.signature": "A()",
                    "method.qualified_name": "C::A",
                },
                "evidence": ["report.txt"],
            },
            {
                "id": "method.exists:B",
                "source": "reporter",
                "check": "method.exists",
                "status": "fail",
                "values": {
                    "method.key": "B",
                    "method.signature": "B()",
                    "method.qualified_name": "C::B",
                },
                "evidence": ["report.txt"],
            },
        ]

        checklist = render_rubric_checklist(
            rubric_text, "rubric.txt", automated_findings=findings
        )

        self.assertIn("[**MISSING-METHOD-A**]", checklist)
        self.assertIn(
            "deduction `1`\n"
            "  - Auto rule: status=`PASS`; "
            "evidence=[report.txt](report.txt)",
            checklist,
        )
        self.assertIn("[x] [**MISSING-METHOD-B**]", checklist)
        self.assertIn("Auto rule: status=`FAIL`; evidence=[report.txt](report.txt)", checklist)
        self.assertNotIn("method.key=", checklist)
        self.assertNotIn("method.signature=", checklist)
        self.assertNotIn("method.qualified_name=", checklist)

        parsed = parse_completed_checklist(
            checklist.replace("[x] [**MISSING-METHOD-B**]", "[ ] [**MISSING-METHOD-B**]")
        )
        self.assertEqual(parsed.applied_rule_ids, frozenset())
        compiled = render_compiled_comments(
            rubric_text,
            parsed,
            "Ada Lovelace",
            "checklist.md",
            "rubric.txt",
            automated_findings=findings,
        )
        self.assertIn("Calculated rubric deduction (audit only): -0", compiled)
        self.assertNotIn("Missing C::B", compiled)

    def test_supports_line_block_and_jsdoc_comments(self) -> None:
        """Ignore internal comments while retaining student-facing templates."""
        rubric_text = """\
// A source comment before the rubric.
/* A block source comment. */
/** A JSDoc source comment. */
group: Root | sum // A trailing source comment.
  /* Another source comment. */
  rule: R-01 | An issue | deduction=1
    comment_if: applied
      // Internal line comment.
      /* Inline block template. */
      /**
       * Internal JSDoc note.
       */
      > Student-facing template.
"""

        rubric = parse_rubric(rubric_text)
        rule = rubric.children[0]
        self.assertNotIsInstance(rule, RubricGroup)
        self.assertEqual(len(rule.comments), 1)
        self.assertEqual(
            rule.comments[0].lines,
            (
                "Student-facing template.",
            ),
        )
        guidance = render_rubric_guidance(rubric_text, "rubric.txt")
        self.assertIn("Student-facing template.", guidance)
        self.assertNotIn("Internal line comment.", guidance)
        self.assertNotIn("Internal JSDoc note.", guidance)

    def test_supports_tabs_as_indentation_levels(self) -> None:
        """Treat one tab as one two-space rubric indentation level."""
        rubric_text = """\
group: Root | sum
\tgroup: Output | sum
\t\trule: R-01 | Missing output | deduction=2
\t\t\tcomment_if: applied
\t\t\t\t> Missing output.
"""

        rubric = parse_rubric(rubric_text)

        self.assertIsInstance(rubric.children[0], RubricGroup)
        self.assertEqual(rubric.children[0].title, "Output")
        self.assertEqual(rubric.children[0].children[0].identifier, "R-01")

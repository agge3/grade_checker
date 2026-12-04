import test from "node:test";
import assert from "node:assert/strict";
import { validateRubric } from "../dist/parser.js";

const valid = `group: Root | sum
  rule: R-01 | Missing output | deduction=2
    comment_if: applied
      > Missing output.
`;

const sectioned = `rubric: assignment | Assignment
  rubric-section: output | Output | sum(cap=5)
    rule: missing | Missing output | deduction=2
      comment_if: applied
        > Explain the missing output.
`;

test("accepts a valid rubric", () => {
  assert.deepEqual(validateRubric(valid), []);
});

test("accepts flat top-level rubric sections", () => {
  assert.deepEqual(validateRubric(sectioned), []);
});

test("rejects nested rubric sections", () => {
  const diagnostics = validateRubric(sectioned.replace(
    "  rubric-section: output | Output | sum(cap=5)",
    "  rubric-section: output | Output | sum(cap=5)\n    rubric-section: nested | Nested | sum",
  ));
  assert.equal(diagnostics.length, 1);
  assert.match(diagnostics[0].message, /cannot contain another section/);
});

test("reports malformed indentation", () => {
  const diagnostics = validateRubric("group: Root | sum\n rule: R-01 | Missing output | deduction=2\n");
  assert.equal(diagnostics.length, 1);
  assert.equal(diagnostics[0].line, 1);
  assert.match(diagnostics[0].message, /indentation/);
});

test("requires student-facing comments", () => {
  const diagnostics = validateRubric("group: Root | sum\n  rule: R-01 | Missing output | deduction=2\n");
  assert.equal(diagnostics.length, 1);
  assert.match(diagnostics[0].message, /student-facing comment/);
});

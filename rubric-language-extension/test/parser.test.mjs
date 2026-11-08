import test from "node:test";
import assert from "node:assert/strict";
import { validateRubric } from "../dist/parser.js";

const valid = `group: Root | sum
  rule: R-01 | Missing output | deduction=2
    comment_if: applied
      > Missing output.
`;

test("accepts a valid rubric", () => {
  assert.deepEqual(validateRubric(valid), []);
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

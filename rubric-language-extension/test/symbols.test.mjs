import test from "node:test";
import assert from "node:assert/strict";
import { rubricFoldingRanges, rubricSymbols } from "../dist/symbols.js";

const source = `group: Root | sum
  group: Methods | sum
    rule: R-01 | Missing method | deduction=1
      comment_if: applied
        > Missing method.
`;

const sectioned = `rubric: assignment | Assignment
  rubric-section: output | Output | sum
    group: details | Details | sum
      rule: R-01 | Missing method | deduction=1
        comment_if: applied
          > Missing method.
`;

test("builds nested rubric document symbols", () => {
  const symbols = rubricSymbols(source);
  assert.equal(symbols[0].name, "Root");
  assert.equal(symbols[0].children[0].name, "Methods");
  assert.equal(symbols[0].children[0].children[0].name, "Missing method");
  assert.deepEqual(
    [symbols[0].range.start.line, symbols[0].range.end.line],
    [0, 4],
  );
});

test("includes rubric sections in document symbols and folding", () => {
  const symbols = rubricSymbols(sectioned);
  assert.equal(symbols[0].name, "Assignment");
  assert.equal(symbols[0].children[0].name, "Output");
  assert.equal(symbols[0].children[0].children[0].name, "Details");
  assert.equal(rubricFoldingRanges(sectioned).length, 4);
});

test("keeps an incomplete single-line declaration range valid", () => {
  const symbols = rubricSymbols("group: Root | sum");
  assert.equal(symbols[0].range.end.character, symbols[0].selectionRange.end.character);
});

test("builds folding ranges for nested declarations", () => {
  assert.deepEqual(
    rubricFoldingRanges(source).map(({ startLine, endLine }) => [startLine, endLine]),
    [[0, 4], [1, 4], [2, 4]],
  );
});

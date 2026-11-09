import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const grammar = JSON.parse(
  readFileSync(join(here, "../syntaxes/rubric.tmLanguage.json"), "utf8"),
);

test("TextMate grammar covers every automated rubric declaration", () => {
  const serialized = JSON.stringify(grammar.repository);
  for (const keyword of ["auto_rule", "source", "check", "for", "create_rule"]) {
    assert.match(
      serialized,
      new RegExp(`\\b${keyword}\\b`),
      `missing TextMate coverage for ${keyword}`,
    );
  }
});

test("TextMate grammar supports both group declaration forms", () => {
  const groupPatterns = grammar.repository.group.patterns;
  assert.equal(groupPatterns.length, 2);
  assert.match(groupPatterns[0].match, /group/);
  assert.match(groupPatterns[1].match, /group/);
  assert.match(groupPatterns[0].match, /highest_deduction/);
});

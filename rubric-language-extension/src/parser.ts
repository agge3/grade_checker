export type Diagnostic = {
  line: number;
  message: string;
};

type Entry = { indent: number; content: string; line: number };

const INDENT = 2;
const COMMENT_TEXT = "__rubric_comment_text__:";

/** Validate the structural grammar used by Grade Checker rubric files. */
export function validateRubric(source: string): Diagnostic[] {
  try {
    const entries = readEntries(source);
    if (entries.length === 0) throw new Error("Rubric is empty.");
    if (entries[0].indent !== 0) {
      throw new Error("The root rubric declaration must start at indentation 0.");
    }
    const next = parseNode(entries, 0, 0, true);
    if (next !== entries.length) {
      throw new Error(`Unexpected rubric content on line ${entries[next].line}.`);
    }
    return [];
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    const match = message.match(/(?:line|rubric line) ([1-9]\d*)/i);
    const line = match ? Math.min(Number(match[1]) - 1, Math.max(0, source.split(/\r?\n/).length - 1)) : firstContentLine(source);
    return [{ line, message }];
  }
}

function readEntries(source: string): Entry[] {
  const entries: Entry[] = [];
  let inBlockComment = false;
  let commentIndent: number | undefined;
  for (const [index, raw] of source.split(/\r?\n/).entries()) {
    const line = index + 1;
    const match = raw.match(/^[ \t]*/)?.[0] ?? "";
    const indent = [...match].reduce((sum, char) => sum + (char === "\t" ? 2 : 1), 0);
    if (!inBlockComment && indent % INDENT !== 0) {
      throw new Error(`Rubric indentation on line ${line} must use two-space levels or tabs.`);
    }
    let content = raw.slice(match.length).trim();
    if (!content) continue;
    if (inBlockComment) {
      const close = content.indexOf("*/");
      if (close < 0) continue;
      inBlockComment = false;
      content = content.slice(close + 2).trim();
      if (!content) continue;
    }
    if (commentIndent !== undefined && indent <= commentIndent) commentIndent = undefined;
    if (commentIndent !== undefined && content.startsWith("//")) continue;
    if (commentIndent !== undefined && content.startsWith(">")) {
      entries.push({ indent, content: COMMENT_TEXT + content.slice(1).trim(), line });
      continue;
    }
    if (content.startsWith("/*")) {
      const close = content.indexOf("*/", content.startsWith("/**") ? 3 : 2);
      if (close < 0) {
        inBlockComment = true;
        continue;
      }
      content = content.slice(close + 2).trim();
      if (!content) continue;
    }
    const comment = content.search(/\/\//);
    const block = content.search(/\/\*/);
    const cut = comment >= 0 && block >= 0 ? Math.min(comment, block) : Math.max(comment, block);
    if (cut >= 0) {
      const blockEnd = content.indexOf("*/", cut + 2);
      if (content[cut + 1] === "*" && blockEnd < 0) inBlockComment = true;
      content = content.slice(0, cut).trim();
    }
    if (!content) continue;
    entries.push({ indent, content, line });
    if (content.startsWith("comment_if:")) commentIndent = indent;
  }
  if (inBlockComment) throw new Error("Unterminated block comment.");
  return entries;
}

function parseNode(entries: Entry[], index: number, expectedIndent: number, root = false): number {
  const entry = entries[index];
  if (entry.indent !== expectedIndent) {
    throw new Error(`Expected indentation ${expectedIndent} on rubric line ${entry.line}; found ${entry.indent}.`);
  }
  const isRubric = root && entry.content.startsWith("rubric:");
  const isSection = entry.content.startsWith("rubric-section:");
  const isGroup = entry.content.startsWith("group:");
  const isRule = entry.content.startsWith("rule:");
  if (!isRubric && !isSection && !isGroup && !isRule && !entry.content.startsWith("auto_rule:")) {
    throw new Error(`Rubric line ${entry.line} must begin with 'rubric:', 'rubric-section:', 'group:', 'rule:', or 'auto_rule:'.`);
  }
  if (isSection && root) throw new Error("A rubric section cannot be the root declaration.");
  if (entry.content.startsWith("auto_rule:")) return parseAutoRule(entries, index, expectedIndent);
  if (isRubric) parseRubric(entry);
  else if (isSection) parseSection(entry);
  else if (isGroup) parseGroup(entry);
  else parseRule(entry);
  index += 1;
  let children = 0;
  let comments = 0;
  while (index < entries.length && entries[index].indent > expectedIndent) {
    const child = entries[index];
    if (child.indent !== expectedIndent + INDENT) throw new Error(`Rubric line ${child.line} skips an indentation level.`);
    if (child.content.startsWith("comment_if:")) {
      index = parseComment(entries, index, child.indent);
      comments += 1;
    } else {
      if (isRule) throw new Error(`Rule cannot contain nested rubric nodes on line ${child.line}.`);
      if (child.content.startsWith("rubric-section:") && !isRubric) {
        if (isSection) throw new Error(`Rubric section cannot contain another section on line ${child.line}.`);
        throw new Error(`Rubric section on line ${child.line} must be a direct child of the rubric container.`);
      }
      if (isRubric && !child.content.startsWith("rubric-section:")) {
        throw new Error(`Rubric line ${child.line} must begin with 'rubric-section:' under the rubric container.`);
      }
      index = parseNode(entries, index, child.indent);
      children += 1;
    }
  }
  if ((isGroup || isSection) && children === 0) throw new Error(`Group has no child rules on line ${entry.line}.`);
  if (isRubric && children === 0) throw new Error(`Rubric has no rubric sections on line ${entry.line}.`);
  if (isRule && comments === 0) throw new Error(`Rule on rubric line ${entry.line} must include at least one student-facing comment.`);
  return index;
}

function parseRubric(entry: Entry): void {
  const parts = entry.content.slice("rubric:".length).trim().split("|").map((part) => part.trim());
  if (parts.length !== 2 || parts.some((part) => !part)) {
    throw new Error(`Rubric on line ${entry.line} must use 'id | title'.`);
  }
}

function parseSection(entry: Entry): void {
  const parts = entry.content.slice("rubric-section:".length).trim().split("|").map((part) => part.trim());
  if (parts.length !== 3 || parts.some((part) => !part)) {
    throw new Error(`Rubric section on line ${entry.line} must use 'id | title | aggregation'.`);
  }
  parseAggregation(parts[2], entry.line);
}

function parseGroup(entry: Entry): void {
  const parts = entry.content.slice("group:".length).trim().split("|").map((part) => part.trim());
  if ((parts.length !== 2 && parts.length !== 3) || parts.some((part) => !part)) {
    throw new Error(`Group on rubric line ${entry.line} must use 'id | title | aggregation'.`);
  }
  parseAggregation(parts.at(-1)!, entry.line);
}

function parseRule(entry: Entry): void {
  const parts = entry.content.slice("rule:".length).trim().split("|").map((part) => part.trim());
  if (parts.length !== 3 || parts.some((part) => !part) || !parts[2].startsWith("deduction=")) {
    throw new Error(`Rule on rubric line ${entry.line} must use 'id | title | deduction=N'.`);
  }
  parseNumber(parts[2].slice("deduction=".length), entry.line);
}

function parseAutoRule(entries: Entry[], index: number, indent: number): number {
  const entry = entries[index];
  if (entry.content.slice("auto_rule:".length).trim().split("|").length !== 2) {
    throw new Error(`Automated rule on rubric line ${entry.line} must use 'id | title'.`);
  }
  index += 1;
  let hasSource = false;
  let hasCheck = false;
  let hasFor = false;
  let hasCreateRule = false;
  while (index < entries.length && entries[index].indent > indent) {
    const child = entries[index];
    if (child.indent !== indent + INDENT) throw new Error(`Rubric line ${child.line} skips an indentation level.`);
    if (child.content.startsWith("source:")) hasSource = true;
    else if (child.content.startsWith("check:")) hasCheck = true;
    else if (child.content.startsWith("for:")) hasFor = true;
    else if (child.content.startsWith("create_rule:")) {
      hasCreateRule = true;
      const parts = child.content.slice("create_rule:".length).trim().split("|").map((part) => part.trim());
      if (parts.length !== 3 || !parts[2].startsWith("deduction=")) throw new Error(`create_rule on rubric line ${child.line} must use 'id | title | deduction=N'.`);
      parseNumber(parts[2].slice("deduction=".length), child.line);
      index += 1;
      let comments = 0;
      while (index < entries.length && entries[index].indent > child.indent) {
        if (entries[index].indent !== child.indent + INDENT) throw new Error(`Rubric line ${entries[index].line} skips an indentation level.`);
        index = parseComment(entries, index, entries[index].indent);
        comments += 1;
      }
      if (comments === 0) throw new Error(`create_rule on rubric line ${child.line} must include a comment_if block.`);
      continue;
    } else throw new Error(`Unexpected automated-rule content on line ${child.line}.`);
    index += 1;
  }
  if (!hasSource || !hasCheck || !hasFor || !hasCreateRule) throw new Error(`Automated rule on rubric line ${entry.line} is missing metadata or create_rule.`);
  return index;
}

function parseComment(entries: Entry[], index: number, indent: number): number {
  const entry = entries[index];
  const condition = entry.content.slice("comment_if:".length).trim();
  if (!["applied", "selected", "any_child_applied"].includes(condition)) throw new Error(`Unsupported comment condition '${condition}' on line ${entry.line}.`);
  index += 1;
  let lines = 0;
  while (index < entries.length && entries[index].indent > indent) {
    const child = entries[index];
    if (child.indent !== indent + INDENT || !child.content.startsWith(COMMENT_TEXT)) throw new Error(`Comment text on line ${child.line} must start with >.`);
    lines += 1;
    index += 1;
  }
  if (lines === 0) throw new Error(`Comment condition on line ${entry.line} has no student-facing comment text.`);
  return index;
}

function parseAggregation(value: string, line: number): void {
  if (value === "sum") return;
  if (/^sum\(cap=[0-9]+(?:\.[0-9]+)?\)$/.test(value)) return;
  if (/^select\([1-9][0-9]*(?:,\s*highest_deduction)?\)$/.test(value)) return;
  throw new Error(`Unsupported aggregation '${value}' on line ${line}.`);
}

function parseNumber(value: string, line: number): void {
  if (!/^(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$/.test(value)) throw new Error(`Invalid numeric value '${value}' on line ${line}.`);
}

function firstContentLine(source: string): number {
  const line = source.split(/\r?\n/).findIndex((value) => value.trim());
  return line < 0 ? 0 : line;
}

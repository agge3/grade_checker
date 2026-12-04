import {
  DocumentSymbol,
  FoldingRange,
  SymbolKind,
} from "vscode-languageserver/node";

type RubricScope = {
  line: number;
  indent: number;
  text: string;
  endLine: number;
  endCharacter: number;
  children: RubricScope[];
};

/** Build hierarchical document symbols for rubric declarations. */
export function rubricSymbols(source: string): DocumentSymbol[] {
  return rubricScopes(source).map((scope) => toDocumentSymbol(scope));
}

/** Build folding ranges spanning rubric declarations and their children. */
export function rubricFoldingRanges(source: string): FoldingRange[] {
  const ranges: FoldingRange[] = [];
  const visit = (scope: RubricScope): void => {
    if (scope.endLine > scope.line) {
      ranges.push({
        startLine: scope.line,
        endLine: scope.endLine,
        kind: "region",
      });
    }
    scope.children.forEach(visit);
  };
  rubricScopes(source).forEach(visit);
  return ranges;
}

function rubricScopes(source: string): RubricScope[] {
  const lines = source.split(/\r?\n/);
  const lastContentLine = Math.max(
    0,
    lines.reduce((last, line, index) => (line.trim() ? index : last), 0),
  );
  const roots: RubricScope[] = [];
  const stack: RubricScope[] = [];
  for (let line = 0; line < lines.length; line += 1) {
    const text = lines[line];
    const trimmed = text.trimStart();
    if (!/^(rubric|rubric-section|group|rule|auto_rule):/.test(trimmed)) continue;
    const indent = text.length - trimmed.length;
    while (stack.length > 0 && indent <= stack[stack.length - 1].indent) {
      stack[stack.length - 1].endLine = line - 1;
      stack[stack.length - 1].endCharacter = lines[line - 1].length;
      stack.pop();
    }
    const scope: RubricScope = {
      line,
      indent,
      text: trimmed,
      endLine: lastContentLine,
      endCharacter: lines[lastContentLine].length,
      children: [],
    };
    if (stack.length > 0) stack[stack.length - 1].children.push(scope);
    else roots.push(scope);
    stack.push(scope);
  }
  while (stack.length > 0) {
    stack[stack.length - 1].endLine = lastContentLine;
    stack[stack.length - 1].endCharacter = lines[lastContentLine].length;
    stack.pop();
  }
  return roots;
}

function toDocumentSymbol(scope: RubricScope): DocumentSymbol {
  const header = scope.text.slice(scope.text.indexOf(":") + 1).trim();
  const parts = header.split("|").map((part) => part.trim());
  const name = (parts.length >= 3 || scope.text.startsWith("rubric:") ? parts[1] : parts[0]) || scope.text;
  const kind = /^(rubric|rubric-section|group):/.test(scope.text)
    ? SymbolKind.Namespace
    : SymbolKind.Field;
  return {
    name,
    detail: parts[0],
    kind,
    range: {
      start: { line: scope.line, character: 0 },
      end: { line: scope.endLine, character: scope.endCharacter },
    },
    selectionRange: {
      start: { line: scope.line, character: scope.indent },
      end: { line: scope.line, character: scope.indent + scope.text.length },
    },
    children: scope.children.map((child) => toDocumentSymbol(child)),
  };
}

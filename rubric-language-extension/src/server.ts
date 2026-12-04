import {
  createConnection,
  ProposedFeatures,
  TextDocuments,
  TextDocumentSyncKind,
  CompletionItemKind,
  InsertTextFormat,
  InitializeResult,
} from "vscode-languageserver/node";
import { TextDocument } from "vscode-languageserver-textdocument";
import { validateRubric } from "./parser";
import { rubricFoldingRanges, rubricSymbols } from "./symbols";

const connection = createConnection(ProposedFeatures.all);
const documents = new TextDocuments(TextDocument);

connection.onInitialize((): InitializeResult => ({
  capabilities: {
    textDocumentSync: TextDocumentSyncKind.Full,
    completionProvider: { triggerCharacters: [":", "|", ">"] },
    documentSymbolProvider: true,
    foldingRangeProvider: true,
  },
  serverInfo: { name: "rubric-language-server", version: "0.1.0" },
}));

documents.onDidOpen((event) => publishDiagnostics(event.document));
documents.onDidChangeContent((event) => publishDiagnostics(event.document));
documents.onDidSave((event) => publishDiagnostics(event.document));
documents.onDidClose((event) => connection.sendDiagnostics({ uri: event.document.uri, diagnostics: [] }));

connection.onDocumentSymbol(({ textDocument }) => {
  const document = documents.get(textDocument.uri);
  return document ? rubricSymbols(document.getText()) : [];
});

connection.onFoldingRanges(({ textDocument }) => {
  const document = documents.get(textDocument.uri);
  return document ? rubricFoldingRanges(document.getText()) : [];
});

connection.onCompletion(({ textDocument, position }) => {
  const source = documents.get(textDocument.uri)?.getText() ?? "";
  const line = source.split(/\r?\n/)[position.line]?.slice(0, position.character).trimStart() ?? "";
  if ((line.startsWith("group:") || line.startsWith("rubric-section:")) && line.includes("|")) {
    return [
      { label: "sum", kind: CompletionItemKind.Value, detail: "Add every child deduction." },
      { label: "sum(cap=N)", kind: CompletionItemKind.Snippet, insertTextFormat: InsertTextFormat.Snippet, insertText: "sum(cap=${1:20})", detail: "Cap child deductions." },
      { label: "select(N, highest_deduction)", kind: CompletionItemKind.Snippet, insertTextFormat: InsertTextFormat.Snippet, insertText: "select(${1:1}, highest_deduction)", detail: "Select the largest N deductions." },
    ];
  }
  if (line.startsWith("comment_if:")) return ["applied", "selected", "any_child_applied"].map((label) => ({ label, kind: CompletionItemKind.Keyword }));
  if (line.startsWith("source:")) return [
    { label: "reporter", kind: CompletionItemKind.Value, detail: "Use findings produced by the workspace reporter." },
    { label: "importer", kind: CompletionItemKind.Value, detail: "Use findings produced during submission import." },
  ];
  if (line.startsWith("check:")) return [
    { label: "build.success", kind: CompletionItemKind.Value },
    { label: "method.exists", kind: CompletionItemKind.Value },
    { label: "method.documentation", kind: CompletionItemKind.Value },
  ];
  if (line.startsWith("for:")) return [
    { label: "required_methods", kind: CompletionItemKind.Value, detail: "Expand once for each configured method finding." },
  ];
  if (line.startsWith(">")) return [{ label: "student-facing comment", kind: CompletionItemKind.Snippet, insertTextFormat: InsertTextFormat.Snippet, insertText: "${1:Explain the issue to the student.}" }];
  return [
    { label: "rubric", kind: CompletionItemKind.Snippet, insertTextFormat: InsertTextFormat.Snippet, insertText: "rubric: ${1:assignment} | ${2:Assignment rubric}" },
    { label: "rubric-section", kind: CompletionItemKind.Snippet, insertTextFormat: InsertTextFormat.Snippet, insertText: "rubric-section: ${1:section-id} | ${2:Section title} | ${3:sum}" },
    { label: "group", kind: CompletionItemKind.Snippet, insertTextFormat: InsertTextFormat.Snippet, insertText: "group: ${1:group-id} | ${2:Group title} | ${3:sum}" },
    { label: "rule", kind: CompletionItemKind.Snippet, insertTextFormat: InsertTextFormat.Snippet, insertText: "rule: ${1:R-01} | ${2:Issue title} | deduction=${3:1}" },
    { label: "auto_rule", kind: CompletionItemKind.Snippet, insertTextFormat: InsertTextFormat.Snippet, insertText: "auto_rule: ${1:MISSING-METHOD} | ${2:A method is missing}\n  source: ${3:reporter}\n  check: ${4:method.exists}\n  for: ${5:required_methods}\n  create_rule: ${6:MISSING-METHOD-\\{method.key\\}} | ${7:Missing \\{method.signature\\}} | deduction=${8:1}\n    comment_if: applied\n      > ${9:Missing \\{method.qualified_name\\}}", detail: "Create an automated rule template with metadata and a generated rule." },
    { label: "comment_if", kind: CompletionItemKind.Snippet, insertTextFormat: InsertTextFormat.Snippet, insertText: "comment_if: ${1|applied,selected,any_child_applied|}" },
  ];
});

function publishDiagnostics(document: TextDocument): void {
  connection.sendDiagnostics({
    uri: document.uri,
    diagnostics: validateRubric(document.getText()).map((diagnostic) => ({
      severity: 1,
      range: {
        start: { line: diagnostic.line, character: 0 },
        end: { line: diagnostic.line, character: document.getText().split(/\r?\n/)[diagnostic.line]?.length ?? 0 },
      },
      source: "rubric-language",
      code: "rubric",
      message: diagnostic.message,
    })),
  });
}

documents.listen(connection);
connection.listen();

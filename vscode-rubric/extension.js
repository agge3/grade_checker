const path = require("path");
const vscode = require("vscode");
const { LanguageClient } = require("vscode-languageclient/node");

let client;
let studentCommentDecoration;
let internalCommentDecoration;

/**
 * Apply distinct colors to student-facing text and ignored internal comments.
 * @param {vscode.TextEditor | undefined} editor Editor whose rubric document should be updated.
 */
function updateRubricCommentDecorations(editor) {
  if (
    !editor
    || editor.document.languageId !== "rubric"
    || !studentCommentDecoration
    || !internalCommentDecoration
  ) {
    return;
  }

  const studentRanges = [];
  const internalRanges = [];
  let insideBlockComment = false;
  for (let lineNumber = 0; lineNumber < editor.document.lineCount; lineNumber += 1) {
    const text = editor.document.lineAt(lineNumber).text;
    const match = text.match(/^[ \t]*>[ \t]?(.*)$/);
    if (match) {
      const textStart = text.length - match[1].length;
      studentRanges.push(new vscode.Range(lineNumber, textStart, lineNumber, text.length));
      continue;
    }

    if (insideBlockComment) {
      internalRanges.push(new vscode.Range(lineNumber, 0, lineNumber, text.length));
      insideBlockComment = !text.includes("*/");
      continue;
    }

    const lineCommentStart = text.indexOf("//");
    const blockCommentStart = text.indexOf("/*");
    if (
      blockCommentStart >= 0
      && (lineCommentStart < 0 || blockCommentStart < lineCommentStart)
    ) {
      internalRanges.push(new vscode.Range(lineNumber, blockCommentStart, lineNumber, text.length));
      insideBlockComment = !text.slice(blockCommentStart + 2).includes("*/");
    } else if (lineCommentStart >= 0) {
      internalRanges.push(new vscode.Range(lineNumber, lineCommentStart, lineNumber, text.length));
    }
  }
  editor.setDecorations(studentCommentDecoration, studentRanges);
  editor.setDecorations(internalCommentDecoration, internalRanges);
}

/**
 * Start the local Grade Checker rubric language server for the active workspace.
 * @param {vscode.ExtensionContext} context Extension lifecycle context.
 */
function activate(context) {
  studentCommentDecoration = vscode.window.createTextEditorDecorationType({
    color: new vscode.ThemeColor("rubric.studentCommentForeground"),
  });
  internalCommentDecoration = vscode.window.createTextEditorDecorationType({
    color: new vscode.ThemeColor("rubric.internalCommentForeground"),
  });
  context.subscriptions.push(studentCommentDecoration, internalCommentDecoration);
  context.subscriptions.push(
    vscode.window.onDidChangeActiveTextEditor(updateRubricCommentDecorations),
    vscode.workspace.onDidChangeTextDocument((event) => {
      if (vscode.window.activeTextEditor?.document === event.document) {
        updateRubricCommentDecorations(vscode.window.activeTextEditor);
      }
    }),
  );
  updateRubricCommentDecorations(vscode.window.activeTextEditor);

  const configuration = vscode.workspace.getConfiguration("rubric.languageServer");
  const pythonPath = configuration.get("pythonPath", "python3");
  const serverPath = path.resolve(
    context.extensionPath,
    "..",
    "tools",
    "rubric_language_server.py",
  );
  const workspaceFolder = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;

  const serverOptions = {
    command: pythonPath,
    args: [serverPath],
    options: {
      cwd: workspaceFolder || path.dirname(serverPath),
    },
  };
  const clientOptions = {
    documentSelector: [{ scheme: "file", language: "rubric" }],
  };

  client = new LanguageClient(
    "gradeCheckerRubricLanguageServer",
    "Grade Checker Rubric Language Server",
    serverOptions,
    clientOptions,
  );
  context.subscriptions.push(client);
  client.start();
}

/**
 * Stop the local language server when the extension is deactivated.
 * @returns {Promise<void> | undefined} Completion of client shutdown.
 */
function deactivate() {
  return client ? client.stop() : undefined;
}

module.exports = { activate, deactivate };

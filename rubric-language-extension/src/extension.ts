import * as path from "node:path";
import * as vscode from "vscode";
import { LanguageClient, LanguageClientOptions, ServerOptions, TransportKind } from "vscode-languageclient/node";

let client: LanguageClient | undefined;
let studentCommentDecoration: vscode.TextEditorDecorationType | undefined;
let internalCommentDecoration: vscode.TextEditorDecorationType | undefined;

function updateCommentDecorations(editor: vscode.TextEditor | undefined): void {
  if (!editor || editor.document.languageId !== "rubric" || !studentCommentDecoration || !internalCommentDecoration) return;
  const student: vscode.Range[] = [];
  const internal: vscode.Range[] = [];
  let inBlock = false;
  for (let line = 0; line < editor.document.lineCount; line += 1) {
    const text = editor.document.lineAt(line).text;
    const studentMatch = text.match(/^[ \t]*>[ \t]?(.*)$/);
    if (studentMatch) {
      student.push(new vscode.Range(line, text.length - studentMatch[1].length, line, text.length));
      continue;
    }
    if (inBlock) {
      internal.push(new vscode.Range(line, 0, line, text.length));
      inBlock = !text.includes("*/");
      continue;
    }
    const lineStart = text.indexOf("//");
    const blockStart = text.indexOf("/*");
    if (blockStart >= 0 && (lineStart < 0 || blockStart < lineStart)) {
      internal.push(new vscode.Range(line, blockStart, line, text.length));
      inBlock = !text.slice(blockStart + 2).includes("*/");
    } else if (lineStart >= 0) {
      internal.push(new vscode.Range(line, lineStart, line, text.length));
    }
  }
  editor.setDecorations(studentCommentDecoration, student);
  editor.setDecorations(internalCommentDecoration, internal);
}

/** Start the bundled rubric language server when the extension is activated. */
export function activate(context: vscode.ExtensionContext): void {
  studentCommentDecoration = vscode.window.createTextEditorDecorationType({ color: new vscode.ThemeColor("rubric.studentCommentForeground") });
  internalCommentDecoration = vscode.window.createTextEditorDecorationType({ color: new vscode.ThemeColor("rubric.internalCommentForeground") });
  context.subscriptions.push(studentCommentDecoration, internalCommentDecoration);
  context.subscriptions.push(vscode.window.onDidChangeActiveTextEditor(updateCommentDecorations));
  context.subscriptions.push(vscode.workspace.onDidChangeTextDocument((event) => {
    if (vscode.window.activeTextEditor?.document === event.document) updateCommentDecorations(vscode.window.activeTextEditor);
  }));
  updateCommentDecorations(vscode.window.activeTextEditor);
  const serverModule = context.asAbsolutePath(path.join("dist", "server.js"));
  const serverOptions: ServerOptions = {
    run: { module: serverModule, transport: TransportKind.ipc },
    debug: { module: serverModule, transport: TransportKind.ipc },
  };
  const clientOptions: LanguageClientOptions = {
    documentSelector: [{ scheme: "file", language: "rubric" }],
  };
  client = new LanguageClient("rubricLanguageServer", "Rubric Language Server", serverOptions, clientOptions);
  context.subscriptions.push(client);
  void client.start();
}

/** Stop the language server when the extension is deactivated. */
export function deactivate(): Thenable<void> | undefined {
  return client?.stop();
}

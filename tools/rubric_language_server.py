"""Run a small Language Server Protocol adapter for Grade Checker rubrics.

The adapter intentionally depends only on the Python standard library and the
project's existing rubric parser. It supports full-document synchronization
and publishes parser failures as diagnostics for VS Code or another LSP client.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys
from typing import BinaryIO, TypeAlias, cast


JsonObject: TypeAlias = dict[str, object]

_LINE_PATTERN = re.compile(r"\bline (?P<line>[1-9][0-9]*)\b")
_COMPLETION_KIND_KEYWORD = 14
_COMPLETION_KIND_SNIPPET = 15
_COMPLETION_KIND_VALUE = 12


def _read_message(stream: BinaryIO) -> JsonObject | None:
    """Read one Content-Length-framed JSON-RPC message from an input stream.

    :param stream: Binary stream carrying Language Server Protocol messages.
    :return: The decoded request or ``None`` when the stream reaches EOF.
    :raises ValueError: If the message headers or JSON body are malformed.
    """
    headers: dict[str, str] = {}
    while True:
        raw_header = stream.readline()
        if not raw_header:
            return None
        if raw_header in (b"\r\n", b"\n"):
            break
        try:
            header, value = raw_header.decode("ascii").split(":", 1)
        except (UnicodeDecodeError, ValueError) as error:
            raise ValueError("Malformed Language Server Protocol header.") from error
        headers[header.casefold()] = value.strip()

    try:
        content_length = int(headers["content-length"])
    except (KeyError, ValueError) as error:
        raise ValueError("LSP message is missing a valid Content-Length header.") from error
    if content_length < 0:
        raise ValueError("LSP Content-Length cannot be negative.")

    payload = stream.read(content_length)
    if len(payload) != content_length:
        raise ValueError("LSP message ended before Content-Length bytes were read.")
    decoded = json.loads(payload.decode("utf-8"))
    if not isinstance(decoded, dict):
        raise ValueError("LSP messages must decode to JSON objects.")
    return cast(JsonObject, decoded)


def _write_message(message: JsonObject, stream: BinaryIO) -> None:
    """Write one JSON-RPC message using the LSP Content-Length framing.

    :param message: JSON-RPC response or notification to send.
    :param stream: Binary stream receiving the framed message.
    """
    payload = json.dumps(message, separators=(",", ":")).encode("utf-8")
    header = f"Content-Length: {len(payload)}\r\n\r\n".encode("ascii")
    stream.write(header + payload)
    stream.flush()


def _diagnostic_line(message: str, source: str) -> int:
    """Find the zero-based source line named by a parser error.

    :param message: Parser error text, which may contain a one-based line number.
    :param source: Rubric source used to bound the resulting line index.
    :return: Zero-based line index suitable for an LSP diagnostic range.
    """
    match = _LINE_PATTERN.search(message)
    if match:
        requested_line = int(match.group("line")) - 1
        line_count = max(1, len(source.splitlines()))
        return min(requested_line, line_count - 1)
    for index, line in enumerate(source.splitlines()):
        if line.strip():
            return index
    return 0


def _diagnostics_for_source(source: str) -> list[JsonObject]:
    """Validate rubric source and convert parser failures to LSP diagnostics.

    :param source: Complete rubric document text.
    :return: Zero or more diagnostic objects for the document.
    """
    from core.rubric import parse_rubric

    try:
        parse_rubric(source)
    except ValueError as error:
        line = _diagnostic_line(str(error), source)
        lines = source.splitlines()
        end_character = len(lines[line]) if lines else 0
        return [{
            "range": {
                "start": {"line": line, "character": 0},
                "end": {"line": line, "character": end_character},
            },
            "severity": 1,
            "source": "grade-checker",
            "code": "rubric",
            "message": str(error),
        }]
    return []


def _document_params(request: JsonObject) -> JsonObject | None:
    """Return document parameters from a text-document notification.

    :param request: Decoded JSON-RPC request or notification.
    :return: Nested document parameters, or ``None`` when they are absent.
    """
    params = request.get("params")
    if not isinstance(params, dict):
        return None
    document = params.get("textDocument")
    if not isinstance(document, dict):
        return None
    return cast(JsonObject, document)


def _publish_diagnostics(
    uri: str,
    source: str,
    output: BinaryIO,
) -> None:
    """Publish current validation diagnostics for one document.

    :param uri: Document URI associated with the source text.
    :param source: Complete rubric document text.
    :param output: Binary stream connected to the LSP client.
    """
    _write_message({
        "jsonrpc": "2.0",
        "method": "textDocument/publishDiagnostics",
        "params": {"uri": uri, "diagnostics": _diagnostics_for_source(source)},
    }, output)


def _completion_item(
    label: str,
    insert_text: str,
    detail: str,
    *,
    kind: int,
    snippet: bool = False,
) -> JsonObject:
    """Build one completion item for rubric source editing.

    :param label: Short name shown in the editor completion list.
    :param insert_text: Plain text or snippet text inserted by the item.
    :param detail: Brief explanation shown beside the completion label.
    :param kind: LSP completion-item kind number.
    :param snippet: Whether ``insert_text`` uses snippet placeholders.
    :return: JSON-compatible LSP completion item.
    """
    return {
        "label": label,
        "kind": kind,
        "detail": detail,
        "insertText": insert_text,
        "insertTextFormat": 2 if snippet else 1,
    }


def _completion_items(
    source: str,
    line_number: int,
    character: int,
) -> list[JsonObject]:
    """Return context-aware snippets and grammar values for a rubric cursor.

    :param source: Complete rubric document currently open in the editor.
    :param line_number: Zero-based line containing the completion request.
    :param character: Zero-based cursor position on that line.
    :return: Completion items appropriate for the current rubric context.
    """
    lines = source.splitlines()
    if not lines:
        current_line = ""
    else:
        bounded_line = min(max(line_number, 0), len(lines) - 1)
        current_line = lines[bounded_line]
    prefix = current_line[:max(0, min(character, len(current_line)))]
    stripped = prefix.lstrip(" \t")

    if stripped.startswith("group:") and "|" in stripped:
        return [
            _completion_item(
                "sum",
                "sum",
                "Add every child deduction.",
                kind=_COMPLETION_KIND_VALUE,
            ),
            _completion_item(
                "sum(cap=N)",
                "sum(cap=${1:20})",
                "Add child deductions up to a maximum.",
                kind=_COMPLETION_KIND_SNIPPET,
                snippet=True,
            ),
            _completion_item(
                "select(N, highest_deduction)",
                "select(${1:1}, highest_deduction)",
                "Select the largest N child deductions.",
                kind=_COMPLETION_KIND_SNIPPET,
                snippet=True,
            ),
        ]

    if stripped.startswith("comment_if:"):
        return [
            _completion_item(
                "applied",
                "applied",
                "Show the template when the rule or group is applied.",
                kind=_COMPLETION_KIND_KEYWORD,
            ),
            _completion_item(
                "selected",
                "selected",
                "Show the template when a select group retains the node.",
                kind=_COMPLETION_KIND_KEYWORD,
            ),
            _completion_item(
                "any_child_applied",
                "any_child_applied",
                "Show the template when an applicable child is selected.",
                kind=_COMPLETION_KIND_KEYWORD,
            ),
        ]

    if stripped.startswith("source:"):
        return [
            _completion_item(
                "reporter",
                "reporter",
                "Use findings produced by the workspace reporter.",
                kind=_COMPLETION_KIND_VALUE,
            ),
            _completion_item(
                "importer",
                "importer",
                "Use findings produced during submission import.",
                kind=_COMPLETION_KIND_VALUE,
            ),
        ]

    if stripped.startswith("check:"):
        return [
            _completion_item("build.success", "build.success", "Match build findings.", kind=_COMPLETION_KIND_VALUE),
            _completion_item("method.exists", "method.exists", "Match method-existence findings.", kind=_COMPLETION_KIND_VALUE),
            _completion_item("method.documentation", "method.documentation", "Match documentation findings.", kind=_COMPLETION_KIND_VALUE),
        ]

    if stripped.startswith("for:"):
        return [
            _completion_item(
                "required_methods",
                "required_methods",
                "Expand once for each configured method finding.",
                kind=_COMPLETION_KIND_VALUE,
            ),
        ]

    if stripped.startswith(">"):
        return [
            _completion_item(
                "student-facing comment",
                "${1:Explain the issue to the student.}",
                "Insert a student-facing comment template.",
                kind=_COMPLETION_KIND_SNIPPET,
                snippet=True,
            ),
            _completion_item(
                "comment with placeholders",
                "${1:Expected} ${2:expected}; observed ${3:actual}.",
                "Insert a comment template with fill-in placeholders.",
                kind=_COMPLETION_KIND_SNIPPET,
                snippet=True,
            ),
        ]

    return [
        _completion_item(
            "group",
            "group: ${1:group-id} | ${2:Group title} | ${3:sum}\n  rule: ${4:R-01} | ${5:Issue title} | deduction=${6:1}\n    comment_if: applied\n      > ${7:Student-facing explanation.}",
            "Create a group with one starter rule and its required comment.",
            kind=_COMPLETION_KIND_SNIPPET,
            snippet=True,
        ),
        _completion_item(
            "rule",
            "rule: ${1:R-01} | ${2:Issue title} | deduction=${3:1}\n  comment_if: applied\n    > ${4:Student-facing explanation.}",
            "Create a leaf deduction rule with its required comment.",
            kind=_COMPLETION_KIND_SNIPPET,
            snippet=True,
        ),
        _completion_item(
            "auto_rule",
            "auto_rule: ${1:MISSING-METHOD} | ${2:A method is missing}\n  source: ${3:reporter}\n  check: ${4:method.exists}\n  for: ${5:required_methods}\n  create_rule: ${6:MISSING-METHOD-\\{method.key\\}} | ${7:Missing \\{method.signature\\}} | deduction=${8:1}\n    comment_if: applied\n      > ${9:Missing \\{method.qualified_name\\}}",
            "Create an automated rule template with metadata and a generated rule.",
            kind=_COMPLETION_KIND_SNIPPET,
            snippet=True,
        ),
        _completion_item(
            "comment_if",
            "comment_if: ${1|applied,selected,any_child_applied|}\n  > ${2:Student-facing explanation.}",
            "Create a conditional student-facing comment template.",
            kind=_COMPLETION_KIND_SNIPPET,
            snippet=True,
        ),
    ]


def _initialize_result() -> JsonObject:
    """Describe the language-server capabilities exposed by this adapter.

    :return: LSP initialize-result capabilities.
    """
    return {
        "capabilities": {
            "textDocumentSync": {
                "openClose": True,
                "change": 1,
                "save": {"includeText": True},
            },
            "completionProvider": {
                "triggerCharacters": [":", "|", ">"],
            },
        },
        "serverInfo": {
            "name": "grade-checker-rubric-language-server",
            "version": "0.1.0",
        },
    }


def run_server(input_stream: BinaryIO, output_stream: BinaryIO) -> int:
    """Serve rubric diagnostics over a Language Server Protocol connection.

    :param input_stream: Binary stream containing client requests and notifications.
    :param output_stream: Binary stream receiving server responses and notifications.
    :return: Process status code, using zero for a clean protocol shutdown.
    """
    documents: dict[str, str] = {}
    while True:
        request = _read_message(input_stream)
        if request is None:
            return 0

        method = request.get("method")
        request_id = request.get("id")
        if method == "initialize":
            _write_message({
                "jsonrpc": "2.0",
                "id": request_id,
                "result": _initialize_result(),
            }, output_stream)
            continue
        if method == "shutdown":
            _write_message({
                "jsonrpc": "2.0",
                "id": request_id,
                "result": None,
            }, output_stream)
            continue
        if method == "exit":
            return 0

        if method == "textDocument/completion":
            params = request.get("params")
            document = params.get("textDocument") if isinstance(params, dict) else None
            position = params.get("position") if isinstance(params, dict) else None
            uri = document.get("uri") if isinstance(document, dict) else None
            line = position.get("line") if isinstance(position, dict) else None
            character = position.get("character") if isinstance(position, dict) else None
            if (
                isinstance(uri, str)
                and isinstance(line, int)
                and isinstance(character, int)
            ):
                items = _completion_items(documents.get(uri, ""), line, character)
            else:
                items = []
            _write_message({
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {"isIncomplete": False, "items": items},
            }, output_stream)
            continue

        if method in {
            "textDocument/didOpen",
            "textDocument/didChange",
            "textDocument/didSave",
        }:
            document = _document_params(request)
            if document is None:
                continue
            uri = document.get("uri")
            if not isinstance(uri, str):
                continue

            if method == "textDocument/didOpen":
                text = document.get("text")
                if isinstance(text, str):
                    documents[uri] = text
            elif method == "textDocument/didChange":
                params = request.get("params")
                changes = params.get("contentChanges") if isinstance(params, dict) else None
                if isinstance(changes, list) and changes:
                    change = changes[0]
                    if isinstance(change, dict) and isinstance(change.get("text"), str):
                        documents[uri] = cast(str, change["text"])
            elif method == "textDocument/didSave":
                text = document.get("text")
                if isinstance(text, str):
                    documents[uri] = text

            if uri in documents:
                _publish_diagnostics(uri, documents[uri], output_stream)
            continue

        if method == "textDocument/didClose":
            document = _document_params(request)
            if document is not None and isinstance(document.get("uri"), str):
                uri = cast(str, document["uri"])
                documents.pop(uri, None)
                _publish_diagnostics(uri, "", output_stream)
            continue

        if "id" in request:
            _write_message({
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {
                    "code": -32601,
                    "message": f"Unsupported LSP method: {method}",
                },
            }, output_stream)


def main() -> int:
    """Start the server on stdin and stdout for a local editor client.

    :return: Process status code returned by :func:`run_server`.
    """
    project_root = Path(__file__).resolve().parents[1]
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))
    return run_server(sys.stdin.buffer, sys.stdout.buffer)


if __name__ == "__main__":
    raise SystemExit(main())

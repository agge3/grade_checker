"""Tests for the local rubric Language Server Protocol adapter."""

from io import BytesIO
import json
import unittest

from tools.rubric_language_server import (
    _completion_items,
    _diagnostics_for_source,
    _read_message,
    run_server,
)


VALID_RUBRIC = """\
group: Root | sum
  rule: R-01 | Missing output | deduction=2
    comment_if: applied
      > Missing output.
"""


def _frame(message: dict[str, object]) -> bytes:
    """Encode one JSON-RPC message using the LSP wire format.

    :param message: JSON-RPC request or notification to encode.
    :return: Content-Length-framed message bytes.
    """
    payload = json.dumps(message, separators=(",", ":")).encode("utf-8")
    return f"Content-Length: {len(payload)}\r\n\r\n".encode("ascii") + payload


class RubricLanguageServerTests(unittest.TestCase):
    """Verify that the language-server adapter mirrors rubric parser results."""

    def test_valid_rubric_has_no_diagnostics(self) -> None:
        """Return an empty diagnostic list for a valid rubric document."""
        self.assertEqual(_diagnostics_for_source(VALID_RUBRIC), [])

    def test_parser_error_becomes_line_diagnostic(self) -> None:
        """Expose a parser error at the source line named by its message."""
        source = "group: Root | sum\n rule: R-01 | Missing output | deduction=2\n"

        diagnostics = _diagnostics_for_source(source)

        self.assertEqual(len(diagnostics), 1)
        self.assertEqual(diagnostics[0]["source"], "grade-checker")
        self.assertEqual(diagnostics[0]["range"]["start"]["line"], 1)
        self.assertIn("indentation", diagnostics[0]["message"])

    def test_empty_rubric_is_reported(self) -> None:
        """Report the parser's empty-rubric failure at the first line."""
        diagnostics = _diagnostics_for_source("\n")

        self.assertEqual(diagnostics[0]["range"]["start"]["line"], 0)
        self.assertEqual(diagnostics[0]["message"], "Rubric is empty.")

    def test_group_completion_offers_aggregations(self) -> None:
        """Offer aggregation forms after the group separator."""
        source = "group: Root | "

        completions = _completion_items(source, 0, len(source))
        labels = {item["label"] for item in completions}

        self.assertEqual(
            labels,
            {"sum", "sum(cap=N)", "select(N, highest_deduction)"},
        )

    def test_structural_completion_offers_group_rule_and_comment(self) -> None:
        """Offer snippets for the three main rubric declaration types."""
        completions = _completion_items("", 0, 0)
        labels = {item["label"] for item in completions}

        self.assertEqual(labels, {"group", "rule", "auto_rule", "comment_if"})
        comment_completion = next(
            item for item in completions if item["label"] == "comment_if"
        )
        self.assertIn("> ${2:Student-facing explanation.}", comment_completion["insertText"])

    def test_comment_completion_offers_student_facing_templates(self) -> None:
        """Offer only greater-than comment templates for student-facing text."""
        source = "  > "

        completions = _completion_items(source, 0, len(source))

        self.assertEqual(len(completions), 2)
        self.assertTrue(all(not item["insertText"].startswith(">") for item in completions))

    def test_comment_condition_completion_offers_supported_conditions(self) -> None:
        """Offer the supported conditional comment predicates."""
        source = "  comment_if: "

        completions = _completion_items(source, 0, len(source))
        labels = {item["label"] for item in completions}

        self.assertEqual(labels, {"applied", "selected", "any_child_applied"})

    def test_structural_completion_offers_automated_rule_template(self) -> None:
        """Offer the complete automated-rule keyword template at the root."""
        completions = _completion_items("", 0, 0)

        auto_rule = next(item for item in completions if item["label"] == "auto_rule")
        self.assertIn("source:", auto_rule["insertText"])
        self.assertIn("create_rule:", auto_rule["insertText"])

    def test_automated_metadata_completion_offers_supported_keywords(self) -> None:
        """Offer known automated-rule metadata values after their keywords."""
        check_labels = {
            item["label"] for item in _completion_items("  check: ", 0, 9)
        }

        self.assertEqual(
            check_labels,
            {"build.success", "method.exists", "method.documentation"},
        )

    def test_lsp_protocol_publishes_diagnostics(self) -> None:
        """Handle initialize, document open, and shutdown over stdio framing."""
        source = "group: Root | sum\n rule: R-01 | Missing output | deduction=2\n"
        messages = b"".join([
            _frame({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            _frame({
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {
                    "textDocument": {
                        "uri": "file:///tmp/example.rubric",
                        "languageId": "rubric",
                        "version": 1,
                        "text": source,
                    },
                },
            }),
            _frame({"jsonrpc": "2.0", "id": 2, "method": "shutdown", "params": {}}),
        ])
        output = BytesIO()

        self.assertEqual(run_server(BytesIO(messages), output), 0)
        output.seek(0)
        initialize_response = _read_message(output)
        diagnostic_notification = _read_message(output)
        shutdown_response = _read_message(output)

        self.assertEqual(initialize_response["id"], 1)
        self.assertEqual(
            initialize_response["result"]["capabilities"]["completionProvider"][
                "triggerCharacters"
            ],
            [":", "|", ">"],
        )
        self.assertEqual(
            diagnostic_notification["method"],
            "textDocument/publishDiagnostics",
        )
        self.assertEqual(
            diagnostic_notification["params"]["diagnostics"][0]["range"]["start"]["line"],
            1,
        )
        self.assertEqual(shutdown_response["id"], 2)


if __name__ == "__main__":
    unittest.main()

"""Tests for submission-file classification during Canvas imports."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from core.rubric import render_rubric_checklist
from core.submission_importer import SubmissionImporter


class SubmissionImporterIgnoredFileTests(unittest.TestCase):
    """Verify grouped warnings for rejected student files."""

    @staticmethod
    def _write_archive(path: Path, members: dict[str, str]) -> None:
        """Create a ZIP archive containing the supplied member contents.

        :param path: Destination ZIP path.
        :param members: Archive member names mapped to their text contents.
        :return: None.
        """
        with ZipFile(path, "w") as archive:
            for name, contents in members.items():
                archive.writestr(name, contents)

    def test_groups_instructor_extra_credit_and_other_ignored_files(self) -> None:
        """Group configured and token-matching files while retaining other warnings."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive_path = root / "submissions.zip"
            self._write_archive(
                archive_path,
                {
                    "alice_101_submission.cpp": "student",
                    "alice_101_milestone1.json": "instructor",
                    "alice_101_extra_tests.cpp": "extra credit",
                    "alice_101_contest.cpp": "ordinary",
                    "alice_101_debug.log": "ordinary",
                },
            )

            result = SubmissionImporter(
                archive_path,
                root / "workspace",
                required_filename="submission.cpp",
                instructor_filenames=("milestone1.json",),
            ).import_submissions()

            submission = result.submissions[0]
            self.assertEqual(submission.files, ("submission.cpp",))
            self.assertEqual(
                submission.ignored_instructor_files,
                ("alice_101_milestone1.json",),
            )
            self.assertEqual(
                submission.potential_extra_credit_files,
                ("alice_101_extra_tests.cpp",),
            )
            self.assertIn(
                "Instructor-provided files were submitted and ignored: "
                "alice_101_milestone1.json",
                submission.warnings,
            )
            self.assertIn(
                "Potential extra-credit files were submitted and ignored: "
                "alice_101_extra_tests.cpp",
                submission.warnings,
            )
            self.assertIn(
                "extra file 'alice_101_contest.cpp' was ignored",
                submission.warnings,
            )
            self.assertIn(
                "extra file 'alice_101_debug.log' was ignored",
                submission.warnings,
            )
            metadata = json.loads(
                (submission.workspace / "submission_metadata.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(
                metadata["ignored_instructor_files"],
                ["alice_101_milestone1.json"],
            )
            self.assertEqual(
                metadata["potential_extra_credit_files"],
                ["alice_101_extra_tests.cpp"],
            )
            findings = json.loads(
                (submission.workspace / "automated-findings.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(
                findings[0]["values"]["ignored_instructor_files"],
                "alice_101_milestone1.json",
            )
            checklist = render_rubric_checklist(
                """\
group: Import review | sum
  auto_rule: Instructor files | Instructor files
    source: importer
    check: submission.warning
    for: submission_warnings
    create_rule: instructor-files-{finding.key} | Review {ignored_instructor_files} | deduction=1
      comment_if: applied
        > Review {ignored_instructor_files}
""",
                "rubric.txt",
                automated_findings=[findings[0]],
            )
            self.assertIn("alice_101_milestone1.json", checklist)

    def test_token_matching_does_not_use_arbitrary_substrings(self) -> None:
        """Treat separators as token boundaries for test and extra detection."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive_path = root / "submissions.zip"
            self._write_archive(
                archive_path,
                {
                    "alice_101_submission.cpp": "student",
                    "alice_101_contest.cpp": "not extra credit",
                    "alice_101_extraordinary.cpp": "not extra credit",
                    "alice_101_test2.cpp": "not extra credit",
                    "alice_101_test-cases.txt": "extra credit",
                },
            )

            result = SubmissionImporter(
                archive_path,
                root / "workspace",
                required_filename="submission.cpp",
            ).import_submissions()

            warnings = result.submissions[0].warnings
            self.assertIn(
                "Potential extra-credit files were submitted and ignored: "
                "alice_101_test-cases.txt",
                warnings,
            )
            for filename in ("contest.cpp", "extraordinary.cpp", "test2.cpp"):
                self.assertIn(f"extra file 'alice_101_{filename}' was ignored", warnings)

    def test_accepted_file_takes_precedence_over_instructor_classification(self) -> None:
        """Copy an accepted file even when its name is also configured as instructor-owned."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive_path = root / "submissions.zip"
            self._write_archive(
                archive_path,
                {"alice_101_submission.cpp": "student"},
            )

            result = SubmissionImporter(
                archive_path,
                root / "workspace",
                required_filename="submission.cpp",
                instructor_filenames=("submission.cpp",),
            ).import_submissions()

            submission = result.submissions[0]
            self.assertEqual(submission.files, ("submission.cpp",))
            self.assertEqual(submission.ignored_instructor_files, ())
            self.assertNotIn("Instructor-provided files", submission.warnings)

    def test_applies_classification_to_recovered_student_zip_files(self) -> None:
        """Classify rejected files recovered from a student's submitted ZIP."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            submitted_path = root / "alice.zip"
            self._write_archive(
                submitted_path,
                {
                    "submission.cpp": "student",
                    "milestone1.json": "instructor",
                    "extra_tests.cpp": "extra credit",
                    "debug.log": "ordinary",
                },
            )
            archive_path = root / "submissions.zip"
            with ZipFile(archive_path, "w") as archive:
                archive.write(submitted_path, "alice_101.zip")

            result = SubmissionImporter(
                archive_path,
                root / "workspace",
                required_filename="submission.cpp",
                instructor_filenames=("milestone1.json",),
            ).import_submissions()

            submission = result.submissions[0]
            self.assertEqual(
                submission.ignored_instructor_files,
                ("milestone1.json",),
            )
            self.assertEqual(
                submission.potential_extra_credit_files,
                ("extra_tests.cpp",),
            )
            self.assertIn("extra file 'debug.log' was ignored", submission.warnings)

    def test_applies_classification_to_direct_canvas_files(self) -> None:
        """Classify rejected files in structured direct-Canvas submissions."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive_path = root / "submissions.zip"
            self._write_archive(
                archive_path,
                {
                    "alice_101_submission.cpp": "student",
                    "alice_101_milestone1.json": "instructor",
                    "alice_101_extra_tests.cpp": "extra credit",
                    "alice_101_debug.log": "ordinary",
                },
            )

            result = SubmissionImporter(
                archive_path,
                root / "workspace",
                required_filename="submission.cpp",
                required_filenames=("submission.cpp",),
                optional_filenames=(),
                structured_submissions=True,
                instructor_filenames=("milestone1.json",),
            ).import_submissions()

            submission = result.submissions[0]
            self.assertEqual(
                submission.ignored_instructor_files,
                ("alice_101_milestone1.json",),
            )
            self.assertEqual(
                submission.potential_extra_credit_files,
                ("alice_101_extra_tests.cpp",),
            )
            self.assertIn(
                "additional Canvas-root file 'alice_101_debug.log' was ignored",
                submission.warnings,
            )

    def test_different_extensions_do_not_normalize_to_the_required_file(self) -> None:
        """Keep a header file from being reported as a duplicate source file."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive_path = root / "submissions.zip"
            self._write_archive(
                archive_path,
                {
                    "alice_101_binary_search_tree.cpp": "student source",
                    "alice_101_binary_search_tree.h": "student header",
                },
            )

            result = SubmissionImporter(
                archive_path,
                root / "workspace",
                required_filename="binary_search_tree.cpp",
                required_filenames=("binary_search_tree.cpp",),
                optional_filenames=(),
                structured_submissions=True,
            ).import_submissions()

            submission = result.submissions[0]
            self.assertEqual(submission.files, ("binary_search_tree.cpp",))
            self.assertNotIn(
                "duplicate submitted file 'binary_search_tree.cpp' was ignored",
                submission.warnings,
            )
            self.assertIn(
                "additional Canvas-root file 'alice_101_binary_search_tree.h' was ignored",
                submission.warnings,
            )


if __name__ == "__main__":
    unittest.main()

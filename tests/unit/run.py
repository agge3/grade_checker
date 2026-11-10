from core.shell import Shell
from tools import util

from tests.unit import util_unit
from tests.unit import shell_unit
from tests.unit import build_unit
from tests.unit import file_processor_unit
from tests.unit import grader_unit
from tests.unit import main_unit
from tests.unit import similarity_unit
from tests.unit import rubric_unit
from tests.unit import rubric_language_server_unit
from tests.unit import run_history_unit
from tests.unit import submission_importer_unit

import unittest
from unittest.mock import patch, MagicMock


def tests():
    util.is_windows()
    shell = Shell()


def main():
    suite = unittest.TestSuite()
    
    # Explicitly add tests from imported modules.
    suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(util_unit))
    suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(shell_unit))
    suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(build_unit))
    suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(file_processor_unit))
    suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(grader_unit))
    suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(main_unit))
    suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(similarity_unit))
    suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(rubric_unit))
    suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(rubric_language_server_unit))
    suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(run_history_unit))
    suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(submission_importer_unit))

    # Run test suite.
    runner = unittest.TextTestRunner(verbosity=2)
    runner.run(suite)


if __name__ == "__main__":
    tests()
    main()

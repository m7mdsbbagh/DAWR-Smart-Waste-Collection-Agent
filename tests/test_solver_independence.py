from __future__ import annotations

import subprocess
import sys
import unittest


class SolverIndependenceTests(unittest.TestCase):
    def test_exact_reference_and_validator_import_without_pyvrp(self):
        code = r'''
import builtins
import sys

real_import = builtins.__import__
def reject_pyvrp(name, *args, **kwargs):
    if name == "pyvrp" or name.startswith("pyvrp."):
        raise AssertionError(f"Unexpected solver import during module load: {name}")
    return real_import(name, *args, **kwargs)

builtins.__import__ = reject_pyvrp
import src.plan_validation
import src.exact_reference
import src.route_optimizer
import src.planning_service
assert not any(name == "pyvrp" or name.startswith("pyvrp.") for name in sys.modules)
'''
        completed = subprocess.run(
            [sys.executable, "-c", code],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(
            completed.returncode,
            0,
            completed.stdout + completed.stderr,
        )


if __name__ == "__main__":
    unittest.main()

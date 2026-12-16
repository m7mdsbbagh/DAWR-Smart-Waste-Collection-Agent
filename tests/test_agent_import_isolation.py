from __future__ import annotations

import importlib
import os
from importlib.util import find_spec
from unittest import TestCase, skipUnless
from unittest.mock import patch


class AgentImportIsolationTests(TestCase):
    def test_synthetic_agent_fixture_does_not_require_database_configuration(self):
        with patch.dict(os.environ, {}, clear=True):
            from src.agent_tools import AgentSession

            session = AgentSession.synthetic_vehicle_failure_demo()

        self.assertEqual(len(session.planning.jobs), 18)
        self.assertEqual(len(session.planning.vehicles), 3)
        self.assertEqual(session.scenario_id, "synthetic_vehicle_failure_demo_v1")

    def test_travel_matrix_import_does_not_require_database_configuration(self):
        with patch.dict(os.environ, {}, clear=True):
            module = importlib.import_module("src.travel_matrix")
        self.assertTrue(callable(module.build_estimated_matrix))

    @skipUnless(find_spec("pyvrp") is not None, "Requires PyVRP")
    def test_planning_service_import_does_not_require_database_configuration(self):
        with patch.dict(os.environ, {}, clear=True):
            module = importlib.import_module("src.planning_service")
        self.assertTrue(callable(module.generate_plan))

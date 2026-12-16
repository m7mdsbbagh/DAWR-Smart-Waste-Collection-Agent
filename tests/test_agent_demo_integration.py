from __future__ import annotations

from importlib.util import find_spec
from unittest import TestCase, skipUnless

from src.agent_tools import AgentSession, AgentToolExecutor

_HAS_DEMO_RUNTIME = (
    find_spec("pyvrp") is not None
    and find_spec("sqlalchemy") is not None
)


@skipUnless(_HAS_DEMO_RUNTIME, "Requires PyVRP and SQLAlchemy")
class AgentDemoIntegrationTests(TestCase):
    """Uses the real PyVRP planner and independent validator on the demo fixture."""

    def test_agent_tools_complete_baseline_failure_and_comparison_flow(self):
        session = AgentSession.synthetic_vehicle_failure_demo()
        executor = AgentToolExecutor(session)

        status = executor.execute("get_collection_status", {})
        self.assertTrue(status.ok, status.output)
        self.assertEqual(status.output["job_count"], 18)
        self.assertEqual(status.output["data_provenance"], "synthetic")

        baseline = executor.execute("preview_collection_plan", {})
        self.assertTrue(baseline.ok, baseline.output)
        self.assertTrue(baseline.output["valid"])
        self.assertEqual(baseline.output["served_job_count"], 18)

        recovery = executor.execute(
            "simulate_vehicle_failure",
            {"vehicle_code": "V002"},
        )
        self.assertTrue(recovery.ok, recovery.output)
        self.assertTrue(recovery.output["valid"])
        self.assertEqual(recovery.output["served_job_count"], 18)
        self.assertEqual(len(session.planning.vehicles), 3)

        comparison = executor.execute(
            "compare_plan_scenarios",
            {
                "baseline_plan_id": baseline.output["plan_id"],
                "recovery_plan_id": recovery.output["plan_id"],
            },
        )
        self.assertTrue(comparison.ok, comparison.output)
        self.assertTrue(comparison.output["both_plans_independently_validated"])
        self.assertEqual(comparison.output["recovery"]["served_job_count"], 18)
        self.assertGreater(len(comparison.output["reassigned_jobs"]), 0)

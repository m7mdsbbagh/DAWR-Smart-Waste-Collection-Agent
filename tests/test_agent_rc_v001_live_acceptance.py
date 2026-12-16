from __future__ import annotations

import unittest

from scripts.run_phase2_rc_v001_live_acceptance import validate_v001_payload, validate_v001_route_map


class V001AcceptancePayloadTests(unittest.TestCase):
    def valid_payload(self):
        names = (
            "get_collection_status",
            "get_operational_weather",
            "preview_collection_plan",
            "simulate_vehicle_failure",
            "compare_plan_scenarios",
            "save_plan_draft",
        )
        audit = [
            {
                "tool_name": name,
                "status": "success",
                "arguments": {"vehicle_code": "V001"} if name == "simulate_vehicle_failure" else {},
                "duration_ms": 1.234,
            }
            for name in names
        ]
        results = [
            {"tool_name": "get_collection_status", "ok": True, "output": {"status": "ready"}},
            {
                "tool_name": "get_operational_weather",
                "ok": True,
                "output": {
                    "provider": "Open-Meteo Forecast API",
                    "operational_effect": "context_only_no_solver_or_policy_effect",
                },
            },
            {
                "tool_name": "preview_collection_plan",
                "ok": True,
                "output": {
                    "valid": True,
                    "validation": {"valid": True},
                    "matrix_source": "osrm_driving",
                    "served_job_count": 18,
                },
            },
            {
                "tool_name": "simulate_vehicle_failure",
                "ok": True,
                "output": {
                    "valid": True,
                    "validation": {"valid": True},
                    "matrix_source": "osrm_driving",
                    "served_job_count": 18,
                    "vehicle_code": "V001",
                },
            },
            {
                "tool_name": "compare_plan_scenarios",
                "ok": True,
                "output": {
                    "both_plans_independently_validated": True,
                    "unassigned_jobs": [],
                },
            },
            {
                "tool_name": "save_plan_draft",
                "ok": True,
                "output": {"draft_id": "draft-test", "status": "pending_approval", "execution_authorized": False},
            },
        ]
        return {
            "status": "completed",
            "provider": "openai",
            "model": "gpt-6.2-sol",
            "scenario_id": "synthetic_vehicle_failure_osrm_v1",
            "routing_mode": "osrm_driving",
            "simulation": True,
            "data_provenance": "synthetic",
            "execution_authorized": False,
            "dispatch_available": False,
            "tool_audit": audit,
            "tool_results": results,
            "external_tools_used": [
                {"name": "OSRM Table API"},
                {"name": "Open-Meteo Forecast API"},
            ],
            "external_tool_count": 2,
            "drafts": [{"draft_id": "draft-test", "status": "pending_approval", "execution_authorized": False}],
            "model_rounds": 3,
            "usage": {"total_tokens": 123},
            "timing": {"route_geometry_ms": 6.789, "route_geometry_requests": 5},
            "route_map": {
                "status": "ready",
                "provider": "OSRM Route API",
                "data_provenance": "synthetic",
                "matrix_source": "osrm_driving",
                "matrix_reconciliation_passed": True,
                "plans": {
                    "baseline": {"routes": [self._route(f"V00{i}") for i in (1, 2, 3)]},
                    "recovery": {"routes": [self._route("V002"), self._route("V003")]},
                },
            },
        }

    @staticmethod
    def _route(vehicle_code):
        return {
            "vehicle_code": vehicle_code,
            "node_sequence": ["D001", "N-C001"],
            "geometry": {"type": "LineString", "coordinates": [[35.0, 31.0], [35.1, 31.1]]},
            "waypoints": [{"node_id": "D001"}, {"node_id": "N-C001"}],
            "matrix_reconciliation": {"passed": True},
            "legs": [{"matched": True}],
            "request_duration_ms": 1.234,
        }

    def test_valid_v001_run_passes(self):
        self.assertEqual(validate_v001_payload(self.valid_payload()), [])

    def test_valid_v001_route_map_passes(self):
        self.assertEqual(validate_v001_route_map(self.valid_payload()), [])

    def test_route_map_geometry_and_matrix_reconciliation_are_required(self):
        payload = self.valid_payload()
        payload["route_map"]["plans"]["recovery"]["routes"][0]["matrix_reconciliation"]["passed"] = False
        errors = validate_v001_route_map(payload)
        self.assertTrue(any("Matrix reconciliation failed" in error for error in errors))

    def test_route_map_failure_is_reported_separately(self):
        payload = self.valid_payload()
        payload["route_map"]["status"] = "unavailable"
        self.assertEqual(validate_v001_payload(payload), [])
        self.assertTrue(validate_v001_route_map(payload))

    def test_status_lookup_is_optional_when_planning_outputs_are_sufficient(self):
        payload = self.valid_payload()
        payload["tool_audit"] = [
            item for item in payload["tool_audit"]
            if item["tool_name"] != "get_collection_status"
        ]
        payload["tool_results"] = [
            item for item in payload["tool_results"]
            if item["tool_name"] != "get_collection_status"
        ]
        self.assertEqual(validate_v001_payload(payload), [])

    def test_wrong_failed_vehicle_is_rejected(self):
        payload = self.valid_payload()
        payload["tool_audit"][3]["arguments"]["vehicle_code"] = "V002"
        payload["tool_results"][3]["output"]["vehicle_code"] = "V002"
        self.assertIn(
            "The Agent did not simulate exactly one V001 failure",
            validate_v001_payload(payload),
        )

    def test_recovery_must_remain_feasible_for_all_jobs(self):
        payload = self.valid_payload()
        payload["tool_results"][3]["output"]["served_job_count"] = 17
        self.assertIn(
            "V001 recovery did not serve all 18 fixture jobs",
            validate_v001_payload(payload),
        )

    def test_both_external_integrations_are_required(self):
        payload = self.valid_payload()
        payload["external_tools_used"] = [{"name": "OSRM Table API"}]
        payload["external_tool_count"] = 1
        errors = validate_v001_payload(payload)
        self.assertIn("Both external integrations were not verified in this run", errors)
        self.assertIn("External integration count is not two", errors)

    def test_pending_draft_must_not_authorize_execution(self):
        payload = self.valid_payload()
        payload["drafts"][0]["execution_authorized"] = True
        self.assertIn(
            "Saved draft must not authorize execution",
            validate_v001_payload(payload),
        )


if __name__ == "__main__":
    unittest.main()

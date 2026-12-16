from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID
from unittest import TestCase
from unittest.mock import Mock, patch

from planning_fixtures import make_exact_reference_fixture

from src.planning_types import OptimizationResult
from src.collection_policy import (
    CollectionMode,
    ContainerObservation,
    evaluate_collection,
)
from src.plan_validation import PlanValidationReport
from src.exact_reference import solve_exact_reference

from src.planning_service import (
    generate_plan,
    select_solver,
)


class PlanningServiceTests(TestCase):

    def setUp(self):

        (
            self.planning,
            self.matrix,
            self.vehicle,
        ) = make_exact_reference_fixture()

        self.provider = Mock(
            return_value=(self.matrix, ())
        )

    def planning_with_mode(self, mode, source):
        now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
        jobs = []
        decisions = []
        for index, original in enumerate(self.planning.jobs, start=1):
            container_id = UUID(int=100 + index)
            jobs.append(
                replace(
                    original,
                    container_id=str(container_id),
                    source=source,
                )
            )
            observation = ContainerObservation(
                container_id=container_id,
                code=original.code,
                node_id=original.node_id,
                capacity_liters=Decimal("500"),
                threshold_percent=Decimal("80"),
                status="active",
                node_active=True,
                fill_percent=Decimal("90"),
                quality_status="valid",
                source=source,
                measured_at=now,
            )
            decisions.append(
                evaluate_collection(observation, now=now, mode=mode)
            )
        return replace(
            self.planning,
            jobs=tuple(jobs),
            decisions=tuple(decisions),
            collection_mode=mode,
        )

    def test_small_problem_uses_exact_solver(self):

        self.assertEqual(
            select_solver(self.planning),
            "exact_reference",
        )

    def test_large_problem_uses_pyvrp(self):

        planning = replace(
            self.planning,
            jobs=self.planning.jobs * 4,
        )

        self.assertEqual(
            select_solver(planning),
            "pyvrp",
        )

    def test_multiple_vehicles_use_pyvrp(self):

        second_vehicle = replace(
            self.vehicle,
            code="V002",
            spec=replace(
                self.vehicle.spec,
                vehicle_id="V002",
            ),
        )

        planning = replace(
            self.planning,
            vehicles=(self.vehicle, second_vehicle),
        )

        self.assertEqual(
            select_solver(planning),
            "pyvrp",
        )

    def test_valid_exact_plan(self):

        outcome = generate_plan(
            self.planning,
            matrix_provider=self.provider,
        )

        self.assertTrue(outcome.valid, outcome.reasons)
        self.assertTrue(outcome.optimality_proven)

        self.assertEqual(
            outcome.solver,
            "exact_reference",
        )

        self.assertEqual(
            outcome.candidate.total_distance_km,
            4,
        )

    def test_no_jobs_skips_matrix_and_solver(self):

        planning = replace(
            self.planning,
            jobs=(),
        )

        outcome = generate_plan(
            planning,
            matrix_provider=self.provider,
        )

        self.assertEqual(
            outcome.status,
            "no_collection_required",
        )

        self.provider.assert_not_called()

    def test_blocked_plan_skips_matrix_and_solver(self):

        planning = replace(
            self.planning,
            vehicles=(),
        )

        outcome = generate_plan(
            planning,
            matrix_provider=self.provider,
        )

        self.assertEqual(outcome.status, "blocked")
        self.assertFalse(outcome.valid)

        self.provider.assert_not_called()

    def test_unsupported_depot_configuration(self):

        vehicle = replace(
            self.vehicle,
            spec=replace(
                self.vehicle.spec,
                end_depot_id="OTHER",
            ),
        )

        planning = replace(
            self.planning,
            vehicles=(vehicle,),
        )

        outcome = generate_plan(
            planning,
            matrix_provider=self.provider,
        )

        self.assertEqual(
            outcome.status,
            "unsupported_configuration",
        )

        self.provider.assert_not_called()

    def test_exact_proves_no_feasible_solution(self):

        vehicle = replace(
            self.vehicle,
            spec=replace(
                self.vehicle.spec,
                shift_limit_minutes=30,
            ),
        )

        planning = replace(
            self.planning,
            vehicles=(vehicle,),
        )

        outcome = generate_plan(
            planning,
            matrix_provider=self.provider,
        )

        self.assertEqual(
            outcome.status,
            "no_feasible_solution",
        )

        self.assertFalse(outcome.valid)

    def test_invalid_candidate_is_rejected(self):

        candidate = solve_exact_reference(
            self.planning,
            self.matrix,
        )

        bad_route = replace(
            candidate.routes[0],
            distance_km=1,
        )

        candidate = replace(
            candidate,
            routes=(bad_route,),
        )

        with patch(
            "src.planning_service.solve_exact_reference",
            return_value=candidate,
        ):

            outcome = generate_plan(
                self.planning,
                matrix_provider=self.provider,
            )

        self.assertEqual(
            outcome.status,
            "validation_failed",
        )

        self.assertFalse(outcome.valid)
        self.assertFalse(outcome.optimality_proven)

    def test_pyvrp_failure_does_not_prove_infeasibility(self):

        candidate = OptimizationResult(
            status="no_feasible_solution_found",
            routes=(),
            matrix_source=self.matrix.source,
        )

        with patch(
            "src.planning_service.select_solver",
            return_value="pyvrp",
        ), patch(
            "src.planning_service.optimize_routes",
            return_value=candidate,
        ):

            outcome = generate_plan(
                self.planning,
                matrix_provider=self.provider,
            )

        self.assertEqual(
            outcome.status,
            "no_feasible_solution_found",
        )

        self.assertFalse(outcome.valid)
        self.assertFalse(outcome.optimality_proven)

    def test_custom_pyvrp_runtime_is_forwarded(self):

        second_vehicle = replace(
            self.vehicle,
            code="V002",
            spec=replace(
                self.vehicle.spec,
                vehicle_id="V002",
            ),
        )
        planning = replace(
            self.planning,
            vehicles=(self.vehicle, second_vehicle),
        )
        candidate = OptimizationResult(
            status="candidate_found",
            routes=(),
            matrix_source=self.matrix.source,
        )
        validation = PlanValidationReport(
            valid=True,
            errors=(),
            routes={},
        )

        with patch(
            "src.planning_service.optimize_routes",
            return_value=candidate,
        ) as optimizer, patch(
            "src.planning_service.validate_candidate",
            return_value=validation,
        ):
            outcome = generate_plan(
                planning,
                matrix_provider=self.provider,
                solver_runtime_seconds=7.5,
            )

        self.assertTrue(outcome.valid)
        optimizer.assert_called_once_with(
            planning,
            self.matrix,
            (),
            runtime_seconds=7.5,
        )

    def test_live_plan_is_blocked_when_only_threshold_data_is_simulated(self):
        now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
        observation = ContainerObservation(
            container_id=UUID(int=22),
            code="C-SIM",
            node_id="N-SIM",
            capacity_liters=Decimal("500"),
            threshold_percent=Decimal("80"),
            status="active",
            node_active=True,
            fill_percent=Decimal("95"),
            quality_status="valid",
            source="simulated",
            measured_at=now,
        )
        decision = evaluate_collection(
            observation,
            now=now,
            mode=CollectionMode.LIVE,
        )
        planning = replace(
            self.planning,
            jobs=(),
            decisions=(decision,),
            collection_mode=CollectionMode.LIVE,
        )

        outcome = generate_plan(
            planning,
            matrix_provider=self.provider,
        )

        self.assertEqual(outcome.status, "blocked_by_data_provenance")
        self.assertFalse(outcome.valid)
        self.assertTrue(outcome.warnings)
        self.provider.assert_not_called()

    def test_mixed_plan_is_explicitly_preview_only(self):
        planning = self.planning_with_mode(
            CollectionMode.MIXED,
            "simulated",
        )
        outcome = generate_plan(
            planning,
            matrix_provider=self.provider,
        )
        self.assertTrue(outcome.valid, outcome.reasons)
        self.assertTrue(
            any("preview-only" in warning for warning in outcome.warnings)
        )

    def test_live_plan_keeps_hardware_jobs_and_reports_simulated_exclusions(self):
        now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
        observation = ContainerObservation(
            container_id=UUID(int=23),
            code="C-SIM-EXCLUDED",
            node_id="N-SIM-EXCLUDED",
            capacity_liters=Decimal("500"),
            threshold_percent=Decimal("80"),
            status="active",
            node_active=True,
            fill_percent=Decimal("95"),
            quality_status="valid",
            source="simulated",
            measured_at=now,
        )
        excluded_decision = evaluate_collection(
            observation,
            now=now,
            mode=CollectionMode.LIVE,
        )
        hardware_planning = self.planning_with_mode(
            CollectionMode.LIVE,
            "hardware",
        )
        planning = replace(
            hardware_planning,
            decisions=hardware_planning.decisions + (excluded_decision,),
        )

        outcome = generate_plan(
            planning,
            matrix_provider=self.provider,
        )

        self.assertTrue(outcome.valid, outcome.reasons)
        self.assertTrue(
            any("1 collection observation" in warning for warning in outcome.warnings)
        )
        self.provider.assert_called_once()


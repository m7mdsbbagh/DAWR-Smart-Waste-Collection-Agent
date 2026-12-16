from __future__ import annotations

from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
import re
from unittest import TestCase


PROJECT_ROOT = Path(__file__).resolve().parents[1]
FRONTEND_ROOT = PROJECT_ROOT / "frontend"


class FrontendContractParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.ids: list[str] = []
        self.pages: list[tuple[str, bool]] = []
        self.navigation: list[dict[str, str | bool | None]] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        values = dict(attrs)
        element_id = values.get("id")
        if element_id:
            self.ids.append(element_id)

        page = values.get("data-page-view")
        if page:
            self.pages.append((page, "hidden" in values))

        classes = set((values.get("class") or "").split())
        if tag == "button" and "nav-item" in classes:
            self.navigation.append({
                "page": values.get("data-page"),
                "label": values.get("data-nav-label"),
                "active": "active" in classes,
                "current": values.get("aria-current"),
            })


class FrontendShellContractTests(TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = (FRONTEND_ROOT / "index.html").read_text(encoding="utf-8")
        cls.js = (FRONTEND_ROOT / "static" / "agent-activity.js").read_text(encoding="utf-8")
        cls.css = (FRONTEND_ROOT / "static" / "agent-activity.css").read_text(encoding="utf-8")
        cls.parser = FrontendContractParser()
        cls.parser.feed(cls.html)

    def test_planning_is_the_default_landing_page(self):
        self.assertIn(("planning", False), self.parser.pages)
        self.assertIn(("overview", True), self.parser.pages)
        planning_nav = next(
            item for item in self.parser.navigation if item["label"] == "Planning"
        )
        self.assertEqual(planning_nav["page"], "planning")
        self.assertTrue(planning_nav["active"])
        self.assertEqual(planning_nav["current"], "page")
        self.assertIn('<details class="nav-more" id="secondary-navigation">', self.html)

    def test_v19_routes_are_integrated_without_losing_backend_routes(self):
        self.assertEqual(
            [page for page, _ in self.parser.pages],
            ["overview", "collection", "fleet", "planning", "agent-activity", "recovery", "approvals"],
        )
        self.assertEqual(
            [item["label"] for item in self.parser.navigation],
            ["Planning", "Supervisor review", "Overview", "Collection", "Fleet", "Execution details", "Recovery workflow"],
        )
        self.assertEqual(
            [page for page, hidden in self.parser.pages if not hidden],
            ["planning"],
        )
        for name in ("overview", "collection", "fleet", "agent-activity", "recovery", "approvals"):
            self.assertTrue(any(page == name and hidden for page, hidden in self.parser.pages))

    def test_html_ids_are_unique(self):
        counts = Counter(self.parser.ids)
        duplicates = sorted(name for name, count in counts.items() if count > 1)
        self.assertEqual(duplicates, [])

    def test_collection_page_uses_existing_read_only_api_contract(self):
        for element_id in (
            "collection-source-label",
            "collection-refresh",
            "collection-updated",
            "collection-state",
            "collection-rows",
            "collection-metric-total",
            "collection-metric-eligible",
            "collection-metric-excluded",
            "collection-metric-volume",
            "collection-mode-label",
        ):
            self.assertIn(f'id="{element_id}"', self.html)
        self.assertIn('/api/v1/collection/overview?mode=simulation', self.js)
        self.assertIn("renderCollection(body)", self.js)
        self.assertIn('cell.dataset.label = label', self.js)

    def test_overview_and_collection_metric_cards_share_spacing_contract(self):
        matches = re.findall(r"\.overview-metric,\s*\.collection-metric\s*\{([^}]*)\}", self.css)
        self.assertTrue(matches, "shared metric-card rule is missing")
        self.assertTrue(any("padding: 14px 16px" in rule for rule in matches))
        self.assertTrue(any("border-radius: var(--radius-card)" in rule for rule in matches))
        self.assertTrue(any("box-shadow: var(--shadow-card)" in rule for rule in matches))
        self.assertTrue(any("padding: 12px 13px" in rule for rule in matches), "mobile metric-card spacing is missing")

    def test_overview_and_collection_unavailable_states_are_compact(self):
        overview_states = re.findall(r"\.overview-state\s*\{([^}]*)\}", self.css)
        compact_collection_states = re.findall(r"\.collection-empty\.is-compact\s*\{([^}]*)\}", self.css)
        self.assertTrue(overview_states, "Overview state rule is missing")
        self.assertTrue(compact_collection_states, "compact Collection state rule is missing")
        self.assertIn("min-height: 116px", overview_states[-1])
        self.assertIn("padding: 16px 18px", overview_states[-1])
        self.assertIn("min-height: 116px", compact_collection_states[-1])
        self.assertIn("padding: 16px 18px", compact_collection_states[-1])
        self.assertRegex(self.css, r"\.overview-data-panel,\s*\.collection-table-panel\s*\{[^}]*min-height: 240px")

    def test_fleet_page_uses_read_only_database_overview_contract(self):
        for element_id in (
            "fleet-source-label",
            "fleet-refresh",
            "fleet-state",
            "fleet-updated",
            "fleet-rows",
            "fleet-metric-total",
            "fleet-metric-eligible",
            "fleet-metric-excluded",
            "fleet-metric-capacity",
            "fleet-snapshot-label",
        ):
            self.assertIn(f'id="{element_id}"', self.html)
        self.assertIn('/api/v1/fleet/overview', self.js)
        self.assertIn('renderFleet(body)', self.js)
        self.assertIn('payload.read_only !== true', self.js)
        self.assertIn('if (pageName === "fleet" && pageChanged) loadFleet()', self.js)
        self.assertIn('fleetUI.refresh.addEventListener("click", loadFleet)', self.js)
        self.assertIn("does not currently provide driver assignments", self.html)

    def test_planning_workspace_uses_existing_agent_api_and_real_result_contract(self):
        planning = next(
            item for item in self.parser.navigation if item["label"] == "Planning"
        )
        self.assertEqual(planning["page"], "planning")
        self.assertIn('id="planning-goal-input"', self.html)
        self.assertIn('id="planning-run-button"', self.html)
        self.assertIn('id="planning-plan-grid"', self.html)
        self.assertIn('id="planning-open-approvals"', self.html)
        self.assertIn('/api/v1/agent/run', self.js)
        self.assertIn('item.output.validation.valid === true', self.js)
        self.assertIn('get_operational_weather', self.html)
        self.assertIn('Open-Meteo.com', self.html)
        self.assertIn('"Idempotency-Key": idempotencyKey', self.js)
        self.assertIn('/api/v1/agent/runs/${encodeURIComponent(idempotencyKey)}', self.js)
        self.assertIn('sessionStorage.setItem(PENDING_AGENT_RUN_KEY', self.js)
        self.assertIn('without starting a duplicate run', self.js)
        self.assertIn('id="planning-scenario-id" type="hidden" value="synthetic_vehicle_failure_osrm_v1"', self.html)
        self.assertNotIn('Legacy offline demonstration', self.html)

    def test_planning_route_map_is_bound_to_route_geometry_and_solver_output(self):
        for element_id in (
            "planning-route-map",
            "planning-route-map-canvas",
            "planning-route-map-details",
            "planning-route-map-fallback",
            "planning-route-map-status",
        ):
            self.assertIn(f'id="{element_id}"', self.html)
        self.assertIn("https://unpkg.com/leaflet@1.9.4/dist/leaflet.js", self.html)
        self.assertIn("https://tile.openstreetmap.org/{z}/{x}/{y}.png", self.html)
        self.assertIn("renderPlanningRouteMap(payload.route_map)", self.js)
        self.assertIn("Route API legs reconciled with the original planning matrix.", self.js)
        self.assertIn("PyVRP selects vehicle assignments and stop order.", self.js)
        self.assertIn("global optimality is not proven", self.js)
        self.assertIn("Visit order:", self.js)
        self.assertIn("OSRM driving profile, not HGV-certified", self.html)
        self.assertIn("OpenStreetMap", self.html)

    def test_route_map_plan_switch_and_vehicle_selection_are_interactive(self):
        self.assertIn('data-route-map-plan="baseline"', self.html)
        self.assertIn('data-route-map-plan="recovery"', self.html)
        self.assertIn('aria-pressed="true"', self.html)
        self.assertIn("renderPlanningRouteMapPlan(button.dataset.routeMapPlan)", self.js)
        self.assertIn("setPlanningRouteMapVehicle(route.vehicle_code)", self.js)
        self.assertIn("planningRouteMapVehicleLayers", self.js)

    def test_default_goal_is_natural_language_not_a_tool_recipe(self):
        match = re.search(r'id="planning-goal-input"[^>]*>(.*?)</textarea>', self.html, re.S)
        self.assertIsNotNone(match)
        goal = match.group(1)
        for tool_name in ("get_collection_status", "preview_collection_plan", "simulate_vehicle_failure", "compare_plan_scenarios", "save_plan_draft"):
            self.assertNotIn(tool_name, goal)
        self.assertIn("V002", goal)

    def test_supervisor_review_has_no_manual_code_and_keeps_human_decision(self):
        self.assertNotIn("approval-token-input", self.html)
        self.assertNotIn("approval-token-input", self.js)
        self.assertNotIn("X-DAWR-Approval-Token", self.js)
        self.assertIn('id="approval-approve-button"', self.html)
        self.assertIn('id="approval-reject-button"', self.html)
        self.assertIn('id="approval-decision-note"', self.html)
        self.assertIn("individual accounts are not implemented", self.js)
        self.assertIn("expected_snapshot_fingerprint", self.js)
        self.assertIn("button.dataset.draftId === selectedDraftId", self.js)

    def test_approval_empty_queue_explains_a_recorded_decision(self):
        self.assertIn('id="approval-queue-empty-title"', self.html)
        self.assertIn('id="approval-queue-empty-description"', self.html)
        self.assertIn('id="approval-queue-empty-action"', self.html)
        self.assertIn("function updateApprovalQueueEmptyState()", self.js)
        self.assertIn('status === "approved"', self.js)
        self.assertIn('status === "rejected"', self.js)
        self.assertIn("decision remains available in the review panel and decision history", self.js)
        self.assertIn("updateApprovalQueueEmptyState()", self.js)

    def test_planning_running_state_has_a_real_spinner_without_fake_progress(self):
        self.assertIn('agentUI.status.classList.add("is-running")', self.js)
        self.assertIn('agentUI.status.classList.remove("is-running")', self.js)
        self.assertRegex(self.css, r"#planning-run-status\.is-running::before\s*\{[^}]*animation: dawr-spin 750ms linear infinite")
        self.assertNotIn("progress percentage", self.js.lower())
        self.assertNotIn("70%", self.js)
        self.assertNotIn("90%", self.js)

    def test_supervisor_review_prioritizes_decision_information(self):
        self.assertIn('id="approval-review-controls" hidden', self.html)
        self.assertIn('id="approval-summary"', self.html)
        self.assertIn('id="approval-impact-rows"', self.html)
        self.assertIn("Operational impact", self.html)
        self.assertIn("Assigned jobs", self.js)
        self.assertIn("renderApprovalImpact(comparison)", self.js)
        self.assertNotIn("Local, same-origin browser request", self.html)
        self.assertNotIn('class="approval-gate"', self.html)
        self.assertIn("DAWR rechecks the draft version and source data", self.html)


if __name__ == "__main__":
    import unittest
    unittest.main()

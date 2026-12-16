(() => {
  "use strict";

  const appShell = document.querySelector(".app-shell");
  const sidebar = document.getElementById("sidebar");
  const menuToggle = document.getElementById("menu-toggle");
  const scrim = document.getElementById("scrim");
  const navFeedback = document.getElementById("nav-feedback");
  const desktopMedia = window.matchMedia("(min-width: 961px)");
  const SIDEBAR_KEY = "dawr.ui.sidebar-collapsed.v1";
  let navFeedbackTimer = null;
  let desktopCollapsed = false;

  function readSidebarPreference() {
    try { return window.localStorage.getItem(SIDEBAR_KEY) === "true"; }
    catch { return false; }
  }

  function saveSidebarPreference(value) {
    try { window.localStorage.setItem(SIDEBAR_KEY, String(value)); }
    catch { /* Current-page toggle still works if storage is unavailable. */ }
  }

  function syncToggleState() {
    const mobile = !desktopMedia.matches;
    const expanded = mobile ? sidebar.classList.contains("open") : !desktopCollapsed;
    menuToggle.setAttribute("aria-expanded", String(expanded));
    menuToggle.setAttribute("aria-label", mobile
      ? (expanded ? "Close navigation" : "Open navigation")
      : (expanded ? "Hide navigation" : "Show navigation"));
    menuToggle.title = mobile
      ? (expanded ? "Close navigation" : "Open navigation")
      : (expanded ? "Hide navigation" : "Show navigation");
  }

  function closeMobileDrawer() {
    sidebar.classList.remove("open");
    scrim.hidden = true;
    syncToggleState();
  }

  function showNotice(message) {
    navFeedback.textContent = message;
    navFeedback.hidden = false;
    if (navFeedbackTimer) window.clearTimeout(navFeedbackTimer);
    navFeedbackTimer = window.setTimeout(() => { navFeedback.hidden = true; }, 2800);
  }

  function toggleNavigation() {
    if (desktopMedia.matches) {
      desktopCollapsed = !desktopCollapsed;
      appShell.classList.toggle("sidebar-collapsed", desktopCollapsed);
      saveSidebarPreference(desktopCollapsed);
    } else {
      const open = !sidebar.classList.contains("open");
      sidebar.classList.toggle("open", open);
      scrim.hidden = !open;
    }
    syncToggleState();
  }

  desktopCollapsed = readSidebarPreference();
  if (desktopMedia.matches) appShell.classList.toggle("sidebar-collapsed", desktopCollapsed);
  syncToggleState();

  menuToggle.addEventListener("click", toggleNavigation);
  scrim.addEventListener("click", closeMobileDrawer);
  desktopMedia.addEventListener("change", () => {
    closeMobileDrawer();
    appShell.classList.toggle("sidebar-collapsed", desktopMedia.matches && desktopCollapsed);
    syncToggleState();
  });

  const pages = new Map(
    [...document.querySelectorAll("[data-page-view]")].map(page => [page.dataset.pageView, page])
  );
  const navItems = [...document.querySelectorAll(".nav-item")];
  const secondaryNavigation = document.getElementById("secondary-navigation");

  const overview = {
    metrics: document.getElementById("overview-metrics"),
    loading: document.getElementById("overview-loading"),
    error: document.getElementById("overview-error"),
    errorMessage: document.getElementById("overview-error-message"),
    empty: document.getElementById("overview-empty"),
    content: document.getElementById("overview-content"),
    rows: document.getElementById("overview-rows"),
    updated: document.getElementById("overview-updated"),
    refresh: document.getElementById("overview-refresh"),
    retry: document.getElementById("overview-retry"),
    modeLabel: document.getElementById("overview-mode-label"),
    sourceLabel: document.getElementById("overview-source-label"),
    total: document.getElementById("metric-total"),
    eligible: document.getElementById("metric-eligible"),
    excluded: document.getElementById("metric-excluded"),
    volume: document.getElementById("metric-volume")
  };
  const collectionUI = {
    sourceLabel: document.getElementById("collection-source-label"),
    updated: document.getElementById("collection-updated"),
    state: document.getElementById("collection-state"),
    summary: document.querySelector(".collection-summary"),
    rows: document.getElementById("collection-rows"),
    refresh: document.getElementById("collection-refresh"),
    modeLabel: document.getElementById("collection-mode-label"),
    total: document.getElementById("collection-metric-total"),
    eligible: document.getElementById("collection-metric-eligible"),
    excluded: document.getElementById("collection-metric-excluded"),
    volume: document.getElementById("collection-metric-volume")
  };
  const fleetUI = {
    scope: document.querySelector(".fleet-scope"),
    sourceLabel: document.getElementById("fleet-source-label"),
    updated: document.getElementById("fleet-updated"),
    state: document.getElementById("fleet-state"),
    rows: document.getElementById("fleet-rows"),
    refresh: document.getElementById("fleet-refresh"),
    snapshotLabel: document.getElementById("fleet-snapshot-label"),
    total: document.getElementById("fleet-metric-total"),
    eligible: document.getElementById("fleet-metric-eligible"),
    excluded: document.getElementById("fleet-metric-excluded"),
    capacity: document.getElementById("fleet-metric-capacity"),
    capacityHelp: document.getElementById("fleet-capacity-help")
  };
  const agentUI = {
    goal: document.getElementById("planning-goal-input"),
    routingMode: document.getElementById("planning-routing-mode"),
    scenarioId: document.getElementById("planning-scenario-id"),
    runButton: document.getElementById("planning-run-button"),
    status: document.getElementById("planning-run-status"),
    finalPanel: document.getElementById("planning-final-response"),
    runId: document.getElementById("planning-run-id"),
    finalText: document.getElementById("planning-final-text"),
    meta: document.getElementById("planning-run-meta"),
    externalTools: document.getElementById("planning-external-tools")
  };
  const planningUI = {
    results: document.getElementById("planning-results"),
    provenance: document.getElementById("planning-result-provenance"),
    weatherCard: document.getElementById("planning-weather-card"),
    weatherLocation: document.getElementById("planning-weather-location"),
    weatherMetrics: document.getElementById("planning-weather-metrics"),
    routeMap: document.getElementById("planning-route-map"),
    routeMapStatus: document.getElementById("planning-route-map-status"),
    routeMapCanvas: document.getElementById("planning-route-map-canvas"),
    routeMapDetails: document.getElementById("planning-route-map-details"),
    routeMapFallback: document.getElementById("planning-route-map-fallback"),
    routeMapPlanButtons: [...document.querySelectorAll("[data-route-map-plan]")],
    planGrid: document.getElementById("planning-plan-grid"),
    comparison: document.getElementById("planning-comparison"),
    comparisonGrid: document.getElementById("planning-comparison-grid"),
    reassignments: document.getElementById("planning-reassignments"),
    openTrace: document.getElementById("planning-open-trace"),
    openApprovals: document.getElementById("planning-open-approvals")
  };
  const approvalUI = {
    refresh: document.getElementById("approval-refresh-button"),
    loading: document.getElementById("approval-queue-loading"),
    error: document.getElementById("approval-queue-error"),
    list: document.getElementById("approval-queue-list"),
    empty: document.getElementById("approval-queue-empty"),
    emptyTitle: document.getElementById("approval-queue-empty-title"),
    emptyDescription: document.getElementById("approval-queue-empty-description"),
    emptyAction: document.getElementById("approval-queue-empty-action"),
    selectionEmpty: document.getElementById("approval-selection-empty"),
    detail: document.getElementById("approval-detail"),
    title: document.getElementById("approval-detail-title"),
    status: document.getElementById("approval-detail-status"),
    summary: document.getElementById("approval-summary"),
    meta: document.getElementById("approval-detail-meta"),
    metrics: document.getElementById("approval-metrics"),
    impact: document.getElementById("approval-impact"),
    impactRows: document.getElementById("approval-impact-rows"),
    routes: document.getElementById("approval-routes"),
    validation: document.getElementById("approval-validation"),
    toolTrace: document.getElementById("approval-tool-trace"),
    events: document.getElementById("approval-events"),
    reviewControls: document.getElementById("approval-review-controls"),
    reviewHeading: document.getElementById("approval-review-heading"),
    reviewDescription: document.getElementById("approval-review-description"),
    note: document.getElementById("approval-decision-note"),
    decisionStatus: document.getElementById("approval-decision-status"),
    approve: document.getElementById("approval-approve-button"),
    reject: document.getElementById("approval-reject-button")
  };
  let overviewRequestSequence = 0;
  let fleetRequestSequence = 0;
  let approvalsRequestSequence = 0;
  let selectedDraftId = null;
  let selectedDraft = null;
  let currentPage = null;
  let planningRouteMap = null;
  let planningRouteMapPayload = null;
  let planningRouteMapLayers = [];
  let planningRouteMapVehicleLayers = new Map();
  let planningRouteMapActiveVehicle = null;
  let planningRouteMapPlanKind = "recovery";
  let planningRouteMapTileFailed = false;
  const PLANNING_ROUTE_COLORS = ["#2F6B50", "#A4773F", "#4D78A5", "#7A668F"];

  function setOverviewState(state) {
    overview.loading.hidden = state !== "loading";
    overview.error.hidden = state !== "error";
    overview.empty.hidden = state !== "empty";
    overview.content.hidden = state !== "content";
    overview.metrics.hidden = state !== "content" && state !== "empty";
    overview.refresh.disabled = state === "loading";
  }

  function formatNumber(value, maximumFractionDigits = 1) {
    if (value === null || value === undefined || value === "") return "—";
    const number = Number(value);
    if (!Number.isFinite(number)) return "—";
    return new Intl.NumberFormat(undefined, { maximumFractionDigits }).format(number);
  }

  function formatTimestamp(value) {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "Time unavailable";
    return new Intl.DateTimeFormat(undefined, {
      dateStyle: "medium",
      timeStyle: "short"
    }).format(date);
  }

  const decisionLabels = {
    collection_required: "Ready for collection",
    below_threshold: "Below threshold",
    container_unavailable: "Container unavailable",
    node_inactive: "Location inactive",
    no_reading: "No reading",
    unreliable_reading: "Unreliable reading",
    stale_reading: "Stale reading",
    future_reading: "Future-dated reading",
    invalid_source: "Invalid source",
    source_not_allowed: "Source not allowed",
    invalid_data: "Invalid data"
  };

  function appendCell(row, value, className = "") {
    const cell = document.createElement("td");
    if (className) cell.className = className;
    cell.textContent = value;
    row.append(cell);
    return cell;
  }

  function setCollectionState(state, message = "") {
    collectionUI.state.hidden = state === "content" || state === "empty";
    collectionUI.state.className = `collection-state${state === "loading" ? " is-loading" : state === "error" ? " is-error" : state === "empty" ? " is-empty" : ""}`;
    collectionUI.state.textContent = message;
    if (collectionUI.summary) collectionUI.summary.hidden = state === "loading" || state === "error";
    collectionUI.refresh.disabled = state === "loading";
  }

  function setCollectionRowsPlaceholder(titleText, detailText, compact = false) {
    collectionUI.rows.replaceChildren();
    const row = document.createElement("tr");
    row.className = "collection-empty-row";
    const cell = document.createElement("td");
    cell.colSpan = 6;
    const empty = document.createElement("div");
    empty.className = `collection-empty${compact ? " is-compact" : ""}`;
    const title = document.createElement("strong");
    title.textContent = titleText;
    const detail = document.createElement("p");
    detail.textContent = detailText;
    empty.append(title, detail);
    cell.append(empty);
    row.append(cell);
    collectionUI.rows.append(row);
  }

  function appendCollectionCell(row, value, label) {
    const cell = document.createElement("td");
    cell.dataset.label = label;
    cell.textContent = value;
    row.append(cell);
    return cell;
  }

  function renderCollection(payload) {
    if (!payload || payload.data_origin !== "database" || !payload.summary || !Array.isArray(payload.items)) {
      throw new Error("The API returned an unexpected Collection response.");
    }

    collectionUI.total.textContent = formatNumber(payload.summary.total_containers, 0);
    collectionUI.eligible.textContent = formatNumber(payload.summary.eligible_containers, 0);
    collectionUI.excluded.textContent = formatNumber(payload.summary.excluded_containers, 0);
    collectionUI.volume.textContent = `${formatNumber(payload.summary.estimated_collection_liters, 2)} L`;
    collectionUI.sourceLabel.textContent = `DATABASE-BACKED · ${String(payload.mode || "unknown").toUpperCase()}`;
    collectionUI.updated.textContent = `EVALUATED ${formatTimestamp(payload.evaluated_at)}`;
    collectionUI.modeLabel.textContent = `Collection Policy · read-only · ${String(payload.mode || "unknown")}`;
    collectionUI.rows.replaceChildren();

    if (payload.items.length === 0) {
      const row = document.createElement("tr");
      row.className = "collection-empty-row";
      const cell = document.createElement("td");
      cell.colSpan = 6;
      const empty = document.createElement("div");
      empty.className = "collection-empty";
      const title = document.createElement("strong");
      title.textContent = "No containers found";
      const detail = document.createElement("p");
      detail.textContent = "The database query succeeded, but no container records were returned.";
      empty.append(title, detail);
      cell.append(empty);
      row.append(cell);
      collectionUI.rows.append(row);
      setCollectionState("empty");
      return;
    }

    payload.items.forEach(item => {
      const row = document.createElement("tr");
      const code = document.createElement("td");
      const codeStrong = document.createElement("strong");
      codeStrong.textContent = item.container_code || "Unnamed container";
      code.append(codeStrong);
      code.dataset.label = "Container";
      row.append(code);

      const fill = item.fill_percent === null || item.fill_percent === undefined
        ? "No reading"
        : `${formatNumber(item.fill_percent, 2)}% · ${formatNumber(item.capacity_liters, 2)} L capacity`;
      appendCollectionCell(row, fill, "Fill level");
      appendCollectionCell(
        row,
        item.estimated_liters === null || item.estimated_liters === undefined
          ? "—"
          : `${formatNumber(item.estimated_liters, 2)} L`,
        "Estimated volume"
      );

      const sourceCell = document.createElement("td");
      sourceCell.dataset.label = "Source & quality";
      const source = document.createElement("span");
      source.textContent = String(item.source || "unknown").replaceAll("_", " ").toUpperCase();
      const quality = document.createElement("small");
      quality.textContent = item.quality_status
        ? `Quality: ${String(item.quality_status).replaceAll("_", " ")}`
        : "Quality unavailable";
      sourceCell.append(source, quality);
      row.append(sourceCell);

      appendCollectionCell(row, item.measured_at ? formatTimestamp(item.measured_at) : "No reading", "Measured at");
      const decisionCell = document.createElement("td");
      decisionCell.dataset.label = "Decision";
      const decision = document.createElement("span");
      decision.className = `collection-decision ${item.eligible ? "is-eligible" : "is-excluded"}`;
      decision.textContent = decisionLabels[item.reason] || String(item.reason || "Unknown decision").replaceAll("_", " ");
      decisionCell.append(decision);
      row.append(decisionCell);
      collectionUI.rows.append(row);
    });

    setCollectionState("content");
  }

  function setFleetState(state, message = "") {
    fleetUI.state.hidden = state === "content" || state === "empty";
    fleetUI.state.className = `fleet-state${state === "loading" ? " is-loading" : state === "error" ? " is-error" : state === "empty" ? " is-empty" : ""}`;
    fleetUI.state.textContent = message;
    fleetUI.refresh.disabled = state === "loading";
  }

  function setFleetRowsPlaceholder(titleText, detailText) {
    fleetUI.rows.replaceChildren();
    const row = document.createElement("tr");
    row.className = "fleet-empty-row";
    const cell = document.createElement("td");
    cell.colSpan = 7;
    const empty = document.createElement("div");
    empty.className = "fleet-empty";
    const title = document.createElement("strong");
    title.textContent = titleText;
    const detail = document.createElement("p");
    detail.textContent = detailText;
    empty.append(title, detail);
    cell.append(empty);
    row.append(cell);
    fleetUI.rows.append(row);
  }

  const fleetStatusLabels = {
    available: "Available",
    in_service: "In service",
    maintenance: "Maintenance",
    disabled: "Disabled",
    unknown: "Unknown"
  };

  const fleetExclusionLabels = {
    vehicle_in_service: "Currently in service",
    vehicle_maintenance: "Under maintenance",
    vehicle_disabled: "Disabled",
    invalid_status: "Unrecognized vehicle status",
    invalid_capacity: "Invalid capacity configuration",
    invalid_operational_limits: "Invalid reload or shift limit",
    start_depot_inactive: "Start depot is inactive",
    reload_depot_inactive: "Reload depot is inactive",
    end_depot_inactive: "End depot is inactive"
  };

  function appendFleetCell(row, label, value) {
    const cell = document.createElement("td");
    cell.dataset.label = label;
    cell.textContent = value;
    row.append(cell);
    return cell;
  }

  function renderFleet(payload) {
    if (!payload || payload.data_origin !== "database" || payload.read_only !== true ||
        payload.isolation_level !== "repeatable read" || !payload.summary || !Array.isArray(payload.items)) {
      throw new Error("The API returned an unexpected Fleet snapshot response.");
    }

    const summary = payload.summary;
    fleetUI.total.textContent = formatNumber(summary.total_vehicles, 0);
    fleetUI.eligible.textContent = formatNumber(summary.eligible_vehicles, 0);
    fleetUI.excluded.textContent = formatNumber(summary.excluded_vehicles, 0);
    fleetUI.capacity.textContent = summary.registered_capacity_liters === null || summary.registered_capacity_liters === undefined
      ? "Incomplete"
      : `${formatNumber(summary.registered_capacity_liters, 1)} L`;
    fleetUI.capacityHelp.textContent = summary.capacity_data_complete
      ? `Eligible one-trip capacity: ${formatNumber(summary.eligible_one_trip_capacity_liters, 1)} L`
      : "At least one capacity value is invalid; total omitted";
    fleetUI.scope.className = "fleet-scope is-connected";
    fleetUI.sourceLabel.textContent = "DATABASE-BACKED · READ ONLY";
    fleetUI.updated.textContent = `SNAPSHOT ${formatTimestamp(payload.captured_at)}`;
    fleetUI.snapshotLabel.textContent = summary.capacity_data_complete
      ? `REPEATABLE READ · READ ONLY · ${formatTimestamp(payload.captured_at)}`
      : `REPEATABLE READ · READ ONLY · CAPACITY DATA INCOMPLETE · ${formatTimestamp(payload.captured_at)}`;
    fleetUI.rows.replaceChildren();

    if (payload.items.length === 0) {
      setFleetRowsPlaceholder("No vehicles registered", "The database snapshot succeeded, but no vehicle records were returned.");
      setFleetState("empty");
      return;
    }

    payload.items.forEach(item => {
      const row = document.createElement("tr");
      const codeCell = document.createElement("td");
      codeCell.dataset.label = "Vehicle";
      const code = document.createElement("strong");
      code.textContent = item.code || "Unnamed vehicle";
      codeCell.append(code);
      row.append(codeCell);

      const statusCell = document.createElement("td");
      statusCell.dataset.label = "Operational status";
      const status = document.createElement("span");
      status.className = `fleet-status status-${String(item.operational_status || "unknown")}`;
      status.textContent = fleetStatusLabels[item.operational_status] || fleetStatusLabels.unknown;
      statusCell.append(status);
      row.append(statusCell);

      appendFleetCell(
        row,
        "Capacity",
        item.capacity_liters === null || item.capacity_liters === undefined
          ? "Unavailable"
          : `${formatNumber(item.capacity_liters, 1)} L`
      );
      appendFleetCell(
        row,
        "Reload limit",
        item.max_reloads === null || item.max_reloads === undefined
          ? "Unavailable"
          : formatNumber(item.max_reloads, 0)
      );
      appendFleetCell(
        row,
        "Shift limit",
        item.shift_limit_minutes === null || item.shift_limit_minutes === undefined
          ? "Unavailable"
          : `${formatNumber(item.shift_limit_minutes, 0)} min`
      );

      const depotCell = document.createElement("td");
      depotCell.dataset.label = "Depot configuration";
      const depotLines = [
        ["Start", item.start_depot_node_id, item.start_depot_active],
        ["Reload", item.reload_depot_node_id, item.reload_depot_active],
        ["End", item.end_depot_node_id, item.end_depot_active]
      ];
      depotLines.forEach(([kind, nodeId, active]) => {
        const line = document.createElement("small");
        line.className = active ? "fleet-depot-active" : "fleet-depot-inactive";
        line.textContent = `${kind}: ${nodeId || "Unavailable"} · ${active ? "Active" : "Inactive"}`;
        depotCell.append(line);
      });
      row.append(depotCell);

      const eligibilityCell = document.createElement("td");
      eligibilityCell.dataset.label = "Planning eligibility";
      const eligibility = document.createElement("span");
      eligibility.className = `fleet-eligibility ${item.eligible_for_planning ? "is-eligible" : "is-excluded"}`;
      eligibility.textContent = item.eligible_for_planning
        ? "Eligible"
        : fleetExclusionLabels[item.exclusion_reason] || String(item.exclusion_reason || "Excluded").replaceAll("_", " ");
      eligibilityCell.append(eligibility);
      row.append(eligibilityCell);
      fleetUI.rows.append(row);
    });

    setFleetState("content");
  }

  async function loadFleet() {
    const requestSequence = ++fleetRequestSequence;
    const controller = new AbortController();
    const timeoutId = window.setTimeout(() => controller.abort(), 15000);
    fleetUI.scope.className = "fleet-scope is-loading";
    fleetUI.sourceLabel.textContent = "CONNECTING TO DATABASE";
    fleetUI.updated.textContent = "LOADING";
    fleetUI.total.textContent = "—";
    fleetUI.eligible.textContent = "—";
    fleetUI.excluded.textContent = "—";
    fleetUI.capacity.textContent = "—";
    fleetUI.capacityHelp.textContent = "Awaiting a verified vehicle snapshot";
    fleetUI.snapshotLabel.textContent = "Capturing a read-only database snapshot…";
    setFleetRowsPlaceholder("Loading vehicle register", "Waiting for the read-only Fleet Intelligence snapshot.");
    setFleetState("loading", "Loading registered vehicles and planning eligibility from the database…");

    try {
      const response = await fetch("/api/v1/fleet/overview", {
        method: "GET",
        headers: { Accept: "application/json" },
        cache: "no-store",
        signal: controller.signal
      });
      const body = await response.json().catch(() => null);
      if (!response.ok) {
        const message = body && body.detail && body.detail.message;
        throw new Error(message || `The Fleet API returned HTTP ${response.status}.`);
      }
      if (requestSequence !== fleetRequestSequence) return;
      renderFleet(body);
    } catch (error) {
      if (requestSequence !== fleetRequestSequence) return;
      const message = error && error.name === "AbortError"
        ? "The Fleet request timed out. Check the database service and try again."
        : error instanceof TypeError
          ? "Could not reach the DAWR API. Confirm the backend is running and try again."
          : error instanceof Error
            ? error.message
            : "The Fleet API could not be reached. Check the backend and try again.";
      fleetUI.scope.className = "fleet-scope is-error";
      fleetUI.sourceLabel.textContent = "DATABASE UNAVAILABLE";
      fleetUI.updated.textContent = "NOT CONNECTED";
      fleetUI.total.textContent = "—";
      fleetUI.eligible.textContent = "—";
      fleetUI.excluded.textContent = "—";
      fleetUI.capacity.textContent = "—";
      fleetUI.capacityHelp.textContent = "No verified capacity summary is available";
      fleetUI.snapshotLabel.textContent = "No verified fleet snapshot is available.";
      setFleetRowsPlaceholder("No verified fleet snapshot", message);
      setFleetState("error", message);
    } finally {
      window.clearTimeout(timeoutId);
    }
  }

  function renderOverview(payload) {
    if (!payload || !payload.summary || !Array.isArray(payload.items)) {
      throw new Error("The API returned an unexpected collection overview response.");
    }

    overview.total.textContent = formatNumber(payload.summary.total_containers, 0);
    overview.eligible.textContent = formatNumber(payload.summary.eligible_containers, 0);
    overview.excluded.textContent = formatNumber(payload.summary.excluded_containers, 0);
    overview.volume.textContent = `${formatNumber(payload.summary.estimated_collection_liters, 2)} L`;
    overview.updated.textContent = `Evaluated ${formatTimestamp(payload.evaluated_at)}`;
    overview.modeLabel.textContent = `Policy: ${String(payload.mode || "unknown").toUpperCase()}`;
    overview.rows.replaceChildren();

    payload.items.forEach(item => {
      const row = document.createElement("tr");
      const codeCell = document.createElement("td");
      const code = document.createElement("strong");
      code.className = "overview-container-code";
      code.textContent = item.container_code || "Unnamed container";
      codeCell.append(code);
      row.append(codeCell);

      appendCell(
        row,
        item.fill_percent === null || item.fill_percent === undefined
          ? "—"
          : `${formatNumber(item.fill_percent, 2)}% of ${formatNumber(item.capacity_liters, 2)} L`
      );
      appendCell(
        row,
        item.estimated_liters === null || item.estimated_liters === undefined
          ? "—"
          : `${formatNumber(item.estimated_liters, 2)} L`
      );

      const sourceCell = document.createElement("td");
      const source = document.createElement("span");
      source.className = "overview-source-tag";
      source.textContent = String(item.source || "unknown").replaceAll("_", " ").toUpperCase();
      const quality = document.createElement("small");
      quality.className = "overview-source-meta";
      quality.textContent = item.quality_status
        ? `Quality: ${String(item.quality_status).replaceAll("_", " ")}`
        : "Quality unavailable";
      sourceCell.append(source, quality);
      row.append(sourceCell);

      appendCell(row, item.measured_at ? formatTimestamp(item.measured_at) : "No reading");

      const decisionCell = document.createElement("td");
      const decision = document.createElement("span");
      decision.className = `overview-decision-tag ${item.eligible ? "is-eligible" : "is-excluded"}`;
      decision.textContent = decisionLabels[item.reason] || String(item.reason || "Unknown decision").replaceAll("_", " ");
      decisionCell.append(decision);
      row.append(decisionCell);
      overview.rows.append(row);
    });

    setOverviewState(payload.items.length === 0 ? "empty" : "content");
  }

  async function loadOverview() {
    const requestSequence = ++overviewRequestSequence;
    const controller = new AbortController();
    const timeoutId = window.setTimeout(() => controller.abort(), 15000);
    setOverviewState("loading");
    setCollectionState("loading", "Loading the current database-backed collection decisions…");
    setCollectionRowsPlaceholder("Loading container decisions", "Waiting for the read-only Collection Intelligence response.");
    overview.updated.textContent = "Updating…";
    overview.sourceLabel.textContent = "CONNECTING";
    collectionUI.sourceLabel.textContent = "CONNECTING TO DATABASE";
    collectionUI.updated.textContent = "LOADING";

    try {
      const response = await fetch("/api/v1/collection/overview?mode=simulation", {
        method: "GET",
        headers: { Accept: "application/json" },
        cache: "no-store",
        signal: controller.signal
      });
      const body = await response.json().catch(() => null);
      if (!response.ok) {
        const message = body && body.detail && body.detail.message;
        throw new Error(message || `The collection API returned HTTP ${response.status}.`);
      }
      if (requestSequence !== overviewRequestSequence) return;
      renderOverview(body);
      renderCollection(body);
      overview.sourceLabel.textContent = "DATABASE-BACKED";
    } catch (error) {
      if (requestSequence !== overviewRequestSequence) return;
      overview.errorMessage.textContent = error && error.name === "AbortError"
        ? "The collection request timed out. Check the database service and try again."
        : error instanceof TypeError
          ? "Could not reach the DAWR API. Confirm the backend is running and try again."
          : error instanceof Error
            ? error.message
            : "The collection API could not be reached. Check the backend and try again.";
      overview.updated.textContent = "Not connected";
      overview.sourceLabel.textContent = "DATABASE UNAVAILABLE";
      collectionUI.sourceLabel.textContent = "DATABASE UNAVAILABLE";
      collectionUI.updated.textContent = "NOT CONNECTED";
      setCollectionRowsPlaceholder("No verified snapshot", "Container rows remain unavailable until the database returns a valid response.", true);
      setOverviewState("error");
      setCollectionState("error", overview.errorMessage.textContent);
    } finally {
      window.clearTimeout(timeoutId);
    }
  }

  overview.refresh.addEventListener("click", loadOverview);
  overview.retry.addEventListener("click", loadOverview);
  collectionUI.refresh.addEventListener("click", loadOverview);
  fleetUI.refresh.addEventListener("click", loadFleet);

  function navigate(pageName, updateHash = true) {
    if (!pages.has(pageName)) return false;
    const pageChanged = currentPage !== pageName;
    currentPage = pageName;
    pages.forEach((element, name) => { element.hidden = name !== pageName; });
    if (secondaryNavigation) {
      secondaryNavigation.open = !["planning", "approvals"].includes(pageName);
    }
    navItems.forEach(item => {
      const active = item.dataset.page === pageName;
      item.classList.toggle("active", active);
      if (active) item.setAttribute("aria-current", "page");
      else item.removeAttribute("aria-current");
    });

    const pageTitles = {
      "overview": "Overview",
      "collection": "Collection",
      "fleet": "Fleet",
      "planning": "Planning",
      "agent-activity": "Execution details",
      "recovery": "Recovery workflow",
      "approvals": "Supervisor review"
    };
    document.title = `DAWR · ${pageTitles[pageName] || "Operations"}`;
    if (updateHash && window.location.hash !== `#${pageName}`) window.location.hash = pageName;
    if (!desktopMedia.matches) closeMobileDrawer();
    window.scrollTo({ top: 0, behavior: "auto" });
    navFeedback.hidden = true;
    if ((pageName === "overview" || pageName === "collection") && pageChanged) loadOverview();
    if (pageName === "fleet" && pageChanged) loadFleet();
    if (pageName === "approvals" && pageChanged) loadApprovals();
    return true;
  }

  navItems.forEach(item => {
    item.addEventListener("click", () => {
      if (item.dataset.page) {
        navigate(item.dataset.page);
        return;
      }
      const label = item.dataset.navLabel || "This page";
      showNotice(`${label} is not connected to this web preview yet. Its design is separate from this working web preview.`);
      if (!desktopMedia.matches) closeMobileDrawer();
    });
  });

  document.querySelector(".brand").addEventListener("click", event => {
    event.preventDefault();
    navigate("planning");
  });

  window.addEventListener("hashchange", () => {
    const requested = window.location.hash.replace(/^#/, "");
    if (!navigate(requested, false)) navigate("planning", false);
  });
  const requestedPage = window.location.hash.replace(/^#/, "");
  if (!navigate(requestedPage, false)) navigate("planning", false);

  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && !desktopMedia.matches) closeMobileDrawer();
  });

  const PENDING_AGENT_RUN_KEY = "dawr.agent.pending-run.v1";

  function getAgentIdempotencyKey(payload) {
    const fingerprint = JSON.stringify(payload);
    try {
      const saved = JSON.parse(window.sessionStorage.getItem(PENDING_AGENT_RUN_KEY) || "null");
      if (saved && saved.fingerprint === fingerprint && typeof saved.key === "string") {
        return saved.key;
      }
    } catch { /* Generate a fresh key if session storage is unavailable or malformed. */ }

    const key = window.crypto && typeof window.crypto.randomUUID === "function"
      ? window.crypto.randomUUID()
      : [...window.crypto.getRandomValues(new Uint8Array(16))]
        .map(value => value.toString(16).padStart(2, "0")).join("");
    try {
      window.sessionStorage.setItem(PENDING_AGENT_RUN_KEY, JSON.stringify({ fingerprint, key }));
    } catch { /* The current request remains protected while this page stays open. */ }
    return key;
  }

  function clearAgentIdempotencyKey(key) {
    try {
      const saved = JSON.parse(window.sessionStorage.getItem(PENDING_AGENT_RUN_KEY) || "null");
      if (!key || (saved && saved.key === key)) {
        window.sessionStorage.removeItem(PENDING_AGENT_RUN_KEY);
      }
    } catch { /* Storage may be unavailable. */ }
  }

  async function pollAgentRun(idempotencyKey, maxWaitMs = 900000) {
    const started = Date.now();
    while (Date.now() - started < maxWaitMs) {
      await new Promise(resolve => window.setTimeout(resolve, 1800));
      const response = await fetch(
        `/api/v1/agent/runs/${encodeURIComponent(idempotencyKey)}`,
        { method: "GET", headers: { Accept: "application/json" }, cache: "no-store" }
      );
      const body = await response.json().catch(() => null);
      if (!response.ok) {
        const message = body && body.detail && body.detail.message;
        throw new Error(message || `Agent run status returned HTTP ${response.status}.`);
      }
      if (body && body.status === "completed" && body.result) return body.result;
      if (body && (body.status === "failed" || body.status === "interrupted")) {
        clearAgentIdempotencyKey(idempotencyKey);
        throw new Error(`Agent run ${body.status} (${body.error_code || "unknown_error"}). Review the server diagnostics and any saved draft before starting a new run.`);
      }
      if (!body || body.status !== "running") {
        throw new Error("Agent run returned an unknown persisted status.");
      }
      agentUI.status.textContent = "The request is still running on DAWR. Checking its saved status without starting a duplicate run…";
    }
    throw new Error("DAWR is still processing this run. Its request key is retained; retrying the same goal will not start a duplicate run.");
  }

  async function runAgentGoal() {
    const goal = agentUI.goal.value.trim();
    if (!goal) {
      agentUI.status.textContent = "Enter an operational goal before starting the Agent.";
      agentUI.goal.focus();
      return;
    }

    const payload = {
      goal,
      scenario_id: agentUI.scenarioId.value,
      routing_mode: agentUI.routingMode.value
    };
    const idempotencyKey = getAgentIdempotencyKey(payload);
    const controller = new AbortController();
    const timeoutId = window.setTimeout(() => controller.abort(), 240000);
    agentUI.runButton.disabled = true;
    agentUI.status.classList.remove("is-error");
    agentUI.status.classList.add("is-running");
    agentUI.status.textContent = "Agent is interpreting the goal, selecting tools and waiting for results…";
    agentUI.finalPanel.hidden = true;
    planningUI.results.hidden = true;
    planningUI.openApprovals.hidden = true;
    clearExample();

    try {
      let result;
      try {
        const response = await fetch("/api/v1/agent/run", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Accept: "application/json",
            "Idempotency-Key": idempotencyKey
          },
          cache: "no-store",
          signal: controller.signal,
          body: JSON.stringify(payload)
        });
        const body = await response.json().catch(() => null);
        if (response.status === 202) {
          agentUI.status.textContent = "DAWR accepted this run and is still processing it. Checking its status…";
          result = await pollAgentRun(idempotencyKey);
        } else if (!response.ok) {
          if (response.status >= 500 || (response.status === 409 && body?.detail?.code === "agent_run_previously_failed")) {
            result = await pollAgentRun(idempotencyKey);
          } else {
            const message = body && body.detail && body.detail.message;
            throw new Error(message || `The Agent API returned HTTP ${response.status}.`);
          }
        } else {
          result = body;
        }
      } catch (error) {
        if (!error || error.name !== "AbortError") throw error;
        agentUI.status.textContent = "The browser wait limit was reached. DAWR may still be processing the original run; checking its status without resubmitting…";
        result = await pollAgentRun(idempotencyKey);
      }

      renderAgentRun(result);
      clearAgentIdempotencyKey(idempotencyKey);
      agentUI.status.textContent = result.drafts && result.drafts.length
        ? "DAWR finished. A validated proposal is waiting in Supervisor review."
        : "DAWR finished. No review proposal was saved for this request.";
      if (result.drafts && result.drafts.length) loadApprovals();
    } catch (error) {
      agentUI.status.textContent = error instanceof TypeError
        ? "Could not reach the DAWR API. The request key is retained to prevent accidental duplicate execution."
        : error instanceof Error
          ? error.message
          : "The Agent run failed. Check the backend diagnostics.";
      agentUI.status.classList.add("is-error");
      loadApprovals();
    } finally {
      window.clearTimeout(timeoutId);
      agentUI.status.classList.remove("is-running");
      agentUI.runButton.disabled = false;
    }
  }

  function appendPlanningMetric(container, label, value) {
    const item = document.createElement("div");
    item.className = "planning-metric";
    const name = document.createElement("span");
    name.textContent = label;
    const amount = document.createElement("strong");
    amount.textContent = value;
    item.append(name, amount);
    container.append(item);
  }

  function clearPlanningRouteMapLayers() {
    if (planningRouteMap) {
      planningRouteMapLayers.forEach(layer => planningRouteMap.removeLayer(layer));
    }
    planningRouteMapLayers = [];
    planningRouteMapVehicleLayers = new Map();
  }

  function resetPlanningRouteMap() {
    planningUI.routeMap.hidden = true;
    planningUI.routeMapFallback.hidden = true;
    planningUI.routeMapFallback.textContent = "";
    planningUI.routeMapCanvas.hidden = false;
    planningUI.routeMapCanvas.parentElement.classList.remove("is-fallback");
    planningUI.routeMapDetails.hidden = false;
    planningUI.routeMapDetails.replaceChildren();
    planningUI.routeMapStatus.textContent = "OSRM ROUTE GEOMETRY";
    planningRouteMapPayload = null;
    planningRouteMapActiveVehicle = null;
    planningRouteMapPlanKind = "recovery";
    planningRouteMapTileFailed = false;
    clearPlanningRouteMapLayers();
  }

  function ensurePlanningRouteMap() {
    if (!window.L || !planningUI.routeMapCanvas) return false;
    if (planningRouteMap) return true;

    planningRouteMap = window.L.map(planningUI.routeMapCanvas, {
      zoomControl: true,
      scrollWheelZoom: false,
      preferCanvas: true
    });
    const configuredTileUrl = document.querySelector('meta[name="dawr-map-tile-url"]')?.content;
    const tileUrl = configuredTileUrl || "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
    const tiles = window.L.tileLayer(tileUrl, {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a> contributors'
    });
    tiles.on("tileerror", () => {
      if (planningRouteMapTileFailed) return;
      planningRouteMapTileFailed = true;
      planningUI.routeMapFallback.textContent = "Some map tiles could not be loaded. Route geometry, stop order and validated plan results remain available.";
      planningUI.routeMapFallback.hidden = false;
    });
    tiles.addTo(planningRouteMap);
    return true;
  }

  function planningRouteColor(vehicleCode, fallbackIndex = 0) {
    const match = /^V(\d+)$/i.exec(String(vehicleCode || ""));
    const stableIndex = match ? Math.max(0, Number(match[1]) - 1) : fallbackIndex;
    return PLANNING_ROUTE_COLORS[stableIndex % PLANNING_ROUTE_COLORS.length];
  }

  function createRouteMapPopup(titleText, lines) {
    const popup = document.createElement("div");
    popup.className = "dawr-route-popup";
    const title = document.createElement("strong");
    title.textContent = titleText;
    popup.append(title);
    lines.forEach(lineText => {
      const line = document.createElement("span");
      line.textContent = lineText;
      popup.append(line);
    });
    return popup;
  }

  function createRouteMapMarkerIcon(label, kind, color, shared = false) {
    const marker = document.createElement("span");
    marker.className = kind === "depot"
      ? "dawr-route-depot-icon"
      : `dawr-route-stop-icon${shared ? " is-shared" : ""}`;
    marker.textContent = label;
    if (color) marker.style.backgroundColor = color;
    const size = kind === "depot" ? 24 : shared ? 31 : 25;
    return window.L.divIcon({
      className: "",
      html: marker,
      iconSize: [size, size],
      iconAnchor: [size / 2, size / 2]
    });
  }

  function renderPlanningRouteMapDetails(plan, routeColors) {
    planningUI.routeMapDetails.replaceChildren();
    const list = document.createElement("div");
    list.className = "planning-map-vehicle-list";
    const heading = document.createElement("strong");
    heading.textContent = planningRouteMapPlanKind === "recovery" ? "Recovery vehicles" : "Baseline vehicles";
    planningUI.routeMapDetails.append(heading, list);

    (Array.isArray(plan.routes) ? plan.routes : []).forEach(route => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "planning-map-vehicle-button";
      button.dataset.vehicleCode = route.vehicle_code || "";
      button.setAttribute("aria-pressed", String(route.vehicle_code === planningRouteMapActiveVehicle));
      if (route.vehicle_code === planningRouteMapActiveVehicle) button.classList.add("is-active");

      const swatch = document.createElement("span");
      swatch.className = "planning-map-route-swatch";
      swatch.style.backgroundColor = routeColors.get(route.vehicle_code) || "#52665A";
      const copy = document.createElement("span");
      copy.className = "planning-map-vehicle-copy";
      const title = document.createElement("strong");
      title.textContent = route.vehicle_code || "Vehicle";
      const metrics = document.createElement("small");
      metrics.textContent = `${formatNumber(route.trip_count, 0)} trips · ${formatNumber(route.served_container_ids?.length || 0, 0)} jobs`;
      const costs = document.createElement("small");
      costs.textContent = `${formatNumber(route.distance_km, 2)} km · ${formatNumber(route.duration_minutes, 1)} min`;
      copy.append(title, metrics, costs);
      button.append(swatch, copy);
      button.addEventListener("click", () => {
        setPlanningRouteMapVehicle(route.vehicle_code);
      });
      list.append(button);
    });

    const rationale = document.createElement("div");
    rationale.className = "planning-map-rationale";
    const rationaleTitle = document.createElement("strong");
    rationaleTitle.textContent = "Why this plan";
    const rationaleList = document.createElement("ul");
    [
      "PyVRP selects vehicle assignments and stop order.",
      "OSRM driving matrix supplies directed road-time costs.",
      "Capacity, reload and shift constraints remain enforced.",
      "Independent validation passed; global optimality is not proven."
    ].forEach(text => {
      const item = document.createElement("li");
      item.textContent = text;
      rationaleList.append(item);
    });
    rationale.append(rationaleTitle, rationaleList);
    planningUI.routeMapDetails.append(rationale);

    const excluded = planningRouteMapPayload.excluded_vehicles || [];
    if (planningRouteMapPlanKind === "recovery" && excluded.length) {
      const excludedNote = document.createElement("div");
      excludedNote.className = "planning-map-excluded";
      excludedNote.textContent = excluded.map(item => `${item.vehicle_code} excluded · ${String(item.reason || "unavailable").replaceAll("_", " ")}`).join("; ");
      planningUI.routeMapDetails.append(excludedNote);
    }

    const reconciliation = document.createElement("p");
    reconciliation.className = "planning-map-reconciliation";
    reconciliation.textContent = "Route API legs reconciled with the original planning matrix.";
    planningUI.routeMapDetails.append(reconciliation);
  }

  function setPlanningRouteMapVehicle(vehicleCode) {
    planningRouteMapActiveVehicle = vehicleCode || null;
    planningRouteMapVehicleLayers.forEach((layer, code) => {
      const selected = !planningRouteMapActiveVehicle || code === planningRouteMapActiveVehicle;
      layer.setStyle({
        opacity: selected ? 0.92 : 0.18,
        weight: selected ? 5 : 3
      });
    });
    planningUI.routeMapDetails.querySelectorAll("[data-vehicle-code]").forEach(button => {
      const selected = button.dataset.vehicleCode === planningRouteMapActiveVehicle;
      button.classList.toggle("is-active", selected);
      button.setAttribute("aria-pressed", String(selected));
    });
  }

  function renderPlanningRouteMapPlan(planKind) {
    if (!planningRouteMapPayload || !planningRouteMap) return;
    const plan = planningRouteMapPayload.plans && planningRouteMapPayload.plans[planKind];
    if (!plan || !Array.isArray(plan.routes) || !plan.routes.length) return;

    planningRouteMapPlanKind = planKind;
    planningRouteMapActiveVehicle = null;
    clearPlanningRouteMapLayers();
    planningUI.routeMapPlanButtons.forEach(button => {
      const active = button.dataset.routeMapPlan === planKind;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", String(active));
    });

    const boundsLayers = [];
    const routeColors = new Map();
    plan.routes.forEach((route, index) => {
      const color = planningRouteColor(route.vehicle_code, index);
      routeColors.set(route.vehicle_code, color);
      const rawCoordinates = route.geometry && route.geometry.coordinates;
      if (!Array.isArray(rawCoordinates) || rawCoordinates.length < 2) return;
      const latLngs = rawCoordinates.map(point => [Number(point[1]), Number(point[0])]);
      if (latLngs.some(point => !Number.isFinite(point[0]) || !Number.isFinite(point[1]))) return;
      const line = window.L.polyline(latLngs, {
        color,
        weight: 5,
        opacity: 0.92,
        lineCap: "round",
        lineJoin: "round"
      }).addTo(planningRouteMap);
      planningRouteMapLayers.push(line);
      planningRouteMapVehicleLayers.set(route.vehicle_code, line);
      boundsLayers.push(line);
    });

    const markerGroups = new Map();
    plan.routes.forEach((route, routeIndex) => {
      const color = routeColors.get(route.vehicle_code) || planningRouteColor(route.vehicle_code, routeIndex);
      (Array.isArray(route.waypoints) ? route.waypoints : []).forEach(waypoint => {
        if (!Array.isArray(waypoint.coordinates) || waypoint.coordinates.length < 2) return;
        const longitude = Number(waypoint.coordinates[0]);
        const latitude = Number(waypoint.coordinates[1]);
        if (!Number.isFinite(longitude) || !Number.isFinite(latitude)) return;
        const kind = waypoint.kind === "depot" ? "depot" : "collection";
        const key = `${kind}:${latitude.toFixed(6)}:${longitude.toFixed(6)}`;
        if (!markerGroups.has(key)) markerGroups.set(key, []);
        markerGroups.get(key).push({ ...waypoint, vehicle_code: route.vehicle_code, color });
      });
    });

    markerGroups.forEach(items => {
      const first = items[0];
      const isDepot = first.kind === "depot";
      const uniqueVehicles = [...new Set(items.map(item => item.vehicle_code))];
      const uniqueNumbers = [...new Set(items.map(item => item.visit_number).filter(Number.isInteger))].sort((a, b) => a - b);
      const shared = items.length > 1;
      let markerLabel = "D";
      if (!isDepot) {
        markerLabel = items.length === 1
          ? String(uniqueNumbers[0] || "•")
          : uniqueVehicles.length === 1 && uniqueNumbers.length > 1 && uniqueNumbers.every((value, index) => index === 0 || value === uniqueNumbers[index - 1] + 1)
            ? `${uniqueNumbers[0]}–${uniqueNumbers[uniqueNumbers.length - 1]}`
            : `${items.length}×`;
      }
      const markerColor = uniqueVehicles.length === 1 ? first.color : "#344B66";
      const icon = createRouteMapMarkerIcon(markerLabel, isDepot ? "depot" : "collection", markerColor, shared);
      const marker = window.L.marker([Number(first.coordinates[1]), Number(first.coordinates[0])], {
        icon,
        keyboard: true,
        title: isDepot ? "Depot / reload point" : `${items.length} collection stop${items.length === 1 ? "" : "s"}`
      }).addTo(planningRouteMap);
      const popupLines = [...new Set(items.map(item => {
        if (item.kind === "depot") return `${item.vehicle_code} · ${item.label}`;
        return `${item.vehicle_code} · Stop ${item.visit_number} · ${item.label} · ${formatNumber(item.pickup_liters, 0)} L`;
      }))];
      marker.bindPopup(createRouteMapPopup(isDepot ? "Depot / reload point" : "Collection access point", popupLines));
      planningRouteMapLayers.push(marker);
      boundsLayers.push(marker);
    });

    renderPlanningRouteMapDetails(plan, routeColors);
    if (boundsLayers.length) {
      const bounds = window.L.featureGroup(boundsLayers).getBounds();
      if (bounds.isValid()) planningRouteMap.fitBounds(bounds.pad(0.12), { maxZoom: 15 });
    }
    window.requestAnimationFrame(() => planningRouteMap && planningRouteMap.invalidateSize({ pan: false }));
  }

  function renderPlanningRouteMap(routeMap) {
    resetPlanningRouteMap();
    if (!routeMap || routeMap.status === "not_applicable" || routeMap.status === "incomplete") return;

    planningUI.routeMap.hidden = false;
    if (routeMap.status !== "ready") {
      planningUI.routeMapStatus.textContent = "MAP UNAVAILABLE";
      planningUI.routeMapCanvas.hidden = true;
      planningUI.routeMapCanvas.parentElement.classList.add("is-fallback");
      planningUI.routeMapFallback.textContent = "Road geometry could not be retrieved for every planned route. The validated plan and ordered vehicle stops remain available below; map failure does not invalidate the plan.";
      planningUI.routeMapFallback.hidden = false;
      planningUI.routeMapDetails.hidden = true;
      return;
    }

    planningRouteMapPayload = routeMap;
    planningUI.routeMapStatus.textContent = "ROUTE GEOMETRY RECONCILED";
    planningUI.routeMapDetails.hidden = false;
    if (!ensurePlanningRouteMap()) {
      planningUI.routeMapCanvas.hidden = true;
      planningUI.routeMapCanvas.parentElement.classList.add("is-fallback");
      planningUI.routeMapFallback.textContent = "The interactive map library is unavailable. The validated plan and ordered vehicle stops remain available below.";
      planningUI.routeMapFallback.hidden = false;
      return;
    }
    planningUI.routeMapCanvas.hidden = false;
    renderPlanningRouteMapPlan("recovery");
  }

  planningUI.routeMapPlanButtons.forEach(button => {
    button.addEventListener("click", () => {
      renderPlanningRouteMapPlan(button.dataset.routeMapPlan);
    });
  });

  function renderPlanningResults(payload) {
    planningUI.results.hidden = false;
    planningUI.provenance.textContent = `${String(payload.data_provenance || "unknown").toUpperCase()} · ${payload.simulation ? "SIMULATION" : "NON-SIMULATION"}`;
    resetPlanningRouteMap();
    planningUI.planGrid.replaceChildren();
    planningUI.comparisonGrid.replaceChildren();
    planningUI.reassignments.replaceChildren();
    planningUI.comparison.hidden = true;
    planningUI.weatherCard.hidden = true;
    planningUI.weatherMetrics.replaceChildren();

    const toolResults = Array.isArray(payload.tool_results) ? payload.tool_results : [];
    const weatherResult = toolResults.find(item =>
      item && item.tool_name === "get_operational_weather" && item.ok === true &&
      item.output && item.output.provider === "Open-Meteo Forecast API"
    );
    if (weatherResult) {
      const weather = weatherResult.output;
      const current = weather.current || {};
      const outlook = weather.next_six_hours || {};
      planningUI.weatherLocation.textContent = `Synthetic scenario centroid · ${formatNumber(weather.latitude, 4)}, ${formatNumber(weather.longitude, 4)} · ${current.time || "time unavailable"}`;
      appendPlanningMetric(planningUI.weatherMetrics, "Temperature", `${formatNumber(current.temperature_c, 1)} °C`);
      appendPlanningMetric(planningUI.weatherMetrics, "Humidity", `${formatNumber(current.relative_humidity_percent, 0)}%`);
      appendPlanningMetric(planningUI.weatherMetrics, "Current precipitation", `${formatNumber(current.precipitation_mm, 1)} mm`);
      appendPlanningMetric(planningUI.weatherMetrics, "Wind speed", `${formatNumber(current.wind_speed_kmh, 1)} km/h`);
      appendPlanningMetric(planningUI.weatherMetrics, "Max rain probability · 6h", `${formatNumber(outlook.maximum_precipitation_probability_percent, 0)}%`);
      appendPlanningMetric(planningUI.weatherMetrics, "Forecast precipitation · 6h", `${formatNumber(outlook.total_precipitation_mm, 1)} mm`);
      planningUI.weatherCard.hidden = false;
    }

    const plans = toolResults.filter(item =>
      item && item.ok === true &&
      ["preview_collection_plan", "simulate_vehicle_failure"].includes(item.tool_name) &&
      item.output && item.output.valid === true &&
      item.output.validation && item.output.validation.valid === true
    );
    if (!plans.length) {
      const empty = document.createElement("article");
      empty.className = "panel planning-no-plan";
      const title = document.createElement("strong");
      title.textContent = "No independently validated plan was returned";
      const detail = document.createElement("p");
      detail.textContent = "Review the Agent execution trace for solver, routing or validation results. A failed or unvalidated candidate is not displayed as a usable plan.";
      empty.append(title, detail);
      planningUI.planGrid.append(empty);
    }

    plans.forEach(item => {
      const plan = item.output;
      const card = document.createElement("article");
      card.className = "panel planning-plan-card";
      const header = document.createElement("div");
      header.className = "planning-plan-heading";
      const heading = document.createElement("div");
      const title = document.createElement("h3");
      title.textContent = item.tool_name === "simulate_vehicle_failure" ? "Recovery plan" : "Baseline plan";
      const identifier = document.createElement("small");
      identifier.textContent = plan.plan_id || "Plan identifier unavailable";
      heading.append(title, identifier);
      const status = document.createElement("span");
      status.className = "planning-validation-tag";
      status.textContent = "INDEPENDENTLY VALIDATED";
      header.append(heading, status);
      card.append(header);

      const metrics = document.createElement("div");
      metrics.className = "planning-summary-grid";
      appendPlanningMetric(metrics, "Jobs served", formatNumber(plan.served_job_count, 0));
      appendPlanningMetric(metrics, "Vehicle routes", formatNumber(plan.route_count, 0));
      appendPlanningMetric(metrics, "Total vehicle time", `${formatNumber(plan.total_vehicle_minutes, 1)} min`);
      appendPlanningMetric(metrics, "Total distance", `${formatNumber(plan.total_distance_km, 2)} km`);
      card.append(metrics);

      const meta = document.createElement("p");
      meta.className = "planning-plan-meta";
      meta.textContent = `Solver: ${plan.solver || "unknown"} · Routing matrix: ${plan.matrix_source || "unknown"} · Optimality proven: ${plan.optimality_proven === true ? "Yes" : "No"}`;
      card.append(meta);

      const routesHeading = document.createElement("h4");
      routesHeading.textContent = "Vehicle assignments";
      card.append(routesHeading);
      const routes = document.createElement("div");
      routes.className = "planning-route-grid";
      (Array.isArray(plan.routes) ? plan.routes : []).forEach(route => {
        const routeCard = document.createElement("div");
        routeCard.className = "planning-route-card";
        const routeTitle = document.createElement("strong");
        routeTitle.textContent = route.vehicle_code || "Vehicle";
        const routeMeta = document.createElement("p");
        routeMeta.textContent = `${formatNumber(route.trip_count, 0)} trips · ${formatNumber(route.reload_count, 0)} reloads · ${formatNumber(route.duration_minutes, 1)} min · ${formatNumber(route.distance_km, 2)} km`;
        const served = document.createElement("small");
        const containers = Array.isArray(route.served_container_ids) ? route.served_container_ids : [];
        served.textContent = containers.length
          ? `Visit order: ${containers.map((container, index) => `${index + 1}. ${String(container).replace(/^SIM-/, "")}`).join(" → ")}`
          : "No collection stops assigned";
        routeCard.append(routeTitle, routeMeta, served);
        routes.append(routeCard);
      });
      card.append(routes);
      planningUI.planGrid.append(card);
    });

    renderPlanningRouteMap(payload.route_map);

    const comparisonResult = toolResults.find(item =>
      item && item.tool_name === "compare_plan_scenarios" && item.ok === true &&
      item.output && item.output.both_plans_independently_validated === true
    );
    if (comparisonResult) {
      const comparison = comparisonResult.output;
      const delta = comparison.delta || {};
      const signed = value => {
        const number = Number(value);
        return Number.isFinite(number) ? `${number > 0 ? "+" : ""}${formatNumber(number, 2)}` : "—";
      };
      appendPlanningMetric(planningUI.comparisonGrid, "Vehicle minutes · Δ", `${signed(delta.total_vehicle_minutes && delta.total_vehicle_minutes.absolute)} min`);
      appendPlanningMetric(planningUI.comparisonGrid, "Fleet makespan · Δ", `${signed(delta.fleet_makespan_minutes && delta.fleet_makespan_minutes.absolute)} min`);
      appendPlanningMetric(planningUI.comparisonGrid, "Distance · Δ", `${signed(delta.total_distance_km && delta.total_distance_km.absolute)} km`);
      appendPlanningMetric(planningUI.comparisonGrid, "Route count · Δ", signed(delta.route_count));
      const reassigned = Array.isArray(comparison.reassigned_jobs) ? comparison.reassigned_jobs : [];
      const unassigned = Array.isArray(comparison.unassigned_jobs) ? comparison.unassigned_jobs : [];
      const newlyAssigned = Array.isArray(comparison.newly_assigned_jobs) ? comparison.newly_assigned_jobs : [];
      const summary = document.createElement("p");
      summary.textContent = `${reassigned.length} reassigned · ${unassigned.length} unassigned · ${newlyAssigned.length} newly assigned. Values are computed by the backend comparison tool.`;
      planningUI.reassignments.append(summary);
      planningUI.comparison.hidden = false;
    }

    const hasDraft = Array.isArray(payload.drafts) && payload.drafts.length > 0;
    planningUI.openApprovals.hidden = !hasDraft;
  }

  function renderAgentRun(payload) {
    agentUI.finalPanel.hidden = false;
    agentUI.runId.textContent = payload.run_id ? `RUN ${payload.run_id.slice(0, 8)}` : "";
    agentUI.finalText.textContent = payload.final_text || "The Agent returned no final text.";
    const routeGeometryRequests = Number(payload.timing && payload.timing.route_geometry_requests || 0);
    const routeGeometryMs = Number(payload.timing && payload.timing.route_geometry_ms);
    const runMeta = [
      `${String(payload.provider || "unknown").toUpperCase()} · ${payload.model || "model unavailable"}`,
      `${formatNumber(payload.model_rounds, 0)} model rounds`,
      `${formatNumber(payload.timing && payload.timing.total_wall_ms, 0)} ms total`,
      `Scenario: ${payload.scenario_id || "unknown"}`,
      `Routing: ${payload.routing_mode || "unknown"}`
    ];
    if (routeGeometryRequests > 0 && Number.isFinite(routeGeometryMs)) {
      runMeta.push(`Route geometry: ${routeGeometryRequests} requests · ${formatNumber(routeGeometryMs, 3)} ms`);
    }
    agentUI.meta.textContent = runMeta.join("  ·  ");

    const external = Array.isArray(payload.external_tools_used) ? payload.external_tools_used : [];
    agentUI.externalTools.replaceChildren();
    if (external.length) {
      external.forEach(item => {
        const tag = document.createElement("span");
        tag.className = "external-tool-tag";
        tag.textContent = `${item.name} · ${item.type}`;
        agentUI.externalTools.append(tag);
      });
    } else {
      const note = document.createElement("span");
      note.className = "external-tool-warning";
      note.textContent = "No external integration was confirmed in this run.";
      agentUI.externalTools.append(note);
    }
    if (Number(payload.external_tool_count || 0) < 2) {
      const warning = document.createElement("span");
      warning.className = "external-tool-warning";
      warning.textContent = "Fewer than two external API calls were confirmed in this run. Local SQLite persistence is reported separately and does not count as an external tool.";
      agentUI.externalTools.append(warning);
    }
    renderPlanningResults(payload);

    const audit = Array.isArray(payload.tool_audit) ? payload.tool_audit : [];
    const results = Array.isArray(payload.tool_results) ? payload.tool_results : [];
    traceList.replaceChildren();
    if (!audit.length) {
      clearExample();
      return;
    }
    emptyState.hidden = true;
    demoTrace.hidden = false;
    demoTrace.querySelector(".demo-label").lastChild.textContent = " REAL SYNTHETIC RUN";
    demoTrace.querySelector(".demo-disclaimer").textContent = "Actual tool-call audit from this run. Scenario data is synthetic; no operational dispatch occurred.";
    document.getElementById("trace-kind-label").textContent = "ACTUAL RUN";

    audit.forEach((item, index) => {
      const result = results[index] || {};
      const row = document.createElement("button");
      row.type = "button";
      row.className = "trace-item";
      row.setAttribute("aria-pressed", "false");
      const number = document.createElement("span");
      number.className = "trace-index";
      number.textContent = String(index + 1).padStart(2, "0");
      const copy = document.createElement("span");
      copy.className = "trace-item-copy";
      const name = document.createElement("strong");
      name.textContent = item.tool_name;
      const description = document.createElement("small");
      description.textContent = `${item.status} · ${formatNumber(item.duration_ms, 1)} ms`;
      copy.append(name, description);
      const state = document.createElement("span");
      state.className = "trace-item-status";
      state.textContent = item.status === "success" ? "SUCCESS" : item.status.toUpperCase();
      row.append(number, copy, state);
      row.addEventListener("click", () => selectRealTrace(item, result, index, row));
      traceList.append(row);
    });
    const first = traceList.querySelector(".trace-item");
    if (first) selectRealTrace(audit[0], results[0] || {}, 0, first);
  }

  function selectRealTrace(item, result, index, selectedButton) {
    traceList.querySelectorAll(".trace-item").forEach(row => {
      row.setAttribute("aria-pressed", String(row === selectedButton));
    });
    inspectorEmpty.hidden = true;
    inspectorDetail.hidden = false;
    const kind = document.getElementById("inspector-kind-label");
    kind.lastChild.textContent = " ACTUAL TOOL CALL";
    document.getElementById("detail-step").textContent = `CALL ${String(index + 1).padStart(2, "0")}`;
    document.getElementById("detail-title").textContent = item.tool_name || "Unknown tool";
    document.getElementById("detail-description").textContent = `${item.status || "unknown"} · ${formatNumber(item.duration_ms, 1)} ms`;
    document.getElementById("detail-arguments-label").textContent = "Actual arguments";
    document.getElementById("detail-arguments-help").textContent = "Arguments recorded by the local allowlisted tool executor.";
    document.getElementById("detail-result-label").textContent = "Actual tool result";
    document.getElementById("detail-arguments").textContent = JSON.stringify(item.arguments || {}, null, 2);
    document.getElementById("detail-result").textContent = JSON.stringify(
      result.output !== undefined ? result.output : { error_code: item.error_code },
      null,
      2
    );
    fields.tool.textContent = item.tool_name || "—";
    fields.status.textContent = item.status || "—";
    fields.error.textContent = item.error_code || "None";
    fields.duration.textContent = `${formatNumber(item.duration_ms, 1)} ms`;
  }

  function syncScenarioRouting() {
    if (!agentUI.scenarioId || !agentUI.routingMode) return;
    const roadAligned = agentUI.scenarioId.value === "synthetic_vehicle_failure_osrm_v1";
    agentUI.routingMode.value = roadAligned ? "osrm_driving" : "offline_estimated";
    agentUI.routingMode.disabled = true;
    const routingDisplay = document.getElementById("planning-routing-display");
    if (routingDisplay) {
      routingDisplay.textContent = roadAligned
        ? "OSRM driving matrix · external road service"
        : "Offline estimate · local approximation";
    }
  }
  if (agentUI.scenarioId) syncScenarioRouting();

  agentUI.runButton.addEventListener("click", runAgentGoal);
  planningUI.openTrace.addEventListener("click", () => navigate("agent-activity"));
  planningUI.openApprovals.addEventListener("click", () => navigate("approvals"));

  const examples = [
    {
      id: "01", tool: "get_collection_status", title: "Read collection status",
      description: "Illustrates how a read-only collection status call could appear in the trace.",
      arguments: { illustrative: true, not_a_real_request: true, example_step: 1 },
      result: "A real connected session would display the validated collection status and its source provenance here. No database was queried in this preview."
    },
    {
      id: "02", tool: "preview_collection_plan", title: "Preview a collection plan",
      description: "Illustrates a planning preview recorded in the current Agent session.",
      arguments: { illustrative: true, not_a_real_request: true, example_step: 2 },
      result: "A real connected session would display the plan preview and validation summary here. No planner or solver was executed in this preview."
    },
    {
      id: "03", tool: "simulate_vehicle_failure", title: "Simulate a vehicle disruption",
      description: "Illustrates how a disruption scenario tool call could be inspected.",
      arguments: { illustrative: true, not_a_real_request: true, example_step: 3 },
      result: "A real connected session would display the scenario outcome and affected work here. No vehicle-failure simulation was run."
    },
    {
      id: "04", tool: "compare_plan_scenarios", title: "Compare planning scenarios",
      description: "Illustrates how a scenario comparison could appear in the execution trace.",
      arguments: { illustrative: true, not_a_real_request: true, example_step: 4 },
      result: "A real connected session would display the comparison output for a shared snapshot here. No plans were calculated or compared."
    }
  ];

  const loadButton = document.getElementById("load-example");
  const clearButton = document.getElementById("clear-example");
  const emptyState = document.getElementById("trace-empty");
  const demoTrace = document.getElementById("demo-trace");
  const traceList = document.getElementById("trace-list");
  const inspectorEmpty = document.getElementById("inspector-empty");
  const inspectorDetail = document.getElementById("inspector-detail");
  const fields = {
    tool: document.getElementById("field-tool"),
    status: document.getElementById("field-status"),
    error: document.getElementById("field-error"),
    duration: document.getElementById("field-duration")
  };

  function selectExample(item, selectedButton) {
    traceList.querySelectorAll(".trace-item").forEach(row => {
      row.setAttribute("aria-pressed", String(row === selectedButton));
    });
    inspectorEmpty.hidden = true;
    inspectorDetail.hidden = false;
    document.getElementById("detail-step").textContent = `STEP ${item.id}`;
    document.getElementById("detail-title").textContent = item.tool;
    document.getElementById("detail-description").textContent = item.description;
    document.getElementById("detail-arguments").textContent = JSON.stringify(item.arguments, null, 2);
    document.getElementById("detail-result").textContent = item.result;
    fields.tool.textContent = item.tool;
    fields.status.textContent = "Illustrative";
    fields.error.textContent = "Not applicable";
    fields.duration.textContent = "Not measured";
  }

  function loadExample() {
    traceList.replaceChildren();
    document.getElementById("trace-kind-label").textContent = "EXAMPLE TRACE";
    document.getElementById("inspector-kind-label").lastChild.textContent = " EXAMPLE DATA";
    document.getElementById("detail-arguments-label").textContent = "Illustrative arguments";
    document.getElementById("detail-arguments-help").textContent = "Example structure only — not a validated live tool request.";
    document.getElementById("detail-result-label").textContent = "Illustrative result";
    examples.forEach(item => {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "trace-item";
      row.setAttribute("aria-pressed", "false");
      row.setAttribute("aria-label", `Inspect example step ${item.id}: ${item.tool}`);
      const index = document.createElement("span");
      index.className = "trace-index";
      index.textContent = item.id;
      const copy = document.createElement("span");
      copy.className = "trace-item-copy";
      const name = document.createElement("strong");
      name.textContent = item.tool;
      const description = document.createElement("small");
      description.textContent = item.title;
      copy.append(name, description);
      const status = document.createElement("span");
      status.className = "trace-item-status";
      status.textContent = "EXAMPLE";
      row.append(index, copy, status);
      row.addEventListener("click", () => selectExample(item, row));
      traceList.append(row);
    });
    emptyState.hidden = true;
    demoTrace.hidden = false;
    const first = traceList.querySelector(".trace-item");
    if (first) selectExample(examples[0], first);
  }

  function clearExample() {
    demoTrace.hidden = true;
    emptyState.hidden = false;
    inspectorDetail.hidden = true;
    inspectorEmpty.hidden = false;
    traceList.replaceChildren();
    document.getElementById("trace-kind-label").textContent = "RUN TRACE";
    demoTrace.querySelector(".demo-label").lastChild.textContent = " ILLUSTRATIVE EXAMPLE";
    demoTrace.querySelector(".demo-disclaimer").textContent = "These example steps demonstrate the interface only. They are not real Agent events, timestamps, tool arguments or results.";
    document.getElementById("inspector-kind-label").lastChild.textContent = " EXAMPLE DATA";
    document.getElementById("detail-arguments-label").textContent = "Illustrative arguments";
    document.getElementById("detail-arguments-help").textContent = "Example structure only — not a validated live tool request.";
    document.getElementById("detail-result-label").textContent = "Illustrative result";
    fields.tool.textContent = "—";
    fields.status.textContent = "—";
    fields.error.textContent = "—";
    fields.duration.textContent = "—";
  }

  function updateApprovalQueueEmptyState() {
    if (!approvalUI.emptyTitle || !approvalUI.emptyDescription || !approvalUI.emptyAction) return;

    const status = selectedDraft && String(selectedDraft.status || "").toLowerCase();
    approvalUI.emptyTitle.textContent = "No pending proposals";

    if (status === "approved") {
      approvalUI.emptyDescription.textContent =
        "The selected proposal was approved. Its decision remains available in the review panel and decision history.";
      approvalUI.emptyAction.hidden = true;
    } else if (status === "rejected") {
      approvalUI.emptyDescription.textContent =
        "The selected proposal was rejected. Its decision remains available in the review panel and decision history.";
      approvalUI.emptyAction.hidden = true;
    } else {
      approvalUI.emptyDescription.textContent =
        "Validated proposals saved from Planning will appear here.";
      approvalUI.emptyAction.hidden = false;
    }
  }

  function updateApprovalButtons() {
    const isPending = Boolean(selectedDraft && selectedDraft.status === "pending_approval");
    const canDecide = Boolean(
      isPending &&
      selectedDraft.payload && selectedDraft.payload.valid === true &&
      selectedDraft.payload.validation && selectedDraft.payload.validation.valid === true
    );
    approvalUI.approve.disabled = !canDecide;
    approvalUI.reject.disabled = !canDecide;
    approvalUI.note.disabled = !canDecide;
    if (approvalUI.reviewHeading && approvalUI.reviewDescription) {
      approvalUI.reviewHeading.textContent = !isPending
        ? "Decision already recorded"
        : canDecide ? "Supervisor decision" : "Decision unavailable";
      approvalUI.reviewDescription.textContent = !isPending
        ? "This proposal is no longer awaiting review. Its recorded decision is shown in the history above."
        : canDecide
          ? "Approve the proposal or reject it. Your decision is recorded in the local review history."
          : "This proposal has not passed independent validation. A decision cannot be recorded.";
    }
  }

  async function loadApprovals() {
    const requestSequence = ++approvalsRequestSequence;
    approvalUI.loading.hidden = false;
    approvalUI.error.hidden = true;
    approvalUI.empty.hidden = true;
    approvalUI.list.replaceChildren();
    if (approvalUI.refresh) approvalUI.refresh.disabled = true;
    try {
      const response = await fetch("/api/v1/approvals", {
        headers: { Accept: "application/json" }, cache: "no-store"
      });
      const body = await response.json().catch(() => null);
      if (!response.ok) {
        const message = body && body.detail && body.detail.message;
        throw new Error(message || `Approval API returned HTTP ${response.status}.`);
      }
      if (requestSequence !== approvalsRequestSequence) return;
      const items = Array.isArray(body.items) ? body.items : [];
      items.forEach(item => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "approval-queue-item";
        button.dataset.draftId = item.draft_id;
        button.setAttribute("aria-pressed", String(item.draft_id === selectedDraftId));
        const title = document.createElement("strong");
        title.textContent = item.scenario_id === "synthetic_vehicle_failure_osrm_v1"
          ? "Vehicle failure recovery proposal"
          : "Collection planning proposal";
        const meta = document.createElement("small");
        meta.textContent = `Saved ${formatTimestamp(item.created_at)} · Version ${item.version}`;
        const state = document.createElement("span");
        state.textContent = String(item.status || "pending").replaceAll("_", " ").toUpperCase();
        button.append(title, meta, state);
        button.addEventListener("click", () => loadApprovalDetail(item.draft_id));
        approvalUI.list.append(button);
      });
      approvalUI.empty.hidden = items.length > 0;
      updateApprovalQueueEmptyState();
    } catch (error) {
      if (requestSequence !== approvalsRequestSequence) return;
      approvalUI.error.textContent = error instanceof Error
        ? error.message
        : "The local approval queue could not be reached.";
      approvalUI.error.hidden = false;
      approvalUI.empty.hidden = true;
    } finally {
      if (requestSequence === approvalsRequestSequence) {
        approvalUI.loading.hidden = true;
        if (approvalUI.refresh) approvalUI.refresh.disabled = false;
      }
    }
  }

  async function loadApprovalDetail(draftId) {
    selectedDraftId = draftId;
    approvalUI.decisionStatus.textContent = "Loading plan details…";
    try {
      const response = await fetch(`/api/v1/approvals/${encodeURIComponent(draftId)}`, {
        headers: { Accept: "application/json" }, cache: "no-store"
      });
      const body = await response.json().catch(() => null);
      if (!response.ok) {
        const message = body && body.detail && body.detail.message;
        throw new Error(message || `Approval detail returned HTTP ${response.status}.`);
      }
      renderApprovalDetail(body);
      approvalUI.decisionStatus.textContent = "";
      [...approvalUI.list.querySelectorAll(".approval-queue-item")].forEach(button => {
        button.setAttribute("aria-pressed", String(button.dataset.draftId === selectedDraftId));
      });
    } catch (error) {
      approvalUI.decisionStatus.textContent = error instanceof Error ? error.message : "Could not load plan details.";
    }
  }

  function formatSignedDelta(value, unit, maximumFractionDigits = 2) {
    if (value === null || value === undefined || value === "") return "—";
    const number = Number(value);
    if (!Number.isFinite(number)) return "—";
    const sign = number > 0 ? "+" : number < 0 ? "−" : "";
    const absolute = Math.abs(number);
    const suffix = unit === "vehicles" && absolute === 1 ? "vehicle" : unit;
    return `${sign}${formatNumber(absolute, maximumFractionDigits)} ${suffix}`;
  }

  function renderApprovalImpact(comparison) {
    approvalUI.impactRows.replaceChildren();
    approvalUI.impact.hidden = true;
    if (!comparison || comparison.both_plans_independently_validated !== true) return;

    const baseline = comparison.baseline || {};
    const recovery = comparison.recovery || {};
    const delta = comparison.delta || {};
    const rows = [
      {
        label: "Vehicle time",
        baseline: `${formatNumber(baseline.total_vehicle_minutes, 2)} min`,
        recovery: `${formatNumber(recovery.total_vehicle_minutes, 2)} min`,
        change: formatSignedDelta(
          delta.total_vehicle_minutes && delta.total_vehicle_minutes.absolute,
          "min",
          2
        ),
        direction: Number(delta.total_vehicle_minutes && delta.total_vehicle_minutes.absolute)
      },
      {
        label: "Distance",
        baseline: `${formatNumber(baseline.total_distance_km, 2)} km`,
        recovery: `${formatNumber(recovery.total_distance_km, 2)} km`,
        change: formatSignedDelta(
          delta.total_distance_km && delta.total_distance_km.absolute,
          "km",
          2
        ),
        direction: Number(delta.total_distance_km && delta.total_distance_km.absolute)
      },
      {
        label: "Vehicles used",
        baseline: formatNumber(baseline.route_count, 0),
        recovery: formatNumber(recovery.route_count, 0),
        change: formatSignedDelta(delta.route_count, "vehicles", 0),
        direction: 0
      }
    ];

    rows.forEach(item => {
      const row = document.createElement("tr");
      const label = document.createElement("th");
      label.scope = "row";
      label.textContent = item.label;
      const before = document.createElement("td");
      before.textContent = item.baseline;
      const after = document.createElement("td");
      after.textContent = item.recovery;
      const change = document.createElement("td");
      change.className = "approval-impact-change";
      if (item.direction > 0) change.classList.add("is-increase");
      if (item.direction < 0) change.classList.add("is-decrease");
      change.textContent = item.change;
      row.append(label, before, after, change);
      approvalUI.impactRows.append(row);
    });
    approvalUI.impact.hidden = false;
  }

  function renderApprovalDetail(response) {
    selectedDraft = response.draft;
    updateApprovalQueueEmptyState();
    const draft = response.draft;
    const plan = draft.payload || {};
    const comparison = plan.decision_evidence && plan.decision_evidence.comparison;
    const removedVehicles = comparison && Array.isArray(comparison.removed_vehicles)
      ? comparison.removed_vehicles.map(item => item.vehicle_code).filter(Boolean)
      : [];
    const routes = Array.isArray(plan.routes) ? plan.routes : [];
    const servedJobs = Number(plan.served_job_count);
    const baselineJobs = Number(comparison && comparison.baseline && comparison.baseline.served_job_count);
    const totalJobs = Number.isFinite(baselineJobs) && baselineJobs > 0 ? baselineJobs : servedJobs;
    const vehicleNames = routes.map(route => route.vehicle_code).filter(Boolean);

    approvalUI.selectionEmpty.hidden = true;
    approvalUI.detail.hidden = false;
    approvalUI.reviewControls.hidden = false;
    approvalUI.title.textContent = removedVehicles.length
      ? `Recovery after ${removedVehicles.join(", ")} failure`
      : "Collection plan proposal";
    approvalUI.status.textContent = String(draft.status || "unknown").replaceAll("_", " ").toUpperCase();
    approvalUI.status.className = `approval-detail-status status-${draft.status || "unknown"}`;

    if (comparison && comparison.both_plans_independently_validated === true && removedVehicles.length) {
      const coverage = Number.isFinite(servedJobs) && Number.isFinite(totalJobs)
        ? `${formatNumber(servedJobs, 0)} of ${formatNumber(totalJobs, 0)} collection jobs remain covered`
        : "The recovery proposal was prepared for the remaining fleet";
      const failed = `${removedVehicles.join(", ")} failed before the round`;
      const remaining = vehicleNames.length ? ` ${vehicleNames.join(" and ")} carry the recovery plan.` : "";
      approvalUI.summary.textContent = `${coverage} after ${failed}.${remaining}`;
    } else {
      approvalUI.summary.textContent = `${formatNumber(plan.served_job_count, 0)} collection jobs are included in this proposal.`;
    }

    approvalUI.meta.textContent = [
      `Scenario: ${draft.scenario_id}`,
      `Solver: ${plan.solver || "—"}`,
      `Routing: ${plan.matrix_source || "—"}`,
      `Fixture: ${String(plan.fixture_sha256 || "not recorded").slice(0, 16)}${plan.fixture_sha256 ? "…" : ""}`,
      `Version: ${draft.version}`,
      `Source fingerprint: ${String(draft.snapshot_fingerprint || "").slice(0, 16)}…`,
      "Decision identity: Local Supervisor (individual accounts are not implemented)"
    ].join("  ·  ");

    const metrics = [
      ["Jobs covered", `${formatNumber(plan.served_job_count, 0)} / ${formatNumber(totalJobs, 0)}`],
      ["Vehicles used", formatNumber(routes.length || plan.route_count, 0)]
    ];
    if (removedVehicles.length) metrics.push(["Failed vehicle", removedVehicles.join(", ")]);
    approvalUI.metrics.replaceChildren();
    metrics.forEach(([label, value]) => {
      const item = document.createElement("div");
      const name = document.createElement("span");
      name.textContent = label;
      const amount = document.createElement("strong");
      amount.textContent = value;
      item.append(name, amount);
      approvalUI.metrics.append(item);
    });

    renderApprovalImpact(comparison);

    approvalUI.routes.replaceChildren();
    routes.forEach(route => {
      const card = document.createElement("article");
      card.className = "approval-route-card";
      const heading = document.createElement("div");
      heading.className = "approval-route-heading";
      const title = document.createElement("strong");
      title.textContent = route.vehicle_code || "Vehicle";
      const tripSummary = document.createElement("span");
      tripSummary.textContent = `${formatNumber(route.trip_count, 0)} trips · ${formatNumber(route.reload_count, 0)} reloads`;
      heading.append(title, tripSummary);

      const stats = document.createElement("div");
      stats.className = "approval-route-stats";
      [
        ["Vehicle time", `${formatNumber(route.duration_minutes, 1)} min`],
        ["Distance", `${formatNumber(route.distance_km, 2)} km`],
        ["Peak load", `${formatNumber(route.peak_load_liters, 0)} L`]
      ].forEach(([label, value]) => {
        const stat = document.createElement("span");
        const name = document.createElement("small");
        name.textContent = label;
        const amount = document.createElement("strong");
        amount.textContent = value;
        stat.append(name, amount);
        stats.append(stat);
      });

      const jobs = Array.isArray(route.served_container_ids) ? route.served_container_ids : [];
      const jobDetails = document.createElement("details");
      jobDetails.className = "approval-route-jobs";
      const jobSummary = document.createElement("summary");
      jobSummary.textContent = `Assigned jobs (${jobs.length})`;
      const jobList = document.createElement("p");
      jobList.textContent = jobs.join(" · ") || "No job identifiers recorded.";
      jobDetails.append(jobSummary, jobList);
      card.append(heading, stats, jobDetails);
      approvalUI.routes.append(card);
    });

    approvalUI.validation.replaceChildren();
    const validation = document.createElement("p");
    const valid = plan.valid === true && plan.validation && plan.validation.valid === true;
    validation.className = valid ? "validation-passed" : "validation-failed";
    validation.textContent = valid
      ? "Independent validation passed. Synthetic demonstration only; no vehicle is activated or dispatched."
      : `Validation not passed: ${(plan.validation && plan.validation.errors || []).join("; ") || "No validation evidence."}`;
    approvalUI.validation.append(validation);

    approvalUI.toolTrace.replaceChildren();
    (Array.isArray(plan.agent_tool_trace) ? plan.agent_tool_trace : []).forEach(item => {
      const row = document.createElement("p");
      row.className = "approval-trace-row";
      const name = document.createElement("strong");
      name.textContent = item.tool_name || "Unknown tool";
      const result = document.createElement("span");
      result.className = String(item.status || "unknown").toLowerCase() === "success"
        ? "approval-trace-success"
        : "approval-trace-other";
      result.textContent = String(item.status || "unknown").toUpperCase();
      const duration = document.createElement("small");
      duration.textContent = `${formatNumber(item.duration_ms, 1)} ms`;
      row.append(name, result, duration);
      approvalUI.toolTrace.append(row);
    });
    if (!approvalUI.toolTrace.childElementCount) {
      const emptyTrace = document.createElement("p");
      emptyTrace.textContent = "No Agent tool trace was included in this draft.";
      approvalUI.toolTrace.append(emptyTrace);
    }

    approvalUI.events.replaceChildren();
    (Array.isArray(response.events) ? response.events : []).forEach(event => {
      const row = document.createElement("p");
      const actor = event.actor === "local_supervisor" ? "Local supervisor" : event.actor;
      row.textContent = `${event.event_type.toUpperCase()} · ${actor} · ${formatTimestamp(event.created_at)} · v${event.version}`;
      approvalUI.events.append(row);
    });
    updateApprovalButtons();
  }

  async function submitApprovalDecision(decision) {
    if (!selectedDraft) return;
    approvalUI.approve.disabled = true;
    approvalUI.reject.disabled = true;
    approvalUI.decisionStatus.textContent = "Recording the human decision…";
    try {
      const response = await fetch(`/api/v1/approvals/${encodeURIComponent(selectedDraft.draft_id)}/decision`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json"
        },
        body: JSON.stringify({
          decision,
          expected_version: selectedDraft.version,
          expected_snapshot_fingerprint: selectedDraft.snapshot_fingerprint,
          note: approvalUI.note.value.trim() || null
        })
      });
      const body = await response.json().catch(() => null);
      if (!response.ok) {
        const message = body && body.detail && body.detail.message;
        throw new Error(message || `Decision API returned HTTP ${response.status}.`);
      }
      const successMessage = decision === "approved"
        ? "Supervisor review recorded: plan approved. No activation or dispatch occurred."
        : "Supervisor review recorded: plan rejected. No activation or dispatch occurred.";
      await loadApprovals();
      await loadApprovalDetail(selectedDraft.draft_id);
      approvalUI.decisionStatus.textContent = successMessage;
      approvalUI.note.value = "";
    } catch (error) {
      const errorMessage = error instanceof Error ? error.message : "The decision could not be recorded.";
      if (selectedDraft) await loadApprovalDetail(selectedDraft.draft_id);
      approvalUI.decisionStatus.textContent = errorMessage;
    } finally {
      updateApprovalButtons();
    }
  }

  approvalUI.refresh.addEventListener("click", loadApprovals);
  approvalUI.approve.addEventListener("click", () => submitApprovalDecision("approved"));
  approvalUI.reject.addEventListener("click", () => submitApprovalDecision("rejected"));

  loadButton.addEventListener("click", loadExample);
  clearButton.addEventListener("click", clearExample);
})();

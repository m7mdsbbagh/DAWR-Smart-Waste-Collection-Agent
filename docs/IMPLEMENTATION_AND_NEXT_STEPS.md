# DAWR | Implementation and next steps

**Double Trouble · RoboCraft 2.0.0 · Green Economy & Energy**

A supervisor planning a municipal waste collection round has two questions. Which jobs need service, and can the available fleet finish them within the shift? The prototype focuses on the second decision under a concrete disruption. It compares a plan with all three trucks against a plan prepared after one truck becomes unavailable before departure.

[Run the local prototype](../README.md) · [Data source statement](DAWR_Data_Source_Statement.pdf) · [Scenario data](../data/simulation/osrm_integration_fixture_v1.json)

## 1. What the recorded run established

The team used a synthetic Irbid scenario on 15 December 2026. The supervisor selected V001 as the unavailable vehicle. The editable starting prompt uses V002, so replace that identifier with V001 to test the recorded case. Network conditions, returned travel costs and heuristic results may vary.

| Measure | Three trucks | V001 unavailable | Effect |
|---|---:|---:|---:|
| Required jobs covered | 18 of 18 | 18 of 18 | No outstanding jobs |
| Trucks assigned | 3 | 2 | One fewer |
| Total modeled vehicle time | 191.10 min | 197.85 min | +6.75 min |
| Modeled driving distance | 40.67 km | 47.28 km | +6.61 km |

Nine jobs moved to a different truck. The longest route increased by 1.18 minutes. This measures the change in completion time if all trucks start together. The 6.75-minute increase measures additional work summed across trucks. Both metrics matter when a supervisor decides whether extra work is acceptable.

![Comparison from the recorded synthetic run](evidence/plan-comparison.webp)

### Why two trucks were just enough

Each of the 18 jobs requires 180 L, for a total of 3,240 L. A 600 L vehicle can handle three whole pickups between unloads. Four would require 720 L. The two permitted intermediate unloads give each vehicle up to three trips. Two vehicles × three trips × three pickups gives exactly 18 slots.

Both V002 and V003 served nine jobs over three trips, with peak loads of 540 L. The 60 L of unused space per full trip cannot take another 180 L job. The independent checks also matter because this capacity calculation alone says nothing about travel costs, depot order or the 240-minute shift limit.

**A boundary case.** If one remaining truck were limited to two trips, the fleet could cover at most 15 jobs with the same loads. This is an arithmetic example. It was not a second recorded run. The current model requires every job once and does not select jobs for postponement.

![Approved V001 proposal, assignments and validation](evidence/review.webp)

## 2. What runs today

| Component | What it does | Where to inspect it |
|---|---|---|
| Collection and fleet readiness | Checks status, freshness, reading quality, source and threshold. Read-only database views expose eligibility and exclusion reasons. The recorded demo uses predefined synthetic jobs. | [Collection rules](../src/collection_policy.py), [fleet snapshot](../src/fleet_intelligence.py) |
| Planning workspace | Accepts a goal and displays baseline, recovery, the comparison, validation and the map. Execution details show the tool results. | [Page](../frontend/index.html), [interaction logic](../frontend/static/agent-activity.js) |
| Agent | Selects tools based on the request and previous results. The executor checks arguments and enforces prerequisites. | [Runtime](../src/agent_runtime.py), [tool definitions and implementation](../src/agent_tools.py) |
| Road and weather services | Uses OSRM Table for travel costs and Open-Meteo for context. After optimization, OSRM Route follows the selected stop order. | [Road matrix](../src/road_matrix.py), [weather](../src/weather_provider.py), [geometry checks](../src/road_route_geometry.py) |
| Optimization | Allocates all required jobs across trips while minimizing total vehicle duration. Distance remains a separate measure. | [PyVRP adapter](../src/route_optimizer.py), [duration policy](../src/duration_policy.py) |
| Verification | Reconstructs each candidate and checks job coverage, stops, depots, loads, reloads, travel data and shifts. | [Validator](../src/plan_validation.py), [domain](../src/dawr_domain.py) |
| Review and persistence | Saves a local proposal, checks its version and source before a decision, and records the review event. | [Draft store](../src/plan_draft_store.py), [review API](../src/api/routes/approvals.py) |

### How the Agent adapts

A collection status question can end after a lookup. A recovery request requires a validated baseline before a vehicle can be removed. When the goal asks for weather, the Agent can request it independently of the baseline. The runtime allows up to six model rounds and twelve tool calls per session.

| Tool | Evidence or effect |
|---|---|
| `get_collection_status` | Reports the scenario and currently available resources. |
| `get_operational_weather` | Queries Open-Meteo for the scenario area. Weather does not alter feasibility or scores. |
| `preview_collection_plan` | Computes a baseline and returns planning and validation results. |
| `simulate_vehicle_failure` | Removes one vehicle from the planning input for this simulation and replans the same jobs. |
| `compare_plan_scenarios` | Compares the validated plans, including reassigned jobs and differences in time and distance. |
| `save_plan_draft` | Persists the selected proposal to SQLite after the required checks. A successful save ends the tool sequence and returns a draft identifier. |

The stored review trace below shows the five calls leading up to the save. The creation event records the write. The supervisor's subsequent approval is a separate event. A newly extracted copy starts with an empty review store.

![Execution trace and local decision history](evidence/decision-history.webp)

### How the application handles failure

- **Repeated requests.** Reusing the same request key and payload can return the existing result. A conflicting payload is refused. The client can poll an in-progress run to avoid triggering another model call. See the [run registry](../src/agent_run_store.py).
- **Road service unavailable.** The road scenario cannot silently switch to an estimated matrix. A separate geometry failure can leave a valid numerical plan with no verified route line. The public driving profile has no certified heavy-truck access guarantee.
- **Invalid candidate.** The solver must account for all required jobs. A rejected candidate cannot become a reviewable proposal. Failing to find a heuristic solution alone does not prove that no plan exists.
- **Stale review.** The service compares the original scenario fingerprint and expected draft version. A changed source, an unsupported scenario or a second decision on an already reviewed proposal can block the request.
- **Limits of authority.** Only a local reviewer can approve or reject. The demo role has no individual sign-in. The system never issues driver instructions, updates a physical vehicle or activates a route.

### Numerical checks

Pickups take five modeled minutes and unloading takes ten. Each travel leg is rounded up to a whole second and the shift limit is rounded down. The domain keeps decimal volumes. The solver uses integer millilitres with demand rounded up and capacity rounded down. A separate exact solver is available for the small, single-vehicle case with one to seven jobs. The multi-vehicle demonstration uses PyVRP, a heuristic optimizer.

### Verification and cost

The working V5 project passed 417 automated tests on Windows 11 with CPython 3.14.3 in 101.578 seconds before packaging. The [README](../README.md) provides reproducible commands. The offline V001 checks examine response data and route geometry. Only a live run can confirm current service availability.

The monthly estimate covers 100 runs similar to one recorded V002 Low trial. At the [published standard model rates](https://developers.openai.com/api/docs/pricing/), 11,091 input tokens at USD 2 per million and 169 output tokens at USD 10 per million total USD 0.023872 per run. That yields USD 2.39 per month, rounded. It assumes existing equipment and connectivity, no retries and no paid infrastructure. A municipal deployment would need its own budget for services, field hardware, operations and support.

## 3. Proposed work and how we would evaluate it

These are proposed engineering steps. The recorded run used simulated collection work and did not involve a field pilot.

| Priority | Proposed work | Evidence required before deployment |
|---|---|---|
| 1. Calibrated readings | Fit a distance sensor to a test container, compare measured distance with known fill levels, and store device identity, timestamps and quality. | Quantify error at several fill levels. Verify that stale, implausible or untrusted readings cannot create a live job. |
| 2. Operational planning | Build plans from a verified fleet and collection snapshot. Support a routine round without first simulating a failure. | Compare the displayed eligible list with actual planning inputs. Change a vehicle or pickup and confirm that outdated proposals are blocked. |
| 3. Truck-specific roads | Confirm depot entrances and collection access points with operators. Incorporate road width, one-way rules, height and weight limits. | Review known restricted segments and confirm the route avoids them or explicitly reports no supported path. |
| 4. Mid-route recovery | Use verified vehicle position, current load and completed pickups. Keep finished work fixed and reassign only the outstanding work. | Replay a controlled breakdown and check that no completed pickup is duplicated, no job disappears and no remaining truck exceeds capacity. |
| 5. Scarce capacity | Agree with operators on priority rules when full coverage is impossible. Model explicit deferrals and reasons in a separate planning policy. | Test the policy on deliberately undersupplied cases. Report every deferred job and require supervisor review. |
| 6. Controlled field pilot | Add named reviewers and permissions, separate plan approval from dispatch and record execution feedback. | Run a shadow comparison against actual rounds first. Measure coverage, missed pickups, vehicle time, distance and review time on comparable days. |

The key field question is whether supervisors can restore coverage more reliably within the available fleet and shift. Fuel or emissions claims would require measured consumption and an appropriate comparison. The recorded case supports only the stated simulation results.

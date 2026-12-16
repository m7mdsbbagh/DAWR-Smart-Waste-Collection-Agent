# DAWR — Smart Waste Collection Agent

DAWR is a local decision-support prototype for municipal waste collection. It accepts an operational goal in natural language, uses an AI Agent to select bounded tools, creates a vehicle-routing plan, independently validates the plan, displays road geometry, and saves a proposal for human review. Approval records a review decision only; it does not activate or dispatch vehicles.

## Project documentation

- [Data source statement](docs/DAWR_Data_Source_Statement.pdf)
- [Implementation, recorded case and proposed development](docs/IMPLEMENTATION_AND_NEXT_STEPS.md)
- [Technical description](docs/DAWR_Phase2_Technical_Description.pdf)

## Requirements

- Windows 11 (the verified target environment is CPython 3.14.3 x64).
- Internet access for the configured LLM provider, OSRM, Open-Meteo, and map tiles.
- An OpenAI API key for the recommended demonstration configuration.
- PostgreSQL/PostGIS is optional for the main synthetic demonstration; it is used by the secondary database-backed views.

## Setup

Extract the ZIP. In the DAWR folder containing this README, open PowerShell and use the same window throughout. Start with a clean folder. Live model calls may incur charges on your own account.

```powershell
py -3.14 -m venv .venv
$py = (Resolve-Path '.\.venv\Scripts\python.exe').Path
& $py -m pip install -r requirements.lock
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Edit the local `.env` file. Replace the placeholder with your own key and check these values. Environment variables already set in the PowerShell process take precedence over the file.

```dotenv
DAWR_AGENT_PROVIDER=openai
OPENAI_API_KEY=your-local-api-key
DAWR_OPENAI_MODEL=gpt-6.2-sol
DAWR_OPENAI_REASONING_EFFORT=low
```

Never commit `.env`, API keys, database passwords, or local runtime databases.

## Run

```powershell
& $py -m uvicorn src.api.app:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/` and use **Planning**. Describe the vehicle-failure situation in natural language and select **Run DAWR**. The primary demonstration uses a synthetic Irbid scenario. The default sample references V002; for the V001 demonstration, specify that V001 failed before the collection round.

### First case to try

Replace the prefilled text in Planning with the following request and select **Run DAWR** once.

> Vehicle V001 failed before the round started. Can the other vehicles cover all collection jobs? Compare total vehicle time and distance against the baseline. Include the local weather as context only. Save a validated recovery proposal for supervisor review without dispatching any vehicle.

Check the baseline and recovery maps. In the recorded case all 18 jobs remained covered by V002 and V003. Travel costs and assignments may change across runs. Inspect the actual results in **More workspace → Execution details**. For a variation, replace V001 with V002, keeping the remaining request unchanged.

After a validated proposal is saved, open **Supervisor review**, inspect the proposal and evidence, then record **Approve** or **Reject**. The decision is local and review-only; no vehicle is dispatched.

Check **Decision history** on the selected proposal. A reviewed proposal leaves the pending queue. The package starts without prior decisions. A new run creates its own local evidence.

### If a service is unavailable

- If the server is unavailable, check the terminal and open `http://127.0.0.1:8000/api/v1/health/live` to check the local process.
- Check model access and the configured provider if the Agent cannot start. Keep the key private. Inspect the last run before retrying to avoid creating a second proposal.
- Road and weather calls require internet access. If a service fails, report it as unavailable. Missing map tiles are separate from planning costs. A database warning on Overview, Collection or Fleet does not block this synthetic Planning case.
- To stop the local server, press Ctrl+C in PowerShell.

## What the demonstration uses

- OSRM Table API for road-network travel-time and distance costs.
- Open-Meteo Forecast API for contextual weather information; weather does not change the solver objective or constraints.
- PyVRP for vehicle assignment and stop ordering.
- DAWR Independent Validator for feasibility checks.
- OSRM Route API, Leaflet, and OpenStreetMap tiles to visualize the already-computed route order.
- Local SQLite stores for synthetic run idempotency, saved proposals, and review history.

## Data and limitations

The Phase 2 scenario uses synthetic jobs and vehicles. Published Irbid intersections serve as access anchors for simulated collection and depot locations. OSRM uses a driving profile and is not certified for heavy-goods-vehicle restrictions. The map is a visualization of planned routes, not live vehicle tracking. The solver produces heuristic candidates; independent validation establishes feasibility, not global optimality. Live municipal data, GPS/sensors, mid-route recovery, authenticated supervisor accounts, and physical dispatch are not part of this release.

## Optional automated checks

Use a fresh PowerShell window in this folder and the environment created above. These test-only database values are scoped to a child Python process. No operational database credentials are required. The final JavaScript syntax check requires Node.js.

```powershell
$py = (Resolve-Path '.\.venv\Scripts\python.exe').Path
& $py -m compileall -q src tests scripts migrations
& $py -B -c "import os,unittest; os.environ.update(DB_HOST='127.0.0.1',DB_PORT='1',DB_NAME='dawr_rc_test_only',DB_SCHEMA='dawr_rc_test_only',DB_APP_USER='dawr_rc_test_only',DB_APP_PASSWORD='not-used'); unittest.main(module=None,argv=['unittest','discover','-s','tests','-v'])"
node --check frontend/static/agent-activity.js
```

The V001 acceptance helper in `scripts/` contains only offline payload and route-map checks used by the tests. It has no live runner.

## Verification evidence

The V5 working project was tested on Windows 11 with CPython 3.14.3: the full
regression completed with **417/417 tests passing** in 101.578 seconds (exit
code 0). Python compilation and JavaScript syntax checks also passed. This is
automated regression evidence; it is not a field-deployment or live municipal
operations claim.

The 417-test result belongs to the Windows working tree before packaging. The distribution retains all test files and excludes local credentials, operator data, and the live acceptance command.

import pytest


@pytest.fixture
def client(admin_client):
    # Admin role: these tests exercise clear (admin) plus operator endpoints.
    return admin_client


def test_api_yard_state(client):
    res = client.get("/api/yard-state")
    assert res.status_code == 200
    data = res.json()
    assert "bays" in data
    assert "furnaces" in data


def test_api_commit_manual_override(client):
    # Reset yard
    client.post("/api/clear")

    batch = {
        "batch_id": "TEST-MANUAL-01",
        "metal_category": "FERROUS_CARBON",
        "grade": "HMS-1",
        "weight_tons": 25.0,
        "volume_m3": 18.0,
        "storage_required": "OPEN_YARD",
        "production_priority": "MEDIUM",
        "arrival_timestamp": "2026-09-05T08:00:00Z",
    }

    # Commit manually to BAY-A1
    res = client.post("/api/commit-manual", json={"batch": batch, "bay_id": "BAY-A1"})
    assert res.status_code == 200
    data = res.json()
    assert data["manual_override"] is True
    assert "Manual override" in data["message"]


def test_api_simulation_lifecycle(client):
    # 1. Start simulation
    res = client.post("/api/simulation/start", json={"truck_interval_minutes": 10.0})
    assert res.status_code == 200
    data = res.json()
    assert data["success"] is True
    assert data["status"]["running"] is True
    assert data["status"]["pending_events"] > 0

    # 2. Step simulation
    step_res = client.post("/api/simulation/step")
    assert step_res.status_code == 200
    step_data = step_res.json()
    assert step_data["event"] is not None
    assert step_data["event"]["event_type"] == "TRUCK_ARRIVAL"

    # 3. Check status
    stat_res = client.get("/api/simulation/status")
    assert stat_res.status_code == 200
    stat_data = stat_res.json()
    assert stat_data["processed_events"] >= 1

    # 4. Stop simulation
    stop_res = client.post("/api/simulation/stop")
    assert stop_res.status_code == 200
    assert stop_res.json()["status"]["running"] is False


# --- Problem 3 endpoints ---

def test_api_furnace_specs_and_recipe(viewer_client):
    specs = viewer_client.get("/api/furnace-specs").json()
    assert set(specs["furnaces"]) == {"F1", "F2", "F3", "F4"}
    assert "HMS-1" in specs["scrap_grades"]

    res = viewer_client.post("/api/recipe", json={"furnace_id": "F2"})
    assert res.status_code == 200
    recipe = res.json()
    assert recipe["feasible"] is False  # isolated yard is empty
    assert sum(recipe["shortfall"].values()) > 0

    assert viewer_client.post("/api/recipe", json={"furnace_id": "F9"}).status_code == 404


def test_api_schedule_plan(viewer_client):
    res = viewer_client.post("/api/schedule", json={"horizon_hours": 12, "heats_per_day": {"F1": 5}})
    assert res.status_code == 200
    plan = res.json()
    assert plan["heats"]
    assert {f["furnace_id"] for f in plan["furnaces"]} == {"F1", "F2", "F3", "F4"}
    assert viewer_client.post("/api/schedule", json={"heats_per_day": {"F1": 40}}).status_code == 400


def test_api_simulation_with_heat_schedule(operator_client):
    res = operator_client.post(
        "/api/simulation/start",
        json={"use_heat_schedule": True, "schedule_hours": 2, "auto_run": True},
    )
    assert res.status_code == 200
    data = res.json()
    assert "furnace heats scheduled" in data["message"]
    assert data["status"]["heats"]
    assert any(e["event_type"] == "HEAT_START" for e in data["log"])

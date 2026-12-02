from fastapi.testclient import TestClient

from water_coupling_atlas.app import create_app

client = TestClient(create_app())


def test_presets_list_codes_units_and_site_counts():
    body = client.get("/api/variables/presets").json()
    by_key = {p["key"]: p for p in body["presets"]}
    nitrate = by_key["nitrate_nitrite"]
    assert nitrate["unit"] == "mg/L as N"
    assert [c["code"] for c in nitrate["codes"]][0] == "99133"
    assert nitrate["codes"][0]["daily_sites"] > 100
    assert by_key["dissolved_oxygen"]["valid_range"] == [0, 25]
    assert by_key["water_temperature"]["unit"] == "°C"


def test_unit_plan_preview():
    body = client.get("/api/variables/units", params={"codes": "99133,91061,60"}).json()
    assert body["target"] == "mg/L as N"
    assert body["needs_flow"] is True
    assert body["excluded"] == ["00060"]  # streamflow is not a concentration
    assert any("streamflow" in n for n in body["notes"])


def test_unit_plan_rejects_junk():
    assert client.get("/api/variables/units", params={"codes": "abc"}).status_code == 422
    assert client.get("/api/variables/units", params={"codes": ""}).status_code == 422

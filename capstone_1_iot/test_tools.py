"""Capstone 1 (IoT Fleet): Test missing file recovery, quarantine, and memory speedup."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
import math
import pytest
from capstone_1_iot.agent import run_agent
from capstone_1_iot.ingest import ingest_domain_kb
from capstone_1_iot.tools import (
    TOOL_REGISTRY,
    compute_mosfet_power_loss,
    list_dir,
    query_specs,
    rank_maintenance_priority,
    read_telemetry,
    write_report,
)


def test_iot_tools_handle_missing_and_corrupt(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "bad.json").write_text('[{"node_id": "N1", "bus_v": "NaN", "vds_peak_v": 50, "temp_c": 40}]', encoding="utf-8")
    miss = read_telemetry(tmp_path, "nope.json")
    assert miss["ok"] is False and miss["hints"] == ["data/bad.json"]

    res = read_telemetry(tmp_path, "data/bad.json")
    assert res["ok"] is True and len(res["quarantined"]) == 1 and len(res["records"]) == 0
    assert list_dir(tmp_path, "data")["ok"] is True


def test_iot_agent_self_heal_and_recall(tmp_path: Path):
    shutil.copytree(Path(__file__).resolve().parent / "data", tmp_path / "data")
    goal = "Diagnose IoT fleet overvoltage and thermal anomalies."
    r1 = run_agent(goal, workdir=tmp_path, mock_llm=True)
    trace1 = [json.loads(line) for line in (tmp_path / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    assert any(row["status"] == "error" for row in trace1)
    assert any(row["status"] == "recovered" for row in trace1)
    assert (tmp_path / "out" / "iot_report.md").exists()

    r2 = run_agent(goal, workdir=tmp_path, mock_llm=True)
    assert r2["recalled"] >= 1
    assert r2["steps"] < r1["steps"]


def test_tool_registry_contains_six_tools():
    expected = {
        "list_dir",
        "read_telemetry",
        "query_specs",
        "write_report",
        "compute_mosfet_power_loss",
        "rank_maintenance_priority",
    }
    assert set(TOOL_REGISTRY.keys()) == expected


def test_compute_mosfet_power_loss_and_junction_temp(tmp_path: Path):
    res = compute_mosfet_power_loss(tmp_path, id_a=10.0, rds_ohm=0.05, ta_c=25.0, r_theta_ja=12.0)
    assert res["ok"] is True
    assert res["power_loss_w"] == pytest.approx(5.0)
    assert res["junction_temp_c"] == pytest.approx(85.0)
    assert res["exceeds_thermal_limit"] is False

    # Physically valid negative ambient temperature should be accepted
    cold = compute_mosfet_power_loss(tmp_path, id_a=5.0, rds_ohm=0.04, ta_c=-20.0, r_theta_ja=40.0)
    assert cold["ok"] is True
    assert cold["power_loss_w"] == pytest.approx(1.0)
    assert cold["junction_temp_c"] == pytest.approx(20.0)


def test_compute_mosfet_power_loss_rejects_invalid_inputs(tmp_path: Path):
    neg_i = compute_mosfet_power_loss(tmp_path, id_a=-1.0, rds_ohm=0.05, ta_c=25.0, r_theta_ja=10.0)
    assert neg_i["ok"] is False

    zero_r = compute_mosfet_power_loss(tmp_path, id_a=5.0, rds_ohm=0.0, ta_c=25.0, r_theta_ja=10.0)
    assert zero_r["ok"] is False

    neg_r_th = compute_mosfet_power_loss(tmp_path, id_a=5.0, rds_ohm=0.05, ta_c=25.0, r_theta_ja=-1.0)
    assert neg_r_th["ok"] is False

    for bad in (float("nan"), float("inf"), float("-inf")):
        bad_id = compute_mosfet_power_loss(tmp_path, id_a=bad, rds_ohm=0.05, ta_c=25.0, r_theta_ja=10.0)
        bad_ta = compute_mosfet_power_loss(tmp_path, id_a=5.0, rds_ohm=0.05, ta_c=bad, r_theta_ja=10.0)
        assert bad_id["ok"] is False
        assert bad_ta["ok"] is False
        assert math.isfinite(0.0)  # sanity check test imports


def test_rank_maintenance_priority_nominal_and_warning(tmp_path: Path):
    records = [
        {"node_id": "NODE-01", "bus_v": 24.1, "vds_peak_v": 48.0, "temp_c": 46.2, "status": "ok"},
        {"node_id": "NODE-02", "bus_v": 19.5, "vds_peak_v": 52.0, "temp_c": 65.0, "status": "brownout_warning"},
    ]
    res = rank_maintenance_priority(tmp_path, records)
    assert res["ok"] is True
    assert res["counts"] == {"CRITICAL": 0, "WARNING": 1, "NOMINAL": 1}
    assert res["ranked"][0]["node_id"] == "NODE-02"
    assert res["ranked"][0]["severity"] == "WARNING"
    assert res["ranked"][1]["node_id"] == "NODE-01"
    assert res["ranked"][1]["severity"] == "NOMINAL"
    assert res["ranked"][1]["score"] == 0.0


def test_rank_maintenance_priority_critical_thresholds(tmp_path: Path):
    records = [
        {"node_id": "N-VDS", "bus_v": 24.0, "vds_peak_v": 105.0, "temp_c": 45.0, "status": "ok"},
        {"node_id": "N-TEMP", "bus_v": 24.0, "vds_peak_v": 50.0, "temp_c": 90.0, "status": "ok"},
        {"node_id": "N-BUS", "bus_v": 15.0, "vds_peak_v": 50.0, "temp_c": 45.0, "status": "ok"},
    ]
    res = rank_maintenance_priority(tmp_path, records)
    assert res["ok"] is True
    assert res["counts"]["CRITICAL"] == 3
    by_id = {item["node_id"]: item for item in res["ranked"]}
    assert by_id["N-VDS"]["severity"] == "CRITICAL"
    assert by_id["N-TEMP"]["severity"] == "CRITICAL"
    assert by_id["N-BUS"]["severity"] == "CRITICAL"


def test_rank_maintenance_priority_multiple_faults_higher_score(tmp_path: Path):
    single = {"node_id": "N-SINGLE", "bus_v": 24.0, "vds_peak_v": 105.0, "temp_c": 45.0, "status": "ok"}
    multi = {"node_id": "N-MULTI", "bus_v": 12.0, "vds_peak_v": 115.0, "temp_c": 95.0, "status": "critical_overvoltage"}
    res = rank_maintenance_priority(tmp_path, [single, multi])
    assert res["ok"] is True
    assert res["ranked"][0]["node_id"] == "N-MULTI"
    assert res["ranked"][0]["severity"] == "CRITICAL"
    assert res["ranked"][0]["score"] > res["ranked"][1]["score"]
    assert len(res["ranked"][0]["reasons"]) >= 3


def test_rank_maintenance_priority_missing_node_id_and_sensors_never_nominal(tmp_path: Path):
    records = [
        {"bus_v": 24.0, "vds_peak_v": 45.0, "temp_c": 40.0, "status": "ok"},
        {"node_id": "N-MISSING-SENSOR", "bus_v": 24.0, "temp_c": 40.0, "status": "ok"},
        {"node_id": "N-NAN-SENSOR", "bus_v": float("nan"), "vds_peak_v": 45.0, "temp_c": 40.0, "status": "ok"},
    ]
    res = rank_maintenance_priority(tmp_path, records)
    assert res["ok"] is True
    assert res["counts"]["NOMINAL"] == 0
    for item in res["ranked"]:
        assert item["severity"] != "NOMINAL"
        assert item["score"] > 0


def test_rank_maintenance_priority_empty_records(tmp_path: Path):
    res = rank_maintenance_priority(tmp_path, [])
    assert res["ok"] is True
    assert res["total_nodes"] == 0
    assert res["counts"] == {"CRITICAL": 0, "WARNING": 0, "NOMINAL": 0}
    assert res["ranked"] == []

def test_read_telemetry_rejects_path_traversal(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    outside_file = tmp_path / "outside.json"
    outside_file.write_text(
        '[{"node_id":"OUTSIDE","bus_v":24,"vds_peak_v":50,"temp_c":40}]',
        encoding="utf-8",
    )

    result = read_telemetry(workspace, "../outside.json")
    assert result["ok"] is False
    assert result["error"] == "PermissionError"


def test_read_telemetry_rejects_malformed_json_and_wrong_root(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    malformed = data_dir / "malformed.json"
    malformed.write_text("{invalid json", encoding="utf-8")

    result = read_telemetry(tmp_path, "data/malformed.json")
    assert result["ok"] is False
    assert result["error"] == "JSONDecodeError"

    wrong_root = data_dir / "object.json"
    wrong_root.write_text('{"node_id":"N1"}', encoding="utf-8")

    result = read_telemetry(tmp_path, "data/object.json")
    assert result["ok"] is False
    assert result["error"] == "SchemaError"


def test_read_telemetry_quarantines_infinite_and_missing_values(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    records = [
        {"node_id": "N1", "bus_v": 24, "vds_peak_v": 50, "temp_c": 40},
        {"node_id": "N2", "bus_v": float("inf"), "vds_peak_v": 50, "temp_c": 40},
        {"node_id": "N3", "bus_v": 24, "vds_peak_v": 50},
    ]

    filepath = data_dir / "telemetry.json"
    filepath.write_text(json.dumps(records), encoding="utf-8")

    result = read_telemetry(tmp_path, "data/telemetry.json")

    assert result["ok"] is True
    assert len(result["records"]) == 1
    assert len(result["quarantined"]) == 2


def test_list_dir_rejects_path_traversal(tmp_path: Path):
    result = list_dir(tmp_path, "../")
    assert result["ok"] is False
    assert result["error"] == "PermissionError"


def test_write_report_rejects_path_traversal(tmp_path: Path):
    result = write_report(tmp_path, "../outside.txt", "should not be written")
    assert result["ok"] is False
    assert result["error"] == "PermissionError"


def test_rag_ingest_is_idempotent_and_retrieves_citations(tmp_path: Path):
    data_dir = Path(__file__).resolve().parent / "data"
    db_dir = tmp_path / "capstone_memory"

    count_1 = ingest_domain_kb(data_dir=data_dir, db_dir=db_dir)
    count_2 = ingest_domain_kb(data_dir=data_dir, db_dir=db_dir)
    assert count_1 >= 8
    assert count_2 == count_1

    mosfet_res = query_specs(tmp_path, "IRF540N maximum Vds and enclosure temperature")
    assert mosfet_res["ok"] is True
    assert len(mosfet_res["hits"]) >= 1
    assert all("source" in h and "distance" in h and "text" in h for h in mosfet_res["hits"])

    tvs_res = query_specs(tmp_path, "TVS diode clamp inductive ringing heatsink RthetaJA derating")
    assert tvs_res["ok"] is True
    assert len(tvs_res["hits"]) >= 1
    assert any(h["source"] == "tvs_heatsink_derating.md" for h in tvs_res["hits"])


def test_query_specs_handles_empty_offtopic_and_invalid_queries(tmp_path: Path):
    # Empty DB
    assert query_specs(tmp_path, "IRF540N") == {"ok": True, "query": "IRF540N", "hits": []}

    # Empty / whitespace query
    assert query_specs(tmp_path, "   ")["hits"] == []

    # Invalid non-string query
    bad = query_specs(tmp_path, None)  # type: ignore[arg-type]
    assert bad["ok"] is False
    assert bad["error"] == "ValueError"

    # Off-topic query filtered out by distance threshold
    ingest_domain_kb(data_dir=Path(__file__).resolve().parent / "data", db_dir=tmp_path / "capstone_memory")
    offtopic = query_specs(tmp_path, "strawberry chocolate cake baking recipe", max_distance=1.25)
    assert offtopic["ok"] is True
    assert offtopic["hits"] == []


def test_expanded_fleet_telemetry_has_ten_plus_records():
    capstone_dir = Path(__file__).resolve().parent
    res = read_telemetry(capstone_dir, "data/fleet_telemetry.json")
    assert res["ok"] is True
    assert len(res["records"]) >= 10
    assert len(res["quarantined"]) >= 2


def test_agent_executes_campus_iot_motor_node_workflow(tmp_path: Path):
    shutil.copytree(Path(__file__).resolve().parent / "data", tmp_path / "data")
    run_agent("Audit Campus IoT motor nodes.", workdir=tmp_path, mock_llm=True)
    trace = [json.loads(line) for line in (tmp_path / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    tools_used = {row["tool"] for row in trace}
    assert tools_used == {
        "read_telemetry",
        "list_dir",
        "query_specs",
        "rank_maintenance_priority",
        "compute_mosfet_power_loss",
        "write_report",
    }
    report = (tmp_path / "out" / "iot_report.md").read_text(encoding="utf-8")
    assert "Campus IoT Motor Nodes" in report
    assert "Quarantined Telemetry Rows" in report

import json
from importlib.resources import files
from math import sqrt

import numpy as np
import pytest
from pandapower.pypower.makeYbus import makeYbus

from gridscope.network import load_portugal, load_portugal_demo, load_portugal_transmission
from gridscope.power_flow import FlowStatus, run_power_flow
from gridscope.studies import (
    N1Status, PORTUGAL_DEMO_SOLAR_OUTAGE, TRANSMISSION_SOLAR_OUTAGE, assess_n1_point, branch_outages,
    contingency_table, operating_case, run_n_minus_one, run_solar_screen, solar_summary,
)


def assert_matpower_admittances(filename, result):
    raw = json.loads(files("gridscope").joinpath("data", filename).read_text(encoding="utf-8"))
    buses = np.array(raw["bus"], dtype=float)
    bus_ids = buses[:, 0].astype(int)
    bus_positions = {bus: position for position, bus in enumerate(bus_ids)}
    buses[:, 0] = np.arange(len(buses))
    branches = np.pad(np.array(raw["branch"], dtype=float)[:, :13], ((0, 0), (0, 30)))
    for terminal in (0, 1):
        branches[:, terminal] = [bus_positions[index] for index in branches[:, terminal]]
    admittance, _, _ = makeYbus(raw["baseMVA"], buses, branches)
    solved = result.tables["bus"].loc[bus_ids]
    voltage = solved.vm_pu.to_numpy() * np.exp(1j * np.deg2rad(solved.va_degree.to_numpy()))
    branch_injections = -solved.p_mw.to_numpy() - 1j * solved.q_mvar.to_numpy()
    bus_shunts = (buses[:, 4] - 1j * buses[:, 5]) * np.abs(voltage)**2
    expected = raw["baseMVA"] * voltage * np.conj(admittance @ voltage)
    assert branch_injections + bus_shunts == pytest.approx(expected, abs=1e-7)


def test_portuguese_snapshot_matches_published_matpower_equations():
    net = load_portugal()
    assert (len(net.bus), len(net.line), len(net.trafo)) == (103, 99, 3)
    assert set(net.bus.vn_kv) == {10, 30, 60}
    assert net.bus.min_vm_pu.eq(0.90).all() and net.bus.max_vm_pu.eq(1.10).all()
    assert net.line.at[79, "max_i_ka"] == pytest.approx(14.5 / (sqrt(3) * 30))

    result = run_power_flow(net)
    assert result.status is FlowStatus.CONVERGED
    assert result.topology.reference_buses == (11,)
    assert result.summary.demand_mw == pytest.approx(1.238109)
    assert result.violations == ()

    assert_matpower_admittances("pt_dx_05_2020.json", result)


def test_transmission_section_keeps_published_admittances_and_distinct_n1_outcomes():
    net = load_portugal_transmission()
    assert (len(net.bus), len(net.line), len(net.trafo)) == (15, 13, 15)
    assert set(net.bus.vn_kv) == {63, 220, 400}

    study = run_n_minus_one(net)
    assert study.base.status is FlowStatus.CONVERGED
    assert study.base.summary.demand_mw == pytest.approx(663.077)
    assert study.base.summary.branch_loss_mw == pytest.approx(1.710252979)
    assert not study.base.violations
    assert_matpower_admittances("pt_tx_2020_section.json", study.base)

    assert sum(result.status is FlowStatus.CONVERGED for result in study.outages.values()) == 26
    assert study.outages["line", 283].topology.unsupplied_buses == (240,)
    assert study.outages["line", 233].summary.branch_loss_mw > study.base.summary.branch_loss_mw
    assert study.outages[TRANSMISSION_SOLAR_OUTAGE].status is FlowStatus.CONVERGED
    assert contingency_table(net, study)["assessment"].value_counts().to_dict() == {
        N1Status.PASSED: 26, N1Status.ISLANDED: 2,
    }
    higher_demand = run_power_flow(operating_case(net, 1.15, ("line", 233)))
    assert higher_demand.status is FlowStatus.CONVERGED
    assert assess_n1_point(higher_demand) is N1Status.VIOLATION


def test_transmission_parallel_transformers_can_open_individually():
    pytest.importorskip("plotly")
    from gridscope.diagram import network_diagram

    scenario = operating_case(load_portugal_transmission(), outage=TRANSMISSION_SOLAR_OUTAGE, solar=(122, 600))
    result = run_power_flow(scenario)
    figure = network_diagram(scenario, result, outage=TRANSMISSION_SOLAR_OUTAGE)
    wires = {tuple(trace.customdata[0]): trace for trace in figure.data
             if trace.mode == "lines+markers" and trace.name != "transformer"}
    paths = [wires["trafo", index] for index in (538, 539, 540)]
    assert [path.line.dash for path in paths] == ["dash", "solid", "solid"]
    assert len({(tuple(path.x), tuple(path.y)) for path in paths}) == 3
    assert all(len({x for x in path.x if x is not None}) == 1 for path in paths)
    assert {"B122", "G", "S", "C", "L", "600 MW"} <= {annotation.text for annotation in figure.layout.annotations}
    shunts = {tuple(trace.customdata[0]): trace.name for trace in figure.data
              if trace.name in ("capacitor", "reactor") and trace.mode == "markers"}
    assert shunts == {("bus", 50): "capacitor", ("bus", 85): "reactor", ("bus", 89): "reactor"}


def test_transmission_solar_request_screens_all_outages_and_exposes_low_demand_limit():
    net = load_portugal_transmission()
    solar = (122, 600)
    study = run_n_minus_one(operating_case(net, solar=solar))
    assert assess_n1_point(study.base) is N1Status.PASSED
    assert len(study.outages) == 28
    assert {branch for branch, result in study.outages.items() if assess_n1_point(result) is N1Status.VIOLATION} == {
        ("trafo", 538), ("trafo", 539), ("trafo", 540),
    }
    assert {branch for branch, result in study.outages.items() if assess_n1_point(result) is N1Status.ISLANDED} == {
        ("line", 282), ("line", 283),
    }

    low_demand = run_power_flow(operating_case(net, demand_scale=0.6, solar=solar))
    assert assess_n1_point(low_demand) is N1Status.VIOLATION
    (issue,) = low_demand.violations
    assert (issue.element, issue.index, issue.constraint) == ("line", 282, "overload")
    assert issue.value == pytest.approx(108.7474, abs=0.001)


def test_transmission_solar_default_screen_finds_both_thermal_thresholds():
    net = load_portugal_transmission()
    screens = run_solar_screen(net, 122, (0.6, 1.0), TRANSMISSION_SOLAR_OUTAGE, 800, samples=17)
    summary = solar_summary(net, screens)
    assert summary["Highest sampled pass (MW)"].tolist() == [550, 450, 750, 550]
    assert summary["First failed or unresolved sample (MW)"].tolist() == [600, 500, 800, 600]
    assert {issue.index for issue in screens[-1].points[-1].result.violations} == {539, 540}


def test_portuguese_diagram_keeps_radial_outage_and_solar_visible():
    pytest.importorskip("plotly")
    from gridscope.diagram import OUTAGE, UNSUPPLIED, network_diagram

    original = load_portugal_demo()
    assert (len(original.bus), len(original.line), len(original.trafo)) == (14, 12, 1)
    assert set(original.bus.vn_kv) == {30, 60}
    assert PORTUGAL_DEMO_SOLAR_OUTAGE in branch_outages(original)
    reduced = run_power_flow(original)
    assert reduced.status is FlowStatus.CONVERGED
    assert reduced.summary.demand_mw == pytest.approx(0.256884)

    scenario = operating_case(original, 0.6, PORTUGAL_DEMO_SOLAR_OUTAGE, (44, 0.5))
    result = run_power_flow(scenario)
    assert result.status is FlowStatus.ISLANDED and result.topology.unsupplied_buses == (44,)
    figure = network_diagram(scenario, result, outage=PORTUGAL_DEMO_SOLAR_OUTAGE)
    labels = {annotation.text: annotation.font.color for annotation in figure.layout.annotations}
    assert {f"B{index}" for index in original.bus.index} <= labels.keys()
    assert labels["B44"] == UNSUPPLIED
    assert "S" in labels and "0.5 MW" in labels
    out = next(trace for trace in figure.data
               if trace.mode == "lines+markers" and tuple(trace.customdata[0]) == PORTUGAL_DEMO_SOLAR_OUTAGE)
    assert out.line.color == OUTAGE and out.line.dash == "dash"

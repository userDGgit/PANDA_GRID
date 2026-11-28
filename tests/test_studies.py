import pytest

from gridscope.constraints import IllustrativeLimits
from gridscope.network import load_case14
from gridscope.power_flow import FlowStatus
from gridscope.studies import (
    N1Status, assess_n1_point, contingency_table, limit_coverage, operating_case, run_n_minus_one, run_solar_screen,
    solar_summary,
)


def test_n_minus_one_preserves_case_and_distinguishes_islanding_and_new_violations():
    net = load_case14()
    study = run_n_minus_one(net, IllustrativeLimits(line_ka={0: 1.2}))
    assert len(study.outages) == 20
    assert sum(result.status is FlowStatus.CONVERGED for result in study.outages.values()) == 19
    assert net.line.in_service.all() and net.trafo.in_service.all()
    assert not study.outages[("line", 0)].limits["line"].index.isin([0]).any()

    table = contingency_table(net, study).set_index("outage")
    line = table.loc["Line 1–2"]
    assert line.delta_losses_mw == pytest.approx(28.58, abs=0.02)
    assert line.line_limit_coverage == "0/14"
    assert study.outages[("line", 1)].limits["line"].at[0, "source"] == "illustrative"
    transformer = table.loc["Transformer 5–6"]
    assert transformer.new_violation_count == 3
    assert "B9 overvoltage" in transformer.new_violations
    assert transformer.existing_violation_count >= 3
    island = table.loc["Transformer 7–8"]
    assert island.unsupplied_buses == "B8"
    assert island.status == FlowStatus.ISLANDED
    assert island.new_violations is None


def test_solar_screen_stops_at_first_violation_and_keeps_original_case():
    net = load_case14()
    net.gen.vm_pu = net.gen.vm_pu.clip(upper=1.04)
    net.ext_grid.vm_pu = net.ext_grid.vm_pu.clip(upper=1.04)
    setpoints = net.gen.vm_pu.copy()
    permissive_ratings = IllustrativeLimits(
        line_ka=dict.fromkeys(net.line.index, 100), trafo_mva=dict.fromkeys(net.trafo.index, 10_000),
    )
    screens = run_solar_screen(net, 13, (0.6, 1.0), ("trafo", 2), max_mw=120, samples=4,
                               assumptions=permissive_ratings)
    assert len(screens) == 4
    assert net.gen.vm_pu.equals(setpoints)
    assert net.sgen.empty and net.trafo.in_service.all()
    summary = solar_summary(net, screens)
    assert summary["Highest sampled pass (MW)"].tolist() == [40, 0, 40, 40]
    assert summary["First failed or unresolved sample (MW)"].tolist() == [80, 40, 80, 80]
    assert summary["Constraint or outcome"].str.contains("B14 overvoltage").all()
    assert max(point.mw for screen in screens for point in screen.points) == 80
    for screen in screens:
        total = 4 if screen.outage else 5
        assert all(limit_coverage(point.result, "trafo") == (total, total) for point in screen.points)


def test_solar_screen_keeps_setpoints_and_requires_limit_coverage():
    net = load_case14()
    net.gen.vm_pu = 1.04
    net.ext_grid.vm_pu = 1.05
    scenario = operating_case(net, solar=(13, 100))
    assert scenario.gen.vm_pu.equals(net.gen.vm_pu)
    assert scenario.ext_grid.vm_pu.equals(net.ext_grid.vm_pu)
    screens = run_solar_screen(net, 13, (0.6, 1.0), ("trafo", 2), max_mw=120, samples=4)
    point, = screens[0].points
    assert point.result.status is FlowStatus.CONVERGED
    assert not point.result.violations
    assert not point.passes
    assert assess_n1_point(point.result) is N1Status.UNVERIFIED
    assert solar_summary(net, screens).iloc[0]["Constraint or outcome"] == "Incomplete limit coverage"


def test_solar_screen_reports_zero_injection_island_as_unresolved():
    net = load_case14()
    screens = run_solar_screen(net, 13, (0.6, 1.0), ("trafo", 3), max_mw=1, samples=2)
    islands = [screen for screen in screens if screen.outage == ("trafo", 3)]
    assert len(islands) == 2
    for screen in islands:
        point, = screen.points
        assert point.mw == 0
        assert point.result.status is FlowStatus.ISLANDED
        assert point.result.topology.unsupplied_buses == (7,)
        assert point.result.summary is None

import pytest

from gridscope.connection import connection_point, connection_section, connection_summary, hourly_case, run_connection_study
from gridscope.network import load_portugal_transmission, load_portugal_transmission_full, read_case_data
from gridscope.studies import N1Status, scheduled_demand_mw


def test_hourly_profiles_preserve_source_rows_and_fixed_winding_ratio():
    net = load_portugal_transmission_full()
    assert (len(net.bus), len(net.line), len(net.trafo)) == (304, 352, 205)
    profiles = read_case_data("pt_tx_2020_profiles.json")
    hourly = hourly_case(net, profiles, 0)
    assert hourly.gen.at[1, "p_mw"] == pytest.approx(684.31)
    assert hourly.ext_grid.scheduled_p_mw.item() == pytest.approx(333.921500375148)
    assert net.ext_grid.scheduled_p_mw.item() == pytest.approx(237.556)
    tap = hourly.trafo.iloc[0]
    ratio = 1 + (tap.tap_pos - tap.tap_neutral) * tap.tap_step_percent / 100
    assert ratio == pytest.approx(0.9916666666666667)


def test_full_snapshot_distinguishes_convergence_dispatch_and_islands():
    register = run_connection_study()
    intact = register.loc[register.outage.eq("Intact") & register.solar_mw.eq(600)]
    fixed, redispatched = (row for _, row in intact.iterrows())
    assert fixed.flow_status == "converged"
    assert fixed.assessment == N1Status.VIOLATION
    assert fixed.reference_p_mw == pytest.approx(-352.69, abs=0.05)
    assert "Reference #255 at B239 min_p_mw" in fixed.violations
    assert redispatched.assessment == N1Status.PASSED
    assert redispatched.redispatch_mw == pytest.approx(600)
    assert redispatched.reference_min_p_mw <= redispatched.reference_p_mw <= redispatched.reference_max_p_mw
    assert redispatched.redispatched_units

    mitigated = register.loc[register.solar_mw.eq(475)]
    assert mitigated.curtailment_tested_mw.eq(125).all()
    islands = mitigated.loc[mitigated.assessment.eq(N1Status.ISLANDED)]
    assert islands.buses_without_reference.tolist() == [303, 1]
    assert islands.thermal_margin_pp.isna().all()
    summary = connection_summary(register)
    assert summary.passed.tolist() == [4, 0, 1, 4]
    assert summary.violating.tolist() == [0, 4, 3, 0]


def test_hourly_mitigation_is_checked_against_each_selected_outage():
    register = run_connection_study(hours=(0,))
    summary = connection_summary(register)
    assert len(register) == 18
    assert summary.hour.eq("00:00").all()
    reduced, = summary.loc[summary.solar_mw.eq(475)].itertuples(index=False)
    assert reduced.curtailment_tested_mw == 125
    assert reduced.critical_outage.endswith("#538")
    assert reduced.thermal_margin_pp == pytest.approx(-3.079, abs=0.03)
    assert (reduced.passed, reduced.violating, reduced.unresolved) == (1, 3, 2)

    section, result = connection_section(0, 475, True, ("trafo", 538))
    unifilar = load_portugal_transmission()
    for kind in ("bus", "line", "trafo"):
        assert set(section[kind].index) == set(unifilar[kind].index)
    assert not section.trafo.at[538, "in_service"]
    assert section.sgen.loc[section.sgen.bus.eq(122), "p_mw"].item() == 475
    assert len(result.topology.active_buses) == 304
    assert result.tables["trafo"].at[539, "loading_percent"] == pytest.approx(100 - reduced.thermal_margin_pp)


def test_snapshot_register_uses_modelled_demand_even_without_a_solution(monkeypatch):
    baseline = load_portugal_transmission_full()
    outage = ("line", 282)
    scenario, result = connection_point(baseline, 600, True, outage, demand_scale=.9)
    demand = .9 * scheduled_demand_mw(baseline)
    assert scheduled_demand_mw(scenario) == pytest.approx(demand)
    assert result.summary is None

    monkeypatch.setattr("gridscope.connection.run_power_flow", lambda *args, **kwargs: result)
    register = run_connection_study(demand_scale=.9)
    assert register.demand_mw.tolist() == pytest.approx([demand] * 24)
    summary = connection_summary(register)
    assert summary.thermal_margin_pp.isna().all()
    assert summary.unresolved.eq(6).all()

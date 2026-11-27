from math import sqrt

import pandapower as pp
import pytest
from pandapower.networks import case14
from pandas.testing import assert_frame_equal

from gridscope.constraints import IllustrativeLimits
from gridscope.network import inventory, load_case14
from gridscope.power_flow import FlowStatus, run_power_flow


def two_bus_case():
    net = pp.create_empty_network()
    source, load_bus = pp.create_buses(net, 2, vn_kv=10, min_vm_pu=0.95, max_vm_pu=1.05)
    pp.create_ext_grid(net, source)
    pp.create_line_from_parameters(net, source, load_bus, length_km=1, r_ohm_per_km=1,
                                   x_ohm_per_km=1, c_nf_per_km=0, max_i_ka=0.4)
    pp.create_load(net, load_bus, p_mw=4.5, q_mvar=4.5)
    return net


def test_ieee_14_against_published_matpower_solution():
    # Annex A3, MATPOWER 6.0 runpf(case14), linked in ENGINEERING_METHODOLOGY.md.
    result = run_power_flow(load_case14())
    assert result.status is FlowStatus.CONVERGED
    assert result.topology.reference_buses == (0,)
    assert result.topology.unsupplied_buses == ()
    expected_vm = [1.060, 1.045, 1.010, 1.018, 1.020, 1.070, 1.062, 1.090, 1.056, 1.051,
                   1.057, 1.055, 1.050, 1.036]
    expected_angle = [0, -4.983, -12.725, -10.313, -8.774, -14.221, -13.360, -13.360, -14.939,
                      -15.097, -14.791, -15.076, -15.156, -16.034]
    # Published voltage and angle tables are rounded to three decimal places.
    assert result.tables["bus"].vm_pu.to_numpy() == pytest.approx(expected_vm, abs=5.1e-4)
    assert result.tables["bus"].va_degree.to_numpy() == pytest.approx(expected_angle, abs=5.1e-4)
    assert result.tables["ext_grid"].iloc[0].p_mw == pytest.approx(232.39, abs=0.0051)
    assert result.tables["ext_grid"].iloc[0].q_mvar == pytest.approx(-16.55, abs=0.0051)
    assert result.tables["line"].loc[0, "p_from_mw"] == pytest.approx(156.88, abs=0.0051)
    assert result.summary.demand_mw == pytest.approx(259.0, abs=1e-8)
    assert result.summary.branch_loss_mw == pytest.approx(13.39, abs=0.0051)


def test_two_bus_analytic_solution_and_balance():
    result = run_power_flow(two_bus_case())
    assert result.status is FlowStatus.CONVERGED
    # V_r = 9 kV gives S_r = V_r*(10 - V_r)/(1 - j) = 4.5 + j4.5 MVA.
    assert result.tables["bus"].loc[1, "vm_kv"] == pytest.approx(9.0)
    assert result.tables["bus"].loc[1, "va_degree"] == pytest.approx(0.0, abs=1e-8)
    assert result.tables["line"].loc[0, "i_from_ka"] == pytest.approx(1 / sqrt(6))
    assert result.summary.branch_loss_mw == pytest.approx(0.5)
    assert result.summary.generation_mw == pytest.approx(5.0)
    assert result.summary.balance_mw == pytest.approx(0.0, abs=1e-8)
    assert result.summary.balance_mvar == pytest.approx(0.0, abs=1e-8)


def test_increased_load_changes_voltage_losses_and_slack_output():
    net = two_bus_case()
    # V_r = 8 kV delivers 8 + j8 MVA for the same series impedance.
    net.load.loc[0, ["p_mw", "q_mvar"]] = [8, 8]
    result = run_power_flow(net)
    assert result.status is FlowStatus.CONVERGED
    assert result.tables["bus"].loc[1, "vm_kv"] == pytest.approx(8.0)
    assert result.summary.demand_mw == pytest.approx(8.0)
    assert result.summary.branch_loss_mw == pytest.approx(2.0)
    assert result.tables["ext_grid"].loc[0, "p_mw"] == pytest.approx(10.0)


def test_reports_voltage_and_thermal_violations_independently():
    result = run_power_flow(two_bus_case())
    bus, line = result.violations
    assert (bus.element, bus.index, bus.constraint, bus.unit, bus.source) == ("bus", 1, "undervoltage", "p.u.", "case")
    assert bus.value == pytest.approx(0.90)
    assert bus.limit == pytest.approx(0.95)
    assert (line.element, line.index, line.constraint, line.unit, line.source) == ("line", 0, "overload", "%", "case")
    assert line.value == pytest.approx(100 / (sqrt(6) * 0.4))


def test_open_switch_leaves_an_unsupplied_island():
    net = two_bus_case()
    pp.create_switch(net, bus=0, element=0, et="l", closed=False)
    result = run_power_flow(net)
    assert result.status is FlowStatus.ISLANDED
    assert result.topology.unsupplied_buses == (1,)
    assert result.summary is None and result.tables == {}


def test_ieee_radial_branch_outage_leaves_bus_eight_unsupplied():
    net = load_case14()
    radial_branch = net.trafo.hv_bus.eq(6) & net.trafo.lv_bus.eq(7)
    assert radial_branch.sum() == 1
    net.trafo.loc[radial_branch, "in_service"] = False
    result = run_power_flow(net)
    assert result.status is FlowStatus.ISLANDED
    assert result.topology.unsupplied_buses == (7,)
    assert result.summary is None and result.tables == {}


def test_missing_reference_is_distinct_from_an_island():
    net = two_bus_case()
    net.ext_grid.in_service = False
    result = run_power_flow(net)
    assert result.status is FlowStatus.MISSING_REFERENCE
    assert result.topology.unsupplied_buses == (0, 1)
    assert result.summary is None and result.tables == {}


def test_non_convergence_discards_previously_converged_results():
    net = two_bus_case()
    pp.runpp(net, numba=False)
    # Equal P and Q force zero angle here. V_r(10 - V_r)/2 <= 12.5 MW for any V_r.
    net.load.loc[0, ["p_mw", "q_mvar"]] = [20, 20]
    result = run_power_flow(net)
    assert result.status is FlowStatus.NON_CONVERGED
    assert (result.summary, result.tables, result.violations) == (None, {}, ())
    assert net.converged
    assert net.res_bus.loc[1, "vm_pu"] == pytest.approx(0.9)


def test_case14_thermal_placeholders_are_not_limits():
    result = run_power_flow(load_case14())
    for branch in ("line", "trafo"):
        assert result.limits[branch].source.eq("missing").all()
        assert result.tables[branch].loading_percent.isna().all()
    assert {violation.index for violation in result.violations} == {5, 6, 7}
    assert all(violation.constraint == "overvoltage" for violation in result.violations)


def test_missing_voltage_and_thermal_inputs_stay_missing():
    net = two_bus_case()
    net.bus.loc[1, ["min_vm_pu", "max_vm_pu"]] = float("nan")
    net.line.loc[0, "max_i_ka"] = float("nan")
    result = run_power_flow(net)
    assert result.status is FlowStatus.CONVERGED
    assert result.limits["bus"].loc[1, "source"] == "missing"
    assert result.limits["line"].loc[0, "source"] == "missing"
    assert result.tables["line"].loading_percent.isna().all()
    assert result.violations == ()


def test_explicit_assumption_changes_coverage_but_not_electrical_case():
    net = load_case14()
    reference_tables = inventory(case14())
    previous_results = net.res_bus.copy()
    limits = IllustrativeLimits(line_ka={0: 0.5}, trafo_mva={0: 25}, bus_voltage_pu={7: (0.94, 1.10)})
    result = run_power_flow(net, limits)
    assert result.status is FlowStatus.CONVERGED
    assert result.limits["line"].loc[0, "source"] == "illustrative"
    assert result.limits["line"].loc[1, "source"] == "missing"
    assert result.limits["trafo"].loc[0, "source"] == "illustrative"
    # Compare both windings using the published branch 4–7 flows and bus voltages.
    hv_mva = sqrt(28.07**2 + 9.68**2) / 1.018
    lv_mva = sqrt(28.07**2 + 11.38**2) / 1.062
    assert result.tables["trafo"].loc[0, "loading_percent"] == pytest.approx(100 * max(hv_mva, lv_mva) / 25, abs=0.1)
    assert result.limits["bus"].loc[7, "source"] == "illustrative"
    assert all(v.element != "bus" or v.index != 7 for v in result.violations)
    assert {(v.element, v.index) for v in result.violations if v.source == "illustrative"} == {("line", 0), ("trafo", 0)}
    for element, table in inventory(net).items():
        assert_frame_equal(table, reference_tables[element])
    assert_frame_equal(net.res_bus, previous_results)


def test_invalid_illustrative_limits_are_rejected():
    net = load_case14()
    with pytest.raises(ValueError, match="Invalid illustrative rating"):
        run_power_flow(net, IllustrativeLimits(line_ka={0: 0}))
    with pytest.raises(ValueError, match="Invalid illustrative voltage band"):
        run_power_flow(net, IllustrativeLimits(bus_voltage_pu={14: (0.95, 1.10)}))

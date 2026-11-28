"""Transmission connection study with published ATTEST dispatch and hourly profiles."""

from copy import deepcopy
from math import isfinite

import pandas as pd
from pandapower.auxiliary import pandapowerNet
from pandapower.toolbox import select_subnet

from .constraints import DISPATCH_BOUNDS, GENERATION_ELEMENTS
from .network import (
    PORTUGAL_TRANSMISSION_CASE, load_portugal_transmission, load_portugal_transmission_full, read_case_data,
)
from .power_flow import PowerFlowResult, run_power_flow
from .studies import (
    BRANCH_TERMINALS, Branch, N1Status, assess_n1_point, branch_label, limit_coverage, operating_case, scheduled_demand_mw,
    violation_text,
)

SOLAR_BUS = 122
REQUEST_MW = 600.0
REDUCED_MW = 475.0
STUDY_OUTAGES = (("trafo", 538), ("trafo", 539), ("trafo", 540), ("line", 282), ("line", 283))
DISPATCH_TECHNOLOGIES = ("FHC", "FOG")


def connection_scenarios(hourly: bool) -> tuple[tuple[float, bool], ...]:
    mitigation = ((REQUEST_MW, True), (REDUCED_MW, True))
    return ((0.0, False), *mitigation) if hourly else ((0.0, False), (REQUEST_MW, False), *mitigation)


def hourly_case(net: pandapowerNet, profiles: dict, hour: int) -> pandapowerNet:
    if not 0 <= hour < 24:
        raise ValueError("Hour must be between 0 and 23.")
    case = deepcopy(net)
    values = {
        field: pd.Series({int(index): series[hour] for index, series in rows.items()}, dtype=float)
        for field, rows in profiles.items()
    }
    case.load["p_mw"] = case.load.bus.map(values["load_p_mw"])
    case.load["q_mvar"] = case.load.bus.map(values["load_q_mvar"])
    for kind in GENERATION_ELEMENTS:
        units = case[kind]
        units["in_service"] = values["gen_status"].loc[units.index].astype(bool)
        if kind == "ext_grid":
            units["scheduled_p_mw"] = values["gen_p_mw"].loc[units.index]
        else:
            units["p_mw"] = values["gen_p_mw"].loc[units.index]
        if kind == "sgen":
            units["q_mvar"] = values["gen_q_mvar"].loc[units.index]
        else:
            units["vm_pu"] = values["gen_vm_pu"].loc[units.index]

    taps = case.trafo
    ratio_change = values["tap_ratio"].loc[taps.index] - 1
    steps = (100 * ratio_change / taps.tap_step_percent).fillna(0).round()
    taps["tap_pos"] = taps.tap_neutral + steps
    # Preserve the hourly winding ratio exactly while retaining its discrete tap position.
    taps["tap_step_percent"] = (100 * ratio_change / steps.replace(0, float("nan"))).fillna(taps.tap_step_percent)
    return case


def reduce_conventional_dispatch(case: pandapowerNet, injection_mw: float) -> pd.Series:
    """Reduce scheduled P in proportion to available downward margin on online FHC and FOG units."""
    generators = case.gen
    eligible = generators.in_service & generators.technology.isin(DISPATCH_TECHNOLOGIES)
    units = generators.loc[eligible]
    headroom = (units.p_mw - units.min_p_mw).clip(lower=0)
    available = headroom.sum()
    if not injection_mw or not available:
        return headroom.iloc[:0]
    reduction = headroom[headroom > 0] * min(1.0, injection_mw / available)
    generators.loc[reduction.index, "p_mw"] -= reduction
    return reduction


def _connection_scenario(baseline: pandapowerNet, injection: float, redispatch: bool,
                         demand_scale: float) -> tuple[pandapowerNet, pd.Series]:
    case = operating_case(baseline, demand_scale, solar=(SOLAR_BUS, injection) if injection else None)
    reduction = reduce_conventional_dispatch(case, injection) if redispatch else pd.Series(dtype=float)
    return case, reduction


def _solve_connection_outage(scenario: pandapowerNet, outage: Branch | None, *,
                             capture_phasors: bool = False) -> tuple[pandapowerNet, PowerFlowResult]:
    case = operating_case(scenario, outage=outage) if outage else scenario
    return case, run_power_flow(case, check_dispatch=True, capture_phasors=capture_phasors)


def load_connection_case(hour: int | None = None) -> pandapowerNet:
    net = load_portugal_transmission_full()
    return net if hour is None else hourly_case(net, read_case_data("pt_tx_2020_profiles.json"), hour)


def connection_point(baseline: pandapowerNet, injection: float, redispatch: bool, outage: Branch | None, *,
                     demand_scale: float = 1.0, capture_phasors: bool = False) -> tuple[pandapowerNet, PowerFlowResult]:
    scenario, _ = _connection_scenario(baseline, injection, redispatch, demand_scale)
    return _solve_connection_outage(scenario, outage, capture_phasors=capture_phasors)


def connection_diagram_section(case: pandapowerNet, buses) -> pandapowerNet:
    section = select_subnet(case, buses, keep_everything_else=True)
    section.name = PORTUGAL_TRANSMISSION_CASE
    return section


def connection_section(hour: int | None, injection: float, redispatch: bool,
                       outage: Branch | None) -> tuple[pandapowerNet, PowerFlowResult]:
    """Solve the study point on the complete network and retain the unifilar's equipment."""
    case, result = connection_point(load_connection_case(hour), injection, redispatch, outage)
    return connection_diagram_section(case, load_portugal_transmission().bus.index), result


def _margin(result: PowerFlowResult, power: str) -> float | None:
    lower, upper, _ = DISPATCH_BOUNDS[power]
    # The imposed fixed-PQ solar setpoint is excluded from the existing generators' capability margin.
    units = pd.concat([result.tables[kind] for kind in GENERATION_ELEMENTS]).query("source == 'case'")
    margin = pd.concat([units[power] - units[lower], units[upper] - units[power]]).min()
    return None if pd.isna(margin) else float(margin)


def _case_row(case: pandapowerNet, result: PowerFlowResult) -> dict:
    row = {
        "assessment": assess_n1_point(result).value,
        "flow_status": result.status.value,
        "buses_without_reference": len(result.topology.unsupplied_buses),
        "unreferenced_bus_ids": " ".join(map(str, result.topology.unsupplied_buses)),
        "limit_coverage": " | ".join(f"{kind} {known}/{total}" for kind in result.limits
                                     for known, total in [limit_coverage(result, kind)]),
        "violations": " | ".join(violation_text(case, violation) for violation in result.violations),
    }
    if result.summary is None:
        return row | dict.fromkeys((
            "critical_branch", "critical_branch_limit", "critical_branch_limit_unit", "critical_branch_limit_source",
            "max_loading_percent", "thermal_margin_pp", "voltage_margin_pu", "generation_p_margin_mw",
            "generation_q_margin_mvar", "reference_p_mw", "reference_q_mvar", "reference_min_p_mw",
            "reference_max_p_mw", "reference_min_q_mvar", "reference_max_q_mvar", "reference_limit_source",
        ), float("nan"))

    thermal = pd.concat({kind: result.tables[kind].loading_percent for kind in BRANCH_TERMINALS}).dropna()
    kind, index = thermal.idxmax()
    branch = result.tables[kind].loc[index]
    limit_column, limit_unit = ("limit_ka", "kA") if kind == "line" else ("limit_mva", "MVA")
    buses = result.tables["bus"]
    reference = result.tables["ext_grid"].iloc[0]
    row.update(
        critical_branch=branch_label(case, (kind, index)),
        critical_branch_limit=branch[limit_column],
        critical_branch_limit_unit=limit_unit,
        critical_branch_limit_source=branch.source,
        max_loading_percent=thermal.max(),
        thermal_margin_pp=100 - thermal.max(),
        voltage_margin_pu=min((buses.vm_pu - buses.min_vm_pu).min(), (buses.max_vm_pu - buses.vm_pu).min()),
        generation_p_margin_mw=_margin(result, "p_mw"),
        generation_q_margin_mvar=_margin(result, "q_mvar"),
        reference_p_mw=reference.p_mw,
        reference_q_mvar=reference.q_mvar,
        reference_min_p_mw=reference.min_p_mw,
        reference_max_p_mw=reference.max_p_mw,
        reference_min_q_mvar=reference.min_q_mvar,
        reference_max_q_mvar=reference.max_q_mvar,
        reference_limit_source=reference.source,
    )
    return row


def run_connection_study(*, hours: range | tuple[int, ...] | None = None, demand_scale: float = 1.0) -> pd.DataFrame:
    """Check the intact grid and selected outages at 0, 600 and 475 MW."""
    if hours is not None and not hours:
        raise ValueError("Select at least one hourly operating point.")
    if not isfinite(demand_scale) or demand_scale < 0:
        raise ValueError("Demand scale must be finite and non-negative.")
    net = load_portugal_transmission_full()
    profiles = read_case_data("pt_tx_2020_profiles.json") if hours is not None else None
    rows = []
    for hour in (None,) if hours is None else hours:
        baseline = net if hour is None else hourly_case(net, profiles, hour)
        for injection, redispatch in connection_scenarios(hour is not None):
            scenario, reduction = _connection_scenario(baseline, injection, redispatch, demand_scale)
            for outage in (None, *STUDY_OUTAGES):
                case, result = _solve_connection_outage(scenario, outage)
                rows.append({
                    "hour": "Snapshot" if hour is None else f"{hour:02d}:00",
                    "solar_bus": SOLAR_BUS,
                    "solar_mw": injection,
                    "redispatch": redispatch,
                    "redispatch_mw": reduction.sum(),
                    "redispatched_units": " | ".join(
                        f"#{index} B{case.gen.at[index, 'bus']} -{mw:.3f} MW" for index, mw in reduction.items()
                    ),
                    "curtailment_tested_mw": REQUEST_MW - injection if redispatch else 0.0,
                    "demand_mw": scheduled_demand_mw(case),
                    "reference_scheduled_p_mw": case.ext_grid.scheduled_p_mw.iloc[0],
                    "outage": branch_label(case, outage) if outage else "Intact",
                    **_case_row(case, result),
                })
    return pd.DataFrame(rows)


def connection_summary(register: pd.DataFrame) -> pd.DataFrame:
    """Identify the worst thermal case and count every outcome for each injection and hour."""
    rows = []
    for (hour, injection, redispatch), group in register.groupby(["hour", "solar_mw", "redispatch"], sort=False):
        solved = group.dropna(subset=["thermal_margin_pp"])
        worst = solved.loc[solved.thermal_margin_pp.idxmin()] if not solved.empty else {}
        count = group.assessment.value_counts()
        rows.append({
            "hour": hour, "solar_mw": injection, "redispatch": redispatch,
            "curtailment_tested_mw": group.curtailment_tested_mw.iloc[0],
            "critical_outage": worst.get("outage"), "critical_branch": worst.get("critical_branch"),
            "thermal_margin_pp": worst.get("thermal_margin_pp"),
            "thermal_limit_source": worst.get("critical_branch_limit_source"),
            "voltage_margin_pu": group.voltage_margin_pu.min(),
            "generation_p_margin_mw": group.generation_p_margin_mw.min(),
            "generation_q_margin_mvar": group.generation_q_margin_mvar.min(),
            "passed": count.get(N1Status.PASSED, 0), "violating": count.get(N1Status.VIOLATION, 0),
            "unresolved": count.get(N1Status.UNVERIFIED, 0) + count.get(N1Status.ISLANDED, 0),
        })
    return pd.DataFrame(rows)

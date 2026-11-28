"""Reproducible branch-outage and solar connection studies."""

from copy import deepcopy
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

import numpy as np
import pandapower as pp
import pandas as pd
from pandapower.auxiliary import pandapowerNet

from .constraints import GENERATION_ELEMENTS, IllustrativeLimits, Violation
from .network import PORTUGAL_TRANSMISSION_CASE, PORTUGAL_TRANSMISSION_FULL_CASE
from .power_flow import FlowStatus, PowerFlowResult, run_power_flow

BRANCH_TERMINALS = {"line": ("from_bus", "to_bus"), "trafo": ("hv_bus", "lv_bus")}
BRANCH_NAMES = {"line": "Line", "trafo": "Transformer"}
SOLAR_GENERATOR_TYPE = "PV"
PORTUGAL_SOLAR_OUTAGE = ("line", 79)  # B29–B82 in the published snapshot.
PORTUGAL_SOLAR_MAX_MW = 18.0
PORTUGAL_DEMO_SOLAR_OUTAGE = ("line", 77)  # B44–B97, the connection of the demo's solar bus.
PORTUGAL_DEMO_SOLAR_MAX_MW = 12.0
TRANSMISSION_SOLAR_OUTAGE = ("trafo", 538)  # One of the three B83–B122 transformers.
TRANSMISSION_SOLAR_MAX_MW = 800.0
Branch = tuple[str, int]


class N1Status(StrEnum):
    PASSED = "within limits"
    VIOLATION = "limit violation"
    ISLANDED = "unsupplied island"
    UNVERIFIED = "unverified"


@dataclass(frozen=True)
class ContingencyStudy:
    base: PowerFlowResult
    outages: dict[Branch, PowerFlowResult]


@dataclass(frozen=True)
class SolarPoint:
    mw: float
    result: PowerFlowResult

    @property
    def passes(self) -> bool:
        return assess_n1_point(self.result) is N1Status.PASSED


@dataclass(frozen=True)
class SolarScreen:
    demand_scale: float
    outage: Branch | None
    points: tuple[SolarPoint, ...]


def branch_outages(net: pandapowerNet) -> list[Branch]:
    return [(kind, index) for kind in BRANCH_TERMINALS for index in net[kind].index[net[kind].in_service]]


def branch_connection(net: pandapowerNet, branch: Branch) -> str:
    kind, index = branch
    first, second = BRANCH_TERMINALS[kind]
    row = net[kind].loc[index]
    suffix = f" · #{index}" if net.name in (PORTUGAL_TRANSMISSION_CASE, PORTUGAL_TRANSMISSION_FULL_CASE) else ""
    return f"{net.bus.at[row[first], 'name']}–{net.bus.at[row[second], 'name']}{suffix}"


def branch_label(net: pandapowerNet, branch: Branch) -> str:
    return f"{BRANCH_NAMES[branch[0]]} {branch_connection(net, branch)}"


def scheduled_demand_mw(net: pandapowerNet) -> float:
    active = net.load.loc[net.load.in_service]
    return (active.p_mw * active.scaling).sum()


def operating_case(
    net: pandapowerNet,
    demand_scale: float = 1.0,
    outage: Branch | None = None,
    solar: tuple[int, float] | None = None,
) -> pandapowerNet:
    scenario = deepcopy(net)
    scenario.load.scaling *= demand_scale
    if outage is not None:
        kind, index = outage
        scenario[kind].at[index, "in_service"] = False
    if solar is not None:
        bus, mw = solar
        pp.create_sgen(scenario, bus, p_mw=mw, q_mvar=0.0, name="Study solar injection", type=SOLAR_GENERATOR_TYPE,
                       min_p_mw=0.0, max_p_mw=mw, min_q_mvar=0.0, max_q_mvar=0.0, limit_source="illustrative")
    return scenario


def run_n_minus_one(net: pandapowerNet, assumptions: IllustrativeLimits | None = None) -> ContingencyStudy:
    base = run_power_flow(net, assumptions)
    outages = {}
    for branch in branch_outages(net):
        outages[branch] = run_power_flow(operating_case(net, outage=branch), assumptions)
    return ContingencyStudy(base, outages)


def limit_coverage(result: PowerFlowResult, kind: str) -> tuple[int, int]:
    limits = result.limits[kind]
    available = {"case", "illustrative"}
    return int(limits.source.isin(available).sum()), len(limits)


def assess_n1_point(result: PowerFlowResult) -> N1Status:
    if result.status is FlowStatus.ISLANDED:
        return N1Status.ISLANDED
    if result.summary is None:
        return N1Status.UNVERIFIED
    if result.violations:
        return N1Status.VIOLATION
    coverage = [limit_coverage(result, kind) for kind in result.limits]
    return N1Status.PASSED if all(known == total for known, total in coverage) else N1Status.UNVERIFIED


def unsupplied_buses(net: pandapowerNet, result: PowerFlowResult) -> str:
    return ", ".join(f"B{net.bus.at[index, 'name']}" for index in result.topology.unsupplied_buses)


def violation_text(net: pandapowerNet, violation: Violation) -> str:
    element, index = violation.element, violation.index
    if element == "bus":
        label = f"B{net.bus.at[index, 'name']}"
    elif element in GENERATION_ELEMENTS:
        bus = net[element].at[index, "bus"]
        label = f"{'Reference' if element == 'ext_grid' else 'Generator'} #{index} at B{net.bus.at[bus, 'name']}"
    else:
        label = branch_label(net, (element, index))
    return f"{label} {violation.constraint}: {violation.value:.5g} / {violation.limit:g} {violation.unit} ({violation.source})"


def _violation_keys(result: PowerFlowResult) -> set[tuple[str, int, str]]:
    return {(item.element, item.index, item.constraint) for item in result.violations}


def contingency_table(net: pandapowerNet, study: ContingencyStudy) -> pd.DataFrame:
    base_keys = _violation_keys(study.base)
    rows = []
    for (kind, index), result in study.outages.items():
        comparable = study.base.summary is not None and result.summary is not None
        new, existing = [], []
        if comparable:
            for item in result.violations:
                target = existing if (item.element, item.index, item.constraint) in base_keys else new
                target.append(violation_text(net, item))
        rows.append({
            "outage": branch_label(net, (kind, index)),
            "status": result.status.value,
            "assessment": assess_n1_point(result).value,
            "message": result.message,
            "unsupplied_buses": unsupplied_buses(net, result),
            **{f"{element}_limit_coverage": "{}/{}".format(*limit_coverage(result, element))
               for element in ("bus", *BRANCH_TERMINALS)},
            "delta_losses_mw": result.summary.branch_loss_mw - study.base.summary.branch_loss_mw if comparable else None,
            "new_violation_count": len(new) if comparable else None,
            "existing_violation_count": len(existing) if comparable else None,
            "new_violations": " | ".join(new) if comparable else None,
            "existing_violations": " | ".join(existing) if comparable else None,
        })
    table = pd.DataFrame(rows)
    if not table.empty:
        table = table.astype({"new_violation_count": "Int64", "existing_violation_count": "Int64"})
    return table


def run_solar_screen(
    net: pandapowerNet,
    bus: int,
    demand_scales: tuple[float, float],
    outage: Branch,
    max_mw: float,
    samples: int = 13,
    assumptions: IllustrativeLimits | None = None,
    *,
    capture_phasors: bool = False,
) -> tuple[SolarScreen, ...]:
    """Sample upward from zero for each demand level, stopping on the first failed check."""
    if bus not in net.bus.index or not net.bus.at[bus, "in_service"]:
        raise ValueError("Select an in-service connection bus.")
    if outage not in branch_outages(net):
        raise ValueError("Select an in-service branch outage.")
    if any(not isfinite(scale) or scale < 0 for scale in demand_scales) or demand_scales[0] >= demand_scales[1]:
        raise ValueError("Enter two increasing, non-negative demand levels.")
    if not isfinite(max_mw) or max_mw <= 0 or not 2 <= samples <= 51:
        raise ValueError("Enter a positive maximum injection and 2–51 sample points.")

    screens = []
    for scale in demand_scales:
        for branch in (None, outage):
            scenario = operating_case(net, scale, branch, (bus, 0.0))
            generator = scenario.sgen.index[-1]
            points = []
            for mw in np.linspace(0.0, max_mw, samples):
                scenario.sgen.loc[generator, ["p_mw", "max_p_mw"]] = mw
                point = SolarPoint(float(mw), run_power_flow(scenario, assumptions, capture_phasors=capture_phasors))
                points.append(point)
                if not point.passes:
                    break
            screens.append(SolarScreen(scale, branch, tuple(points)))
    return tuple(screens)


def solar_summary(net: pandapowerNet, screens: tuple[SolarScreen, ...]) -> pd.DataFrame:
    rows = []
    for screen in screens:
        last = screen.points[-1]
        if last.passes:
            highest, first_stop, detail = last.mw, None, "Requested maximum tested"
        else:
            highest = screen.points[-2].mw if len(screen.points) > 1 else None
            first_stop = last.mw
            detail = " | ".join(violation_text(net, item) for item in last.result.violations)
            if not detail:
                detail = ("Incomplete limit coverage" if last.result.summary is not None else
                          f"{last.result.status.value}: {unsupplied_buses(net, last.result) or last.result.message}")
        rows.append({
            "Demand": f"{screen.demand_scale:g} × base",
            "Network": branch_label(net, screen.outage) if screen.outage else "Intact",
            "Highest sampled pass (MW)": highest,
            "First failed or unresolved sample (MW)": first_stop,
            "Constraint or outcome": detail,
        })
    return pd.DataFrame(rows)

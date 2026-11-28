"""Run an isolated AC power flow and publish only validated results."""

from copy import deepcopy
from dataclasses import dataclass, field
from enum import StrEnum

import numpy as np
import pandapower as pp
import pandas as pd
from pandapower.auxiliary import pandapowerNet
from pandapower.pypower.idx_brch import F_BUS, T_BUS

from .constraints import (
    IllustrativeLimits, Violation, assess_dispatch_limits, assess_limits, resolve_dispatch_limits, resolve_limits,
)
from .network import NetworkTopology, check_topology

BALANCE_TOLERANCE = 1e-5  # MW for active power and MVAr for reactive power.
POWER_COLUMNS = ["p_mw", "q_mvar"]
RESULT_COLUMNS = {
    "bus": ["vm_pu", "va_degree", *POWER_COLUMNS],
    "line": ["p_from_mw", "q_from_mvar", "p_to_mw", "q_to_mvar", "i_from_ka", "i_to_ka", "pl_mw", "ql_mvar"],
    "trafo": ["p_hv_mw", "q_hv_mvar", "p_lv_mw", "q_lv_mvar", "i_hv_ka", "i_lv_ka", "pl_mw", "ql_mvar"],
    **{element: POWER_COLUMNS for element in ("ext_grid", "gen", "sgen", "load", "shunt")},
}


class FlowStatus(StrEnum):
    CONVERGED = "converged"
    MISSING_REFERENCE = "missing reference"
    ISLANDED = "unsupplied island"
    NON_CONVERGED = "non-converged"
    INVALID_RESULTS = "invalid numerical results"
    UNBALANCED = "power balance failed"


@dataclass(frozen=True)
class SystemSummary:
    generation_mw: float
    generation_mvar: float
    demand_mw: float
    demand_mvar: float
    shunt_absorption_mw: float
    shunt_absorption_mvar: float
    branch_loss_mw: float
    branch_absorption_mvar: float
    balance_mw: float
    balance_mvar: float
    min_vm_pu: float
    max_vm_pu: float


@dataclass(frozen=True)
class TerminalPhasors:
    voltage: complex
    current: complex
    terms: tuple[tuple[complex, complex], ...]


@dataclass(frozen=True)
class PowerFlowResult:
    status: FlowStatus
    message: str
    topology: NetworkTopology
    limits: dict[str, pd.DataFrame]
    summary: SystemSummary | None = None
    tables: dict[str, pd.DataFrame] = field(default_factory=dict)
    violations: tuple[Violation, ...] = ()
    branch_phasors: dict[tuple[str, int], tuple[TerminalPhasors, TerminalPhasors]] = field(default_factory=dict)


def _result_tables(net: pandapowerNet, limits: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    tables = {}
    for element, columns in RESULT_COLUMNS.items():
        inputs = net[element]
        if element in limits:
            active_index = limits[element].index
        else:
            active_index = inputs.index[inputs.in_service & inputs.bus.isin(limits["bus"].index)]
        tables[element] = net[f"res_{element}"].loc[active_index, columns].sort_index()
    return tables


def _summarize(tables: dict[str, pd.DataFrame]) -> SystemSummary:
    generation = sum(tables[element][POWER_COLUMNS].sum() for element in ("ext_grid", "gen", "sgen"))
    demand = tables["load"][POWER_COLUMNS].sum()
    shunt = tables["shunt"][POWER_COLUMNS].sum()
    branch_p, branch_q = sum(tables[element][["pl_mw", "ql_mvar"]].sum() for element in ("line", "trafo"))
    balance_p = generation.p_mw - demand.p_mw - shunt.p_mw - branch_p
    balance_q = generation.q_mvar - demand.q_mvar - shunt.q_mvar - branch_q
    voltage = tables["bus"].vm_pu
    return SystemSummary(
        generation.p_mw, generation.q_mvar, demand.p_mw, demand.q_mvar, shunt.p_mw, shunt.q_mvar,
        branch_p, branch_q, balance_p, balance_q, voltage.min(), voltage.max(),
    )


def _branch_phasors(net):
    # Map the original branch rows to the solver rows, which omit open branches.
    internal = net._ppc["internal"]
    active = internal["branch_is"]
    if not active.any():
        return {}
    solver_rows = active.cumsum() - 1
    voltage = internal["V"]
    matrices = (internal["Yf"], internal["Yt"])
    currents = tuple(matrix @ voltage for matrix in matrices)
    endpoints = internal["branch"][:, [F_BUS, T_BUS]].real.astype(int)
    phasors = {}
    for kind in ("line", "trafo"):
        if kind not in net._pd2ppc_lookups["branch"]:
            continue
        first, last = net._pd2ppc_lookups["branch"][kind]
        mask = active[first:last]
        for index, row in zip(net[kind].index[mask], solver_rows[first:last][mask], strict=True):
            terminals = []
            for terminal, (matrix, current) in enumerate(zip(matrices, currents, strict=True)):
                admittance = matrix.getrow(row)
                terms = tuple(zip(admittance.data, voltage[admittance.indices], strict=True))
                terminals.append(TerminalPhasors(voltage[endpoints[row, terminal]], current[row], terms))
            phasors[kind, index] = tuple(terminals)
    return phasors


def run_power_flow(net: pandapowerNet, assumptions: IllustrativeLimits | None = None, *,
                   capture_phasors: bool = False, check_dispatch: bool = False) -> PowerFlowResult:
    """Solve the supported line and transformer network on a private copy."""
    topology = check_topology(net)
    limits = resolve_limits(net, assumptions)
    if check_dispatch:
        limits.update(resolve_dispatch_limits(net, limits["bus"].index))
    if not topology.reference_buses:
        return PowerFlowResult(FlowStatus.MISSING_REFERENCE, "No in-service AC reference bus.", topology, limits)
    if topology.unsupplied_buses:
        return PowerFlowResult(
            FlowStatus.ISLANDED, f"Unreferenced in-service bus IDs: {topology.unsupplied_buses}.", topology, limits,
        )

    working = deepcopy(net)
    working.converged = False
    try:
        pp.runpp(
            working, algorithm="nr", calculate_voltage_angles=True, init="dc", trafo_model="pi",
            tolerance_mva=1e-8, max_iteration=30, enforce_p_lims=False, enforce_q_lims=check_dispatch,
            voltage_depend_loads=False,
            distributed_slack=False, numba=False, lightsim2grid=False, check_connectivity=True,
        )
    except pp.LoadflowNotConverged as error:
        return PowerFlowResult(FlowStatus.NON_CONVERGED, str(error), topology, limits)
    if not working.converged:
        return PowerFlowResult(FlowStatus.NON_CONVERGED, "Solver returned without convergence.", topology, limits)

    tables = _result_tables(working, limits)
    if any(not np.isfinite(table.to_numpy(dtype=float)).all() for table in tables.values()):
        return PowerFlowResult(FlowStatus.INVALID_RESULTS, "Non-finite electrical quantities.", topology, limits)
    summary = _summarize(tables)
    if max(abs(summary.balance_mw), abs(summary.balance_mvar)) > BALANCE_TOLERANCE:
        message = f"Residuals are {summary.balance_mw:.6g} MW and {summary.balance_mvar:.6g} MVAr."
        return PowerFlowResult(FlowStatus.UNBALANCED, message, topology, limits)

    tables["bus"].insert(1, "vm_kv", tables["bus"].vm_pu * net.bus.vn_kv)
    for element, limit_table in limits.items():
        tables[element] = tables[element].join(limit_table)
    violations = assess_limits(working, tables)
    if check_dispatch:
        violations += assess_dispatch_limits(tables)
    phasors = _branch_phasors(working) if capture_phasors else {}
    return PowerFlowResult(FlowStatus.CONVERGED, "AC power flow converged.", topology, limits, summary, tables,
                           violations, phasors)

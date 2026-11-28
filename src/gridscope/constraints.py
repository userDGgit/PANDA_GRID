"""Resolve limit provenance and evaluate the solved operating point."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from math import isfinite, sqrt

import numpy as np
import pandas as pd
from pandapower.auxiliary import pandapowerNet

VOLTAGE_TOLERANCE_PU = 1e-6
LOADING_TOLERANCE_PERCENT = 1e-4
DISPATCH_TOLERANCE = 1e-3  # MW or MVAr, matching the snapshot's published precision.
GENERATION_ELEMENTS = ("ext_grid", "gen", "sgen")
DISPATCH_BOUNDS = {"p_mw": ("min_p_mw", "max_p_mw", "MW"), "q_mvar": ("min_q_mvar", "max_q_mvar", "MVAr")}


@dataclass(frozen=True)
class IllustrativeLimits:
    """Study-only total ratings and voltage bands, keyed by pandapower element ID."""

    line_ka: Mapping[int, float] = field(default_factory=dict)
    trafo_mva: Mapping[int, float] = field(default_factory=dict)
    bus_voltage_pu: Mapping[int, tuple[float, float]] = field(default_factory=dict)


@dataclass(frozen=True)
class Violation:
    element: str
    index: int
    constraint: str
    value: float
    limit: float
    unit: str
    source: str


def _branch_limits(net: pandapowerNet, element: str, rating_column: str,
                   assumptions: Mapping[int, float]) -> pd.DataFrame:
    branches = net[element]
    limits = branches[rating_column] * branches.df * branches.parallel
    if "max_loading_percent" in branches:
        limits *= branches.max_loading_percent.fillna(100) / 100

    # case14's 9,900 MVA equivalents are conversion placeholders for all original branches.
    if net.name == "case14":
        limits[:] = np.nan
    limits = limits.where(np.isfinite(limits) & (limits > 0))
    table = pd.DataFrame({rating_column: limits, "source": np.where(limits.notna(), "case", "missing")})
    for index, rating in assumptions.items():
        if index not in branches.index or not isfinite(rating) or rating <= 0:
            raise ValueError(f"Invalid illustrative rating for {element} {index}: {rating}")
        table.loc[index, [rating_column, "source"]] = [rating, "illustrative"]
    return table.loc[branches.in_service].rename(columns={rating_column: "limit_ka" if element == "line" else "limit_mva"})


def resolve_limits(net: pandapowerNet, assumptions: IllustrativeLimits | None = None) -> dict[str, pd.DataFrame]:
    assumptions = assumptions if assumptions is not None else IllustrativeLimits()
    columns = ["min_vm_pu", "max_vm_pu"]
    voltage = net.bus.reindex(columns=columns).astype(float)
    voltage = voltage.where(np.isfinite(voltage) & (voltage > 0))
    inverted = voltage.min_vm_pu > voltage.max_vm_pu
    voltage.loc[inverted, columns] = np.nan
    voltage["source"] = voltage.notna().sum(axis=1).map({0: "missing", 1: "partial case", 2: "case"})
    for index, (lower, upper) in assumptions.bus_voltage_pu.items():
        if index not in net.bus.index or not isfinite(lower) or not isfinite(upper) or not 0 < lower <= upper:
            raise ValueError(f"Invalid illustrative voltage band for bus {index}: {(lower, upper)}")
        voltage.loc[index, [*columns, "source"]] = [lower, upper, "illustrative"]
    return {
        "bus": voltage.loc[net.bus.in_service],
        "line": _branch_limits(net, "line", "max_i_ka", assumptions.line_ka),
        "trafo": _branch_limits(net, "trafo", "sn_mva", assumptions.trafo_mva),
    }


def resolve_dispatch_limits(net: pandapowerNet, active_buses: pd.Index) -> dict[str, pd.DataFrame]:
    tables = {}
    columns = [column for lower, upper, _ in DISPATCH_BOUNDS.values() for column in (lower, upper)]
    for element in GENERATION_ELEMENTS:
        inputs = net[element]
        bounds = inputs.loc[inputs.in_service & inputs.bus.isin(active_buses)].reindex(columns=columns).astype(float)
        bounds = bounds.where(np.isfinite(bounds))
        for lower, upper, _ in DISPATCH_BOUNDS.values():
            bounds.loc[bounds[lower] > bounds[upper], [lower, upper]] = np.nan
        bounds["source"] = bounds.notna().sum(axis=1).map({0: "missing", 4: "case"}).fillna("partial case")
        if "limit_source" in inputs:
            bounds.loc[bounds.source.eq("case") & inputs.limit_source.eq("illustrative"), "source"] = "illustrative"
        tables[element] = bounds
    return tables


def assess_dispatch_limits(results: dict[str, pd.DataFrame]) -> tuple[Violation, ...]:
    violations = []
    for element in GENERATION_ELEMENTS:
        table = results[element]
        for power, (lower, upper, unit) in DISPATCH_BOUNDS.items():
            for bound, excess in ((lower, table[lower] - table[power]), (upper, table[power] - table[upper])):
                for index, row in table.loc[excess > DISPATCH_TOLERANCE].iterrows():
                    violations.append(Violation(element, index, bound, row[power], row[bound], unit, row.source))
    return tuple(violations)


def assess_limits(net: pandapowerNet, results: dict[str, pd.DataFrame]) -> tuple[Violation, ...]:
    """Calculate branch loadings and compare solved quantities with their joined limits."""
    voltage = results["bus"]
    violations = []
    for index, row in voltage.iterrows():
        if row.vm_pu < row.min_vm_pu - VOLTAGE_TOLERANCE_PU:
            violations.append(Violation("bus", index, "undervoltage", row.vm_pu, row.min_vm_pu, "p.u.", row.source))
        if row.vm_pu > row.max_vm_pu + VOLTAGE_TOLERANCE_PU:
            violations.append(Violation("bus", index, "overvoltage", row.vm_pu, row.max_vm_pu, "p.u.", row.source))

    lines, transformers = results["line"], results["trafo"]
    lines["loading_percent"] = 100 * lines[["i_from_ka", "i_to_ka"]].max(axis=1) / lines.limit_ka
    winding_current_mva = pd.concat([
        sqrt(3) * transformers.i_hv_ka * net.trafo.vn_hv_kv,
        sqrt(3) * transformers.i_lv_ka * net.trafo.vn_lv_kv,
    ], axis=1)
    transformers["loading_percent"] = 100 * winding_current_mva.max(axis=1) / transformers.limit_mva
    for element, table in (("line", lines), ("trafo", transformers)):
        for index, row in table.loc[table.loading_percent > 100 + LOADING_TOLERANCE_PERCENT].iterrows():
            violations.append(Violation(element, index, "overload", row.loading_percent, 100, "%", row.source))
    return tuple(violations)

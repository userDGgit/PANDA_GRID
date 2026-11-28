"""Run GridScope power flow, contingencies and connection studies from a terminal."""

import argparse
from math import isfinite
from pathlib import Path

import pandapower as pp

from .connection import connection_summary, run_connection_study
from .network import inventory, load_case14, load_portugal, load_portugal_demo, load_portugal_transmission
from .power_flow import run_power_flow
from .studies import (
    PORTUGAL_DEMO_SOLAR_MAX_MW, PORTUGAL_DEMO_SOLAR_OUTAGE, PORTUGAL_SOLAR_MAX_MW, PORTUGAL_SOLAR_OUTAGE,
    TRANSMISSION_SOLAR_MAX_MW, TRANSMISSION_SOLAR_OUTAGE, branch_label, branch_outages,
    contingency_table, run_n_minus_one, run_solar_screen, solar_summary,
)

INPUT_COLUMNS = {
    "bus": ["name", "vn_kv", "in_service", "min_vm_pu", "max_vm_pu"],
    "line": ["from_bus", "to_bus", "length_km", "r_ohm_per_km", "x_ohm_per_km", "c_nf_per_km", "in_service"],
    "trafo": ["hv_bus", "lv_bus", "vn_hv_kv", "vn_lv_kv", "sn_mva", "vk_percent", "vkr_percent", "tap_pos", "in_service"],
    "gen": ["bus", "p_mw", "vm_pu", "min_q_mvar", "max_q_mvar", "in_service"],
    "sgen": ["bus", "p_mw", "q_mvar", "in_service"],
    "ext_grid": ["bus", "vm_pu", "va_degree", "in_service"],
    "load": ["bus", "p_mw", "q_mvar", "scaling", "in_service"],
    "shunt": ["bus", "p_mw", "q_mvar", "step", "in_service"],
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=("portugal-tx", "portugal-14", "portugal", "ieee14"), default="portugal-tx",
                        help="Network to study (default: the meshed Portuguese transmission section).")
    parser.add_argument("--details", action="store_true", help="Show the input and electrical result tables.")
    parser.add_argument("--load-scale", type=float, default=1.0, help="Scale all fixed P and Q demands (default: 1).")
    study = parser.add_mutually_exclusive_group()
    study.add_argument("--n-1", action="store_true", dest="n_minus_one", help="Evaluate every single line and transformer outage.")
    study.add_argument("--solar-bus", type=int, metavar="BUS", help="Screen solar injection at this bus number.")
    study.add_argument("--connection-study", choices=("snapshot", "hourly"),
                       help="Evaluate the B122 request and mitigation on the complete ATTEST transmission case.")
    parser.add_argument("--csv", type=Path, metavar="PATH",
                        help="Export the connection summary, or the per-contingency register with --details.")
    parser.add_argument("--solar-outage", nargs=2, metavar=("TYPE", "ID"), help="An outage of type line or trafo and its pandapower ID.")
    parser.add_argument("--solar-demand-scales", nargs=2, type=float, metavar=("LOW", "HIGH"), default=(0.6, 1.0))
    parser.add_argument("--solar-max-mw", type=float)
    parser.add_argument("--solar-samples", type=int)
    args = parser.parse_args()
    if not isfinite(args.load_scale) or args.load_scale < 0:
        parser.error("--load-scale must be finite and non-negative")
    if args.csv and not args.connection_study:
        parser.error("--csv requires --connection-study")

    if args.connection_study:
        hours = range(24) if args.connection_study == "hourly" else None
        register = run_connection_study(hours=hours)
        table = register if args.details else connection_summary(register)
        print("ATTEST PT_Tx_2020 | B122 | Intact and five selected branch outages")
        print(table.to_string(index=False, na_rep="--", float_format=lambda value: f"{value:.3f}"))
        if args.csv:
            table.to_csv(args.csv, index=False)
        return 0

    if args.case == "portugal-tx":
        net = load_portugal_transmission()
        default_outage, default_max_mw = TRANSMISSION_SOLAR_OUTAGE, TRANSMISSION_SOLAR_MAX_MW
    elif args.case == "portugal-14":
        net = load_portugal_demo()
        default_outage, default_max_mw = PORTUGAL_DEMO_SOLAR_OUTAGE, PORTUGAL_DEMO_SOLAR_MAX_MW
    elif args.case == "portugal":
        net = load_portugal()
        default_outage, default_max_mw = PORTUGAL_SOLAR_OUTAGE, PORTUGAL_SOLAR_MAX_MW
    else:
        net = load_case14()
        default_outage, default_max_mw = ("trafo", 2), 120.0
    case_name = "IEEE 14-bus" if args.case == "ieee14" else f"Portugal ATTEST {net.name}"
    if args.solar_bus is not None:
        buses = net.bus.index[net.bus.name.astype(int).eq(args.solar_bus)]
        if buses.empty:
            parser.error(f"Unknown bus {args.solar_bus} in {case_name}")
        kind, index = args.solar_outage or default_outage
        max_mw = default_max_mw if args.solar_max_mw is None else args.solar_max_mw
        try:
            outage = (kind, int(index))
            if outage not in branch_outages(net):
                raise ValueError("Select an in-service branch outage. Use line or trafo and its pandapower ID.")
            default_samples = 17 if args.case == "portugal-tx" else 13
            samples = default_samples if args.solar_samples is None else args.solar_samples
            screens = run_solar_screen(net, buses[0], tuple(args.solar_demand_scales), outage, max_mw, samples)
        except ValueError as error:
            parser.error(str(error))
        print(f"{case_name} | Solar screen at B{args.solar_bus} | {branch_label(net, outage)} outage | Published setpoints")
        print(solar_summary(net, screens).to_string(index=False, na_rep="--"))
        print("The sweep checks voltage, loading and limit coverage at sampled injections.")
        return 0

    net.load.scaling *= args.load_scale
    if args.n_minus_one:
        contingency = run_n_minus_one(net)
        table = contingency_table(net, contingency)
        print(f"{case_name} | N-1 | {len(table)} single branch outages | Base case: {contingency.base.status} | Demand scale {args.load_scale:g}")
        columns = ["outage", "status", "assessment", "unsupplied_buses", "delta_losses_mw", "new_violation_count",
                   "existing_violation_count", "line_limit_coverage", "trafo_limit_coverage"]
        print(table[columns].to_string(index=False, na_rep="--", float_format=lambda value: f"{value:.2f}"))
        return 0
    result = run_power_flow(net)
    counts = ", ".join(f"{len(net[element])} {label}" for element, label in (
        ("bus", "buses"), ("line", "lines"), ("trafo", "transformers"),
        ("gen", "PV generators"), ("sgen", "fixed-PQ generators"), ("load", "loads"),
    ))
    print(f"GridScope | {case_name} | pandapower {pp.__version__} | Demand scale {args.load_scale:g}")
    print(counts)
    references = ", ".join(f"{net.bus.at[index, 'name']} (ID {index})" for index in result.topology.reference_buses)
    print(f"Reference buses {references or 'none'} | {result.status}")
    if result.summary is None:
        print(result.message)
        return 1

    summary = result.summary
    print(f"Demand {summary.demand_mw:.3f} MW / {summary.demand_mvar:.3f} MVAr")
    print(f"Generation {summary.generation_mw:.3f} MW / {summary.generation_mvar:.3f} MVAr")
    print(f"Branch losses {summary.branch_loss_mw:.3f} MW")
    print(f"Balance residual {summary.balance_mw:.3e} MW / {summary.balance_mvar:.3e} MVAr")
    print(f"Voltage range {summary.min_vm_pu:.5f} to {summary.max_vm_pu:.5f} p.u.")
    for element, limits in result.limits.items():
        unavailable = limits.source.isin(["missing", "partial case"]).sum()
        print(f"{element} limit coverage: {len(limits) - unavailable}/{len(limits)} in-service elements")
    print(f"Limit violations detected: {len(result.violations)}")
    for violation in result.violations:
        label = f"bus {net.bus.at[violation.index, 'name']}" if violation.element == "bus" else violation.element
        print(f"  {label} (ID {violation.index}) {violation.constraint}: "
              f"{violation.value:.5f} {violation.unit} vs {violation.limit:g} {violation.unit} [{violation.source}]")

    if args.details:
        print("\nInput equipment tables (indexed by pandapower ID)")
        print("Transformer sn_mva is the case's electrical conversion base; thermal limits are listed in the output tables.")
        equipment = inventory(net)
        for element, columns in INPUT_COLUMNS.items():
            if not equipment[element].empty:
                print(f"\n{element}\n{equipment[element][columns].to_string(na_rep='--')}")
        print("\nCalculated quantities and effective limits (indexed by pandapower ID)")
        for element, results in result.tables.items():
            if not results.empty:
                print(f"\n{element}\n{results.to_string(na_rep='--', float_format=lambda value: f'{value:.5f}')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

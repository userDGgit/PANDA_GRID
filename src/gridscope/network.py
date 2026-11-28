"""Network cases and pre-solve topology checks."""

import json
from dataclasses import dataclass
from importlib.resources import files
from math import hypot, pi, sqrt

import pandapower as pp
import pandas as pd
from pandapower.auxiliary import pandapowerNet
from pandapower.networks import case14
from pandapower.toolbox import select_subnet
from pandapower.topology import unsupplied_buses

COMPONENTS = ("bus", "line", "trafo", "gen", "ext_grid", "load", "shunt", "sgen", "switch")
PORTUGAL_CASE = "PT_Dx_05_2020"
PORTUGAL_DEMO_CASE = f"{PORTUGAL_CASE}_14"
PORTUGAL_DEMO_BUSES = (7, 9, 11, 12, 13, 14, 44, 68, 70, 71, 79, 81, 97, 98)
PORTUGAL_TRANSMISSION_CASE = "PT_Tx_2020_section"
PORTUGAL_TRANSMISSION_FULL_CASE = "PT_Tx_2020"


@dataclass(frozen=True)
class NetworkTopology:
    active_buses: tuple[int, ...]
    reference_buses: tuple[int, ...]
    unsupplied_buses: tuple[int, ...]


def load_case14() -> pandapowerNet:
    """Return a fresh copy of the packaged test system and its source data."""
    return case14()


def load_portugal() -> pandapowerNet:
    """Load the 2020 ATTEST rural distribution snapshot published by INESC TEC."""
    return _load_attest(PORTUGAL_CASE, "pt_dx_05_2020.json")


def load_portugal_transmission() -> pandapowerNet:
    """Load the meshed section of the Portuguese ATTEST transmission snapshot."""
    return _load_attest(PORTUGAL_TRANSMISSION_CASE, "pt_tx_2020_section.json")


def read_case_data(filename: str) -> dict:
    return json.loads(files("gridscope").joinpath("data", filename).read_text(encoding="utf-8"))


def load_portugal_transmission_full() -> pandapowerNet:
    """Load the complete ATTEST transmission snapshot with published generator IDs."""
    return _load_attest(PORTUGAL_TRANSMISSION_FULL_CASE, "pt_tx_2020_full.json")


def _load_attest(case_name: str, filename: str) -> pandapowerNet:
    data = read_case_data(filename)
    net = pp.create_empty_network(name=case_name, sn_mva=data["baseMVA"], f_hz=50)

    def create_elements(create, rows, *args):
        if rows:
            columns = pd.DataFrame(rows)
            if "index" in columns and columns["index"].isna().all():
                del columns["index"]
            create(net, *args, **{key: values.to_numpy() for key, values in columns.items()})

    buses = {int(row[0]): row for row in data["bus"]}
    bus_rows, loads, shunts = [], [], []
    for bus, (_, kind, p_mw, q_mvar, gs, bs, _, _, _, kv, zone, upper, lower) in buses.items():
        bus_rows.append(dict(vn_kv=kv, name=str(bus), index=bus, zone=str(zone), in_service=kind != 4,
                             min_vm_pu=lower, max_vm_pu=upper))
        if p_mw or q_mvar:
            loads.append(dict(buses=bus, p_mw=p_mw, q_mvar=q_mvar))
        if gs or bs:
            shunts.append(dict(buses=bus, p_mw=gs, q_mvar=-bs))
    create_elements(pp.create_buses, bus_rows, len(bus_rows))
    create_elements(pp.create_loads, loads)
    create_elements(pp.create_shunts, shunts)

    tags = data.get("gen_tags")
    generators = []
    for index, row in enumerate(data["gen"], 1):
        bus, p_mw, q_mvar, max_q, min_q, vm_pu, sn_mva, status, max_p, min_p = row
        bus = int(bus)
        identity = {"index": index, "technology": tags[index - 1]} if tags is not None else {}
        limits = dict(min_q_mvar=min_q, max_q_mvar=max_q, min_p_mw=min_p, max_p_mw=max_p)
        if buses[bus][1] == 3:
            pp.create_ext_grid(net, bus, vm_pu=vm_pu, va_degree=buses[bus][8], in_service=bool(status),
                               scheduled_p_mw=p_mw, **identity, **limits)
        elif buses[bus][1] == 2:
            generators.append(dict(buses=bus, p_mw=p_mw, vm_pu=vm_pu, sn_mva=sn_mva,
                                   in_service=bool(status), **identity, **limits))
        else:
            pp.create_sgen(net, bus, p_mw=p_mw, q_mvar=q_mvar, in_service=bool(status), **identity, **limits)
    create_elements(pp.create_gens, generators)

    branch_ids = data.get("branch_ids", [None] * len(data["branch"]))
    tap_settings = data.get("tap_settings", {})
    lines, transformers = [], []
    for index, row in zip(branch_ids, data["branch"], strict=True):
        a, b, r, x, charging, rate, _, _, ratio, shift, status, _, _, metres = row
        a, b = int(a), int(b)
        from_kv, to_kv = buses[a][9], buses[b][9]
        if ratio:
            hv, lv = (a, b) if from_kv >= to_kv else (b, a)
            tap = {}
            if setting := tap_settings.get(str(index)):
                step, position, minimum, maximum, neutral = setting
                # Reproduce the solved file's ratio, which has more precision than its step column.
                step_percent = 100 * ((ratio - 1) / (position - neutral) if position != neutral else step)
                tap = dict(tap_side="hv" if hv == a else "lv", tap_changer_type="Ratio",
                           tap_pos=position, tap_min=minimum, tap_max=maximum, tap_neutral=neutral,
                           tap_step_percent=step_percent)
            transformers.append(dict(
                hv_buses=hv, lv_buses=lv, sn_mva=rate, vn_hv_kv=buses[hv][9], vn_lv_kv=buses[lv][9],
                vk_percent=100 * rate / net.sn_mva * hypot(r, x), vkr_percent=100 * rate / net.sn_mva * r,
                pfe_kw=0, i0_percent=0, shift_degree=shift if hv == a else -shift, in_service=bool(status),
                index=index, **tap,
            ))
        else:
            length_km = metres / 1000
            base_impedance = from_kv**2 / net.sn_mva
            lines.append(dict(
                from_buses=a, to_buses=b, length_km=length_km,
                r_ohm_per_km=r * base_impedance / length_km, x_ohm_per_km=x * base_impedance / length_km,
                c_nf_per_km=charging * 1e9 / (2 * pi * net.f_hz * base_impedance * length_km),
                max_i_ka=rate / (sqrt(3) * from_kv), in_service=bool(status), index=index,
            ))
    create_elements(pp.create_lines_from_parameters, lines)
    create_elements(pp.create_transformers_from_parameters, transformers)
    return net


def load_portugal_demo() -> pandapowerNet:
    """Return the connected 14-bus ATTEST section, preserving source element IDs."""
    net = select_subnet(load_portugal(), PORTUGAL_DEMO_BUSES)
    net.name = PORTUGAL_DEMO_CASE
    return net


def inventory(net: pandapowerNet) -> dict[str, pd.DataFrame]:
    """Return parameter tables with pandapower element IDs and connection endpoints."""
    return {component: net[component].sort_index() for component in COMPONENTS}


def check_topology(net: pandapowerNet) -> NetworkTopology:
    active = set(net.bus.index[net.bus.in_service])
    references = set(net.ext_grid.loc[net.ext_grid.in_service, "bus"])
    references.update(net.gen.loc[net.gen.in_service & net.gen.slack, "bus"])
    references.intersection_update(active)
    unsupplied = unsupplied_buses(net, slacks=references, respect_switches=True) if references else active
    return NetworkTopology(tuple(sorted(active)), tuple(sorted(references)), tuple(sorted(unsupplied)))

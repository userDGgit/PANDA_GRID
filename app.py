"""Local GridScope frontend. Run with `python -m streamlit run app.py`."""

import json
from html import escape
from pathlib import Path

import pandas as pd
import streamlit as st

from gridscope.diagram import (
    GENERATOR, LINE, LOAD, OUTAGE, SHUNT, SOLAR, TRANSFORMER, UNSUPPLIED, VIOLATION,
    highlight_equipment, network_diagram, nominal_voltage_color, shunt_reactive_power,
)
from gridscope.explanations import ExplanationError, explain_scenario, explanation_context, openrouter_key
from gridscope.network import load_portugal_transmission
from gridscope.power_flow import FlowStatus, run_power_flow
from gridscope.studies import (
    BRANCH_TERMINALS, SOLAR_GENERATOR_TYPE, SOLAR_VOLTAGE_CAP_PU, TRANSMISSION_SOLAR_MAX_MW, TRANSMISSION_SOLAR_OUTAGE,
    N1Status, assess_n1_point, branch_connection, branch_label, branch_outages, contingency_table, limit_coverage,
    operating_case, run_n_minus_one, run_solar_screen, solar_summary, unsupplied_buses, violation_text,
)

STATUS_LABELS = {
    FlowStatus.CONVERGED: "Fluxo convergente",
    FlowStatus.MISSING_REFERENCE: "Referência em falta",
    FlowStatus.ISLANDED: "Ilha sem alimentação",
    FlowStatus.NON_CONVERGED: "Fluxo não convergente",
    FlowStatus.INVALID_RESULTS: "Resultados inválidos",
    FlowStatus.UNBALANCED: "Falha no balanço de potência",
}
EQUIPMENT = {"bus": "Barramento", "line": "Linha", "trafo": "Transformador"}
MODES = ("Fluxo AC", "Contingências N‑1", "Ligação solar")
CONNECTION_MODE = "Solar connection case"
CONNECTION_POINTS = ((1.0, 600), (0.6, 600), (1.0, 550), (1.0, 0))
DEFAULT_SOLAR_BUS = 122
REFERENCE_BUS = ("bus", 239)
ENV_PATH = Path(__file__).with_name(".env")
VIOLATION_LABELS = {"overvoltage": "Sobretensão", "undervoltage": "Subtensão", "overload": "Sobrecarga"}
N1_LABELS = {
    N1Status.PASSED: "Dentro dos limites", N1Status.VIOLATION: "Violação de limite",
    N1Status.ISLANDED: "Ilha sem alimentação", N1Status.UNVERIFIED: "Por verificar",
}
VOLTAGE_COLUMNS = {
    "vm_pu": "Tensão (p.u.)", "vm_kv": "Tensão (kV)", "va_degree": "Ângulo (°)",
    "p_mw": "P líquido (MW)", "q_mvar": "Q líquido (MVAr)",
    "min_vm_pu": "Limite mín. (p.u.)", "max_vm_pu": "Limite máx. (p.u.)",
}
BRANCH_COLUMNS = {
    "p_from_mw": "P envio (MW)", "q_from_mvar": "Q envio (MVAr)",
    "p_to_mw": "P receção (MW)", "q_to_mvar": "Q receção (MVAr)",
    "i_from_ka": "I envio (kA)", "i_to_ka": "I receção (kA)",
    "p_hv_mw": "P AT (MW)", "q_hv_mvar": "Q AT (MVAr)",
    "p_lv_mw": "P BT (MW)", "q_lv_mvar": "Q BT (MVAr)",
    "i_hv_ka": "I AT (kA)", "i_lv_ka": "I BT (kA)",
    "pl_mw": "Perdas P (MW)", "ql_mvar": "Absorção Q (MVAr)", "loading_percent": "Carregamento (%)",
}


def equipment_label(net, key):
    kind, index = key
    if kind == "bus":
        return f"Barramento {net.bus.at[index, 'name']}"
    return f"{EQUIPMENT[kind]} {branch_connection(net, key)}"


def violation_label(net, issue):
    label = equipment_label(net, (issue.element, issue.index))
    return f"{label} · {VIOLATION_LABELS[issue.constraint]} ({issue.value:.5g} / {issue.limit:g} {issue.unit})"


def select_from_diagram():
    points = st.session_state["topology"].selection.points
    if points and "customdata" in points[-1]:
        kind, index = points[-1]["customdata"]
        st.session_state["equipment"] = (kind, int(index))
        st.rerun("equipment_view")


def show_specs(rows):
    items = "".join(f"<dt>{escape(label)}</dt><dd>{escape(value)}</dd>" for label, value in rows)
    st.html(f'<dl class="spec-grid">{items}</dl>')


@st.fragment(key="equipment_view")
def show_inspector(net, result, base, outage):
    st.subheader("Inspeção", anchor=False)
    if result.summary is None:
        buses = result.topology.unsupplied_buses
        affected = unsupplied_buses(net, result) if len(buses) <= 8 else f"{len(buses)} barramentos sem alimentação"
        st.error(f"{STATUS_LABELS[result.status]} · {affected or result.message}")
    options = [(kind, index) for kind in EQUIPMENT for index in net[kind].index]
    kind, index = st.selectbox(
        "Elemento da rede", options, format_func=lambda key: equipment_label(net, key), key="equipment",
        label_visibility="collapsed", on_change=lambda: st.rerun(["equipment_view", "schematic"]),
    )
    item = net[kind].loc[index]
    if kind == "bus":
        references = net.ext_grid.loc[net.ext_grid.in_service & net.ext_grid.bus.eq(index)]
        generators = net.gen.loc[net.gen.in_service & net.gen.bus.eq(index)]
        loads = net.load.loc[net.load.in_service & net.load.bus.eq(index)]
        fixed = net.sgen.loc[net.sgen.in_service & net.sgen.bus.eq(index)]
        shunts = net.shunt.loc[net.shunt.in_service & net.shunt.bus.eq(index)]
        bus_type = "Referência" if not references.empty else "PV" if not generators.empty else "PQ"
        specs = [
            ("Tipo", bus_type), ("Tensão nominal", f"{item.vn_kv:g} kV"),
            ("Limites de tensão", f"{item.min_vm_pu:.2f}–{item.max_vm_pu:.2f} p.u."),
            ("Carga ativa", f"{(loads.p_mw * loads.scaling).sum():z.4f} MW"),
            ("Carga reativa", f"{(loads.q_mvar * loads.scaling).sum():z.4f} MVAr"),
        ]
        for title, rows in (("Solar programada", fixed.loc[fixed.type.eq(SOLAR_GENERATOR_TYPE)]),
                            ("Geração fixa programada", fixed.loc[~fixed.type.eq(SOLAR_GENERATOR_TYPE)])):
            if not rows.empty:
                specs.append((title, f"{(rows.p_mw * rows.scaling).sum():g} MW"))
        for source in references.itertuples():
            specs.extend([("Ajuste de tensão", f"{source.vm_pu:.4f} p.u."), ("Ângulo de referência", f"{source.va_degree:g}°")])
        if not generators.empty:
            specs.extend([("Geração programada", f"{(generators.p_mw * generators.scaling).sum():g} MW"),
                          ("Ajuste de tensão", f"{generators.vm_pu.iloc[0]:.4f} p.u.")])
        for shunt in shunts.itertuples():
            specs.append(("Shunt nominal", f"{shunt.q_mvar:g} MVAr"))
    elif kind == "line":
        specs = [
            ("Comprimento no modelo", f"{item.length_km:g} km"), ("Resistência", f"{item.r_ohm_per_km:g} Ω/km"),
            ("Reatância", f"{item.x_ohm_per_km:g} Ω/km"), ("Capacitância", f"{item.c_nf_per_km:g} nF/km"),
        ]
    else:
        specs = [("Tensão nominal AT", f"{item.vn_hv_kv:g} kV"), ("Tensão nominal BT", f"{item.vn_lv_kv:g} kV")]
        if pd.notna(item.tap_pos):
            specs.extend([("Posição da tomada", f"{item.tap_pos:g}"), ("Passo da tomada", f"{item.tap_step_percent:g}%")])
    if kind != "bus":
        column, unit = ("limit_ka", "kA") if kind == "line" else ("limit_mva", "MVA")
        limits = result.limits[kind]
        if index in limits.index:
            rating = limits.at[index, column]
        else:
            rating = item.max_i_ka if kind == "line" else item.sn_mva
        specs.append(("Limite térmico de verão", f"{rating:g} {unit}" if pd.notna(rating) else "Indisponível"))

    st.markdown("**Parâmetros e ligações**")
    show_specs(specs)
    if kind == "bus":
        links = []
        for branch, (first, second) in BRANCH_TERMINALS.items():
            connected = net[branch].in_service & (net[branch][first].eq(index) | net[branch][second].eq(index))
            links.extend(equipment_label(net, (branch, edge)) for edge in net[branch].index[connected]
                         if (branch, edge) != outage)
        st.caption(" · ".join(links) if links else "Nenhuma ligação em serviço.")
    if (kind, index) == outage:
        st.badge("Fora de serviço na contingência", color="orange")
        return
    if kind == "bus" and result and index in result.topology.unsupplied_buses:
        st.badge("Sem alimentação", color="violet")

    if result is None or result.summary is None or index not in result.tables[kind].index:
        return
    st.markdown("**Valores calculados**")
    solved = result.tables[kind].loc[index]
    if kind == "bus":
        show_specs([
            ("Tensão", f"{solved.vm_pu:.5f} p.u."), ("Tensão absoluta", f"{solved.vm_kv:.4g} kV"),
            ("Ângulo", f"{solved.va_degree:z.2f}°"), ("P líquido", f"{solved.p_mw:z.4f} MW"),
            ("Q líquido", f"{solved.q_mvar:z.4f} MVAr"),
        ])
    else:
        show_specs([
            (label, f"{solved[column]:z.3f}")
            for column, label in BRANCH_COLUMNS.items() if column in solved.index and pd.notna(solved[column])
        ])
    for issue in result.violations:
        if (kind, index) == (issue.element, issue.index):
            st.badge(VIOLATION_LABELS[issue.constraint], color="orange")

    if base and base.summary is not None and index in base.tables[kind].index:
        columns = {"bus": [("Tensão", "vm_pu", "p.u.")], "line": [("P envio", "p_from_mw", "MW")],
                   "trafo": [("P AT", "p_hv_mw", "MW")]}
        st.markdown("**Variação face à referência**")
        show_specs([(label, f"{solved[column] - base.tables[kind].at[index, column]:+z.4f} {unit}")
                    for label, column, unit in columns[kind]])



def scheduled_demand_mw(net):
    active = net.load.loc[net.load.in_service]
    return (active.p_mw * active.scaling).sum()


def show_study_status(demand_mw, result, base):
    summary = result.summary
    cards = st.columns(4)
    cards[0].metric("Carga programada", f"{demand_mw:.1f} MW", border=True)
    if summary is None:
        for column, label in zip(cards[1:], ("Perdas ativas nos ramos", "Tensão mín. / máx.", "Violações"), strict=True):
            column.metric(label, "—", border=True)
        return

    delta = f"{summary.branch_loss_mw - base.summary.branch_loss_mw:+z.2f} MW" if base and base.summary else None
    cards[1].metric("Perdas ativas nos ramos", f"{summary.branch_loss_mw:.2f} MW", delta, delta_color="inverse", border=True)
    cards[2].metric("Tensão mín. / máx. (p.u.)", f"{summary.min_vm_pu:.3f} / {summary.max_vm_pu:.3f}", border=True)
    cards[3].metric("Violações", len(result.violations), border=True)


@st.fragment
def show_results(net, result):
    details = st.expander("Resultados elétricos e validação", key="equipment_results", on_change="rerun")
    if not details.open:
        return
    summary = result.summary
    details.caption(f"Fluxo convergente · Carga {summary.demand_mw:.2f} MW / {summary.demand_mvar:.2f} MVAr · "
                    f"Geração líquida {summary.generation_mw:.2f} MW / {summary.generation_mvar:.2f} MVAr · "
                    f"Resíduo do balanço {summary.balance_mw:.2e} MW / {summary.balance_mvar:.2e} MVAr")
    tabs = details.tabs([f"Violações ({len(result.violations)})", "Barramentos", "Linhas", "Transformadores"])
    with tabs[0]:
        if result.violations:
            rows = [{
                "Elemento": equipment_label(net, (issue.element, issue.index)),
                "Restrição": VIOLATION_LABELS[issue.constraint], "Valor": round(issue.value, 5),
                "Limite": issue.limit, "Unidade": issue.unit,
            } for issue in result.violations]
            st.dataframe(pd.DataFrame(rows), hide_index=True)
        else:
            st.info("Sem violações nos limites disponíveis.")
    for tab, kind in zip(tabs[1:], EQUIPMENT, strict=True):
        labels = VOLTAGE_COLUMNS if kind == "bus" else BRANCH_COLUMNS
        table = result.tables[kind].rename(columns=labels)
        table = table[[column for column in labels.values() if column in table]].round(5)
        table.insert(0, "Elemento", [equipment_label(net, (kind, index)) for index in table.index])
        tab.dataframe(table, hide_index=True)


@st.fragment(key="schematic")
def show_schematic(net, result, outage, context, figures):
    heading = st.container(key="diagram_heading")
    title, flow, voltage = heading.columns([2.1, 1, 1], vertical_alignment="center")
    title.html(f'<div class="diagram-title"><h2>Diagrama unifilar</h2><p>{escape(context)}</p></div>')
    solved = result.summary is not None
    view = (flow.toggle("Setas de fluxo", value=True, key="show_flow_arrows", disabled=not solved),
            voltage.toggle("Tensões (p.u.)", key="show_bus_voltages", disabled=not solved))
    if view not in figures:
        figures[view] = network_diagram(net, result, view[0], outage, show_voltage=view[1])
    figure = figures[view]
    highlight_equipment(figure, st.session_state.get("equipment", REFERENCE_BUS))
    with st.container(key="diagram_viewport"):
        st.plotly_chart(
            figure, key="topology", theme=None, on_select=select_from_diagram,
            selection_mode="points", width="stretch", height="stretch",
            config={"displaylogo": False, "scrollZoom": False},
        )


def show_schematic_legend(net, result, outage, solar):
    items = [
        ("line", "─", LINE, "Linha"),
        ("transformer", "○○", TRANSFORMER, "Transformador"), ("generator", "R", GENERATOR, "Referência"),
        ("generator", "G", GENERATOR, "Gerador"), ("load", "▼", LOAD, "Carga"),
    ]
    reactive = shunt_reactive_power(net)
    if reactive.lt(0).any():
        items.append(("capacitor", "", SHUNT, "Condensador"))
    if reactive.gt(0).any():
        items.append(("reactor", "∿", SHUNT, "Reator"))
    if reactive.eq(0).any():
        items.append(("impedance", "▯", SHUNT, "Impedância shunt"))
    if solar:
        items.append(("inverter", "", SOLAR, "Inversor solar"))
    voltage = [("bar", "━", nominal_voltage_color(kv), f"{kv:g} kV")
               for kv in sorted(net.bus.vn_kv.unique(), reverse=True)]
    if result.violations:
        voltage.append(("bar", "━", VIOLATION, "Violação de limite"))
    if outage:
        voltage.append(("line", "┄", OUTAGE, "Ramo fora de serviço"))
    if result.topology.unsupplied_buses:
        voltage.append(("bar", "━", UNSUPPLIED, "Sem alimentação"))
    groups = []
    for label, entries in (("Equipamentos", items), ("Estado da rede", voltage)):
        spans = "".join(f'<span><b class="legend-{symbol}" style="color:{color}" aria-hidden="true">{mark}</b>{name}</span>'
                        for symbol, mark, color, name in entries)
        groups.append(f'<div class="network-legend" role="group" aria-label="{label}">{spans}</div>')
    st.html(f'<div class="network-legends">{"".join(groups)}</div>')
    coverage = [limit_coverage(result, kind) for kind in BRANCH_TERMINALS]
    caption = f"Limites térmicos disponíveis · {sum(known for known, _ in coverage)}/{sum(total for _, total in coverage)} ramos"
    if result.summary:
        caption += " · A espessura dos ramos acompanha a potência ativa."
    st.caption(caption)


@st.cache_data(show_spinner=False, max_entries=1)
def load_dashboard_case():
    return load_portugal_transmission()


@st.cache_data(show_spinner=False, max_entries=32)
def dashboard_point(scale, outage=None, solar=None):
    case = operating_case(load_dashboard_case(), scale, outage, solar)
    return case, run_power_flow(case)


@st.cache_data(show_spinner=False, max_entries=4)
def dashboard_contingencies(scale, solar=None):
    return run_n_minus_one(operating_case(load_dashboard_case(), scale, solar=solar))


@st.cache_data(show_spinner=False, max_entries=4)
def dashboard_solar(bus, scales, outage, ceiling, samples):
    return run_solar_screen(load_dashboard_case(), bus, scales, outage, ceiling, samples)


def focus_outage():
    outage = st.session_state.get("n1_outage")
    st.session_state["equipment"] = outage or REFERENCE_BUS


def focus_solar_bus():
    st.session_state["equipment"] = ("bus", st.session_state.get("solar_bus", DEFAULT_SOLAR_BUS))


def focus_mode():
    mode = st.session_state["study_mode"]
    if mode == MODES[2]:
        focus_solar_bus()
    elif mode == MODES[1]:
        focus_outage()


def show_ac_controls(net, mode):
    proportions = [1, 0.56, 2.1] if mode == MODES[0] else [1, 1.65, 1]
    columns = st.columns(proportions, gap="small", vertical_alignment="bottom")
    scale = columns[0].number_input(
        "Carga da rede (%)", min_value=0.0, value=100.0, step=5.0, key="demand_pct", persist_state="page",
        help="Escala as cargas ativa e reativa. A carga publicada para este recorte corresponde a 100%.",
    ) / 100
    if mode == MODES[0]:
        columns[1].button("Repor 100%", on_click=lambda: st.session_state.update(demand_pct=100.0), width="stretch")
        return scale, None

    outages = branch_outages(net)
    outage = columns[1].selectbox(
        "Cenário no unifilar", [None, *outages], key="n1_outage", on_change=focus_outage,
        placeholder="Rede intacta", persist_state="page",
        format_func=lambda item: equipment_label(net, item) if item else "Rede intacta",
    )
    compare = columns[2].button(f"Comparar as {len(outages)} saídas", type="primary", width="stretch")
    if compare:
        st.session_state["n1_run_scale"] = scale
    return scale, outage


def show_solar_controls(net, reference_demand_mw):
    first = st.columns([1.1, 1.15, 1, 1.1, 1.1, 1.15], gap="small", vertical_alignment="bottom")
    buses = net.bus.index[net.bus.in_service].tolist()
    bus = first[0].selectbox("Barramento de ligação", buses, index=buses.index(DEFAULT_SOLAR_BUS), key="solar_bus", persist_state="page",
                            format_func=lambda index: f"B{net.bus.at[index, 'name']}", on_change=focus_solar_bus)
    mw = first[1].number_input("Solar no unifilar (MW)", min_value=0.0, value=50.0, step=10.0,
                               key="solar_mw", persist_state="page")
    demand_mw = first[2].number_input("Carga da rede (MW)", min_value=0.0, step=10.0, format="%.1f",
                                      value=round(reference_demand_mw, 1), key="solar_demand_mw", persist_state="page",
                                      help="Consumo total da rede no cenário mostrado no unifilar.")
    topology = first[3].selectbox("Rede no unifilar", ["Intacta", "Em contingência"], key="solar_topology", persist_state="page")

    with first[4].popover("Opções solares", width="stretch"):
        outages = branch_outages(net)
        branch = st.selectbox("Ramo para a contingência solar", outages, index=outages.index(TRANSMISSION_SOLAR_OUTAGE),
                              format_func=lambda item: equipment_label(net, item), key="solar_branch",
                              persist_state="page",
                              on_change=lambda: st.session_state.update(solar_topology="Em contingência"))
        fields = st.columns(2)
        first_demand = fields[0].number_input("Consumo 1 (MW)", min_value=0.0, step=10.0, format="%.1f",
                                              value=round(0.6 * reference_demand_mw, 1), key="solar_demand_1", persist_state="page")
        second_demand = fields[1].number_input("Consumo 2 (MW)", min_value=0.0, step=10.0, format="%.1f",
                                               value=round(reference_demand_mw, 1), key="solar_demand_2", persist_state="page")
        ceiling = fields[0].number_input("Máximo a testar (MW)", min_value=1.0, value=TRANSMISSION_SOLAR_MAX_MW, step=50.0,
                                         key="solar_ceiling", persist_state="page")
        samples = fields[1].number_input("Pontos por cenário", min_value=2, max_value=51, value=17,
                                         key="solar_samples", persist_state="page")
        st.caption(f"Injeção a fator de potência unitário. Ajustes de tensão limitados a {SOLAR_VOLTAGE_CAP_PU:g} p.u. no estudo solar.")
        if first_demand >= second_demand:
            st.warning("Para comparar os quatro cenários, o consumo 1 deve ser inferior ao consumo 2.")
    scales = (first_demand / reference_demand_mw, second_demand / reference_demand_mw)
    config = (bus, scales, branch, ceiling, samples)
    compare = first[5].button("Comparar 4 cenários", type="primary", width="stretch",
                              disabled=first_demand >= second_demand)
    if compare:
        st.session_state["solar_run_config"] = config
    outage = branch if topology == "Em contingência" else None
    return demand_mw / reference_demand_mw, outage, (bus, mw), config


def sync_table_row(key, index):
    rows = [] if index is None else [index]
    if st.session_state.get(key, {}).get("selection", {}).get("rows", []) != rows:
        st.session_state[key] = {"selection": {"rows": rows}}


def choose_n1_row(branches):
    rows = st.session_state["n1_table"].selection.rows
    st.session_state["n1_outage"] = branches[rows[0]] if rows else None
    focus_outage()


def show_contingency_comparison(net, scale, outage):
    with st.spinner("A comparar as saídas de linhas e transformadores…"):
        study = dashboard_contingencies(scale)
    table = contingency_table(net, study)
    branches = list(study.outages)
    table["outage"] = [equipment_label(net, branch) for branch in branches]
    table["status"] = table["status"].map(STATUS_LABELS)
    counts = table["assessment"].value_counts()
    passed = counts.get(N1Status.PASSED, 0)
    islands = counts.get(N1Status.ISLANDED, 0)
    violations = counts.get(N1Status.VIOLATION, 0)
    unverified = counts.get(N1Status.UNVERIFIED, 0)
    table["assessment"] = table["assessment"].map(N1_LABELS)
    solved = sum(result.summary is not None for result in study.outages.values())
    st.subheader("Comparação de contingências", anchor=False)
    base_status = assess_n1_point(study.base)
    if islands or violations or base_status is N1Status.VIOLATION:
        st.badge("Critério N‑1 não satisfeito", color="red")
    elif unverified or base_status is not N1Status.PASSED:
        st.badge("Critério N‑1 por verificar", color="orange")
    else:
        st.badge("Critério N‑1 satisfeito", color="green")
    st.caption(f"{len(branches)} saídas · {solved} convergentes · {passed} dentro dos limites · "
               f"{islands} com ilha · {violations} com violações · {unverified} por verificar")
    st.caption(f"Caso base · {N1_LABELS[base_status]}. Seleciona uma linha da tabela para a ver no unifilar.")
    columns = {
        "outage": "Ramo retirado", "assessment": "Avaliação N‑1", "status": "Estado do fluxo",
        "new_violation_count": "Novas violações",
        "existing_violation_count": "Violações preexistentes",
        "unsupplied_buses": st.column_config.TextColumn("Sem alimentação", width="medium"),
        "delta_losses_mw": st.column_config.NumberColumn("Δ perdas (MW)", format="%.2f"),
        "bus_limit_coverage": "Limites de tensão", "line_limit_coverage": "Limites de linhas",
        "trafo_limit_coverage": "Limites de transformadores",
    }
    selected = branches.index(outage) if outage is not None else None
    sync_table_row("n1_table", selected)
    st.dataframe(table[list(columns)], column_config=columns, hide_index=True, selection_mode="single-row",
                 on_select=lambda: choose_n1_row(branches), key="n1_table")
    if selected is not None:
        row = table.iloc[selected]
        if pd.notna(row.new_violation_count):
            st.caption(f"{row.outage}: {row.new_violation_count} novas violações, "
                       f"{row.existing_violation_count} preexistentes neste cenário.")
    return table[["outage", "assessment", "unsupplied_buses", "delta_losses_mw", "new_violations", "existing_violations"]]


def choose_solar_row(demands):
    rows = st.session_state["solar_table"].selection.rows
    if rows:
        index = rows[0]
        st.session_state["solar_demand_mw"] = demands[index]
        st.session_state["solar_topology"] = "Em contingência" if index % 2 else "Intacta"


def show_solar_comparison(net, config, outage):
    with st.spinner("A amostrar a injeção solar nos quatro cenários…"):
        screens = dashboard_solar(*config)
    table = solar_summary(net, screens)
    demands = [st.session_state[key] for key in ("solar_demand_1", "solar_demand_2") for _ in range(2)]
    table["Demand"] = demands
    table["Network"] = [equipment_label(net, screen.outage) if screen.outage else "Intacta" for screen in screens]
    outcomes = []
    for screen in screens:
        last = screen.points[-1]
        if last.passes:
            outcomes.append("Máximo solicitado testado")
        elif last.result.violations:
            outcomes.append(" · ".join(violation_label(net, issue) for issue in last.result.violations))
        else:
            status = STATUS_LABELS[last.result.status]
            buses = unsupplied_buses(net, last.result)
            outcomes.append(f"{status} · {buses}" if buses else status)
    table["Constraint or outcome"] = outcomes
    st.subheader("Comparação solar", anchor=False)
    st.caption("Seleciona um cenário e usa um dos pontos calculados para o ver no unifilar.")
    current = next((index for index, screen in enumerate(screens)
                    if demands[index] == st.session_state["solar_demand_mw"] and screen.outage == outage), None)
    sync_table_row("solar_table", current)
    st.dataframe(
        table, hide_index=True, key="solar_table", on_select=lambda: choose_solar_row(demands),
        selection_mode="single-row",
        column_config={
            "Demand": st.column_config.NumberColumn("Carga da rede (MW)", format="%.1f"),
            "Network": "Rede", "Highest sampled pass (MW)": "Último ponto válido (MW)",
            "First failed or unresolved sample (MW)": "Primeiro ponto crítico (MW)",
            "Constraint or outcome": "Restrição ou estado",
        },
    )
    if current is not None:
        points = screens[current].points
        last = points[-1]
        good = next((point for point in reversed(points) if point.passes), None)
        left, right = st.columns(2)
        left.button("Ver último ponto válido", disabled=good is None,
                    on_click=lambda: st.session_state.update(solar_mw=good.mw), width="stretch")
        right.button("Ver primeiro ponto crítico", disabled=last.passes,
                     on_click=lambda: st.session_state.update(solar_mw=last.mw), width="stretch")
    st.caption("Cada varredura para no primeiro ponto crítico. Os intervalos entre amostras ficam por verificar.")
    return table


def show_connection_case(net):
    st.header("Can B122 host 600 MW of solar?", anchor=False)
    point_control, state_control = st.columns(2, gap="small")
    scale, mw = point_control.selectbox(
        "Operating point", CONNECTION_POINTS,
        format_func=lambda point: f"{point[1]} MW solar · {point[0]:.0%} demand",
    )
    branches = branch_outages(net)
    states = [None, TRANSMISSION_SOLAR_OUTAGE, *(branch for branch in branches if branch != TRANSMISSION_SOLAR_OUTAGE)]
    outage = state_control.selectbox(
        "Network state", states, index=1,
        format_func=lambda branch: f"{branch_label(net, branch)} open" if branch else "Intact network",
    )
    solar = (DEFAULT_SOLAR_BUS, mw)
    with st.spinner("Checking the intact network and all single outages…"):
        study = dashboard_contingencies(scale, solar)
    scenario = operating_case(net, scale, outage, solar)
    result = study.base if outage is None else study.outages[outage]
    table = contingency_table(net, study)
    counts = table["assessment"].value_counts()
    passed = counts.get(N1Status.PASSED, 0)
    violations = counts.get(N1Status.VIOLATION, 0)
    islands = counts.get(N1Status.ISLANDED, 0)
    intact = assess_n1_point(study.base)

    cards = st.columns(4, gap="small")
    cards[0].metric("Intact network", intact.value.capitalize(), border=True)
    cards[1].metric("Outages within limits", f"{passed} / {len(table)}", border=True)
    cards[2].metric("Outages with violations", int(violations), border=True)
    cards[3].metric("Outages with islands", int(islands), border=True)
    if intact in (N1Status.VIOLATION, N1Status.ISLANDED) or violations or islands:
        st.error("This operating point fails the modelled N‑1 screen.")
    elif intact is N1Status.PASSED and passed == len(table):
        st.success("This operating point passes the modelled N‑1 screen.")
    else:
        st.warning("The modelled N‑1 screen is incomplete.")

    diagram, evidence = st.columns([2.5, 1], gap="small")
    with diagram, st.container(border=True):
        st.subheader("Single-line diagram", anchor=False)
        figure = network_diagram(scenario, result, outage=outage, english=True)
        st.plotly_chart(figure, key="connection_topology", width="stretch", height=420, theme=None,
                        config={"displaylogo": False, "scrollZoom": False})
        st.caption("Arrows show active power. Dashed branches are open. Coral marks a limit violation "
                   "and violet marks a section without a reference.")
    with evidence, st.container(border=True):
        st.subheader("Selected state", anchor=False)
        st.write(f"**{branch_label(net, outage)} open**" if outage else "**Intact network**")
        st.caption(f"{scheduled_demand_mw(scenario):.1f} MW demand · {mw} MW solar at B122")
        for issue in result.violations:
            st.write(violation_text(net, issue))
        if result.topology.unsupplied_buses:
            st.write(f"Buses without a reference · {unsupplied_buses(net, result)}")
        elif result.summary is None:
            st.write(result.message)
        elif assess_n1_point(result) is N1Status.PASSED:
            st.write("Voltage and thermal limits checked. No violations detected.")
        elif not result.violations:
            st.write("Some voltage or thermal limits are unavailable.")
        st.markdown("**Before recommending a connection**")
        st.write("Compare the B239 boundary with the full ATTEST model and verify generator P/Q capability.")

    st.subheader("Contingency register", anchor=False)
    order = [N1Status.VIOLATION, N1Status.ISLANDED, N1Status.UNVERIFIED, N1Status.PASSED]
    table = table.sort_values("assessment", key=lambda column: column.map(order.index), kind="stable")
    columns = {
        "outage": "Opened branch", "assessment": "Assessment", "new_violations": "New violations",
        "existing_violations": "Violations also present in intact network",
        "unsupplied_buses": "Buses without a reference",
    }
    st.dataframe(table[list(columns)], column_config=columns, hide_index=True)
    register = table.assign(case=net.name, load_scale=scale, demand_mw=scheduled_demand_mw(scenario),
                            solar_bus=DEFAULT_SOLAR_BUS, solar_mw=mw, solar_q_mvar=0.0,
                            voltage_setpoint_cap_pu=SOLAR_VOLTAGE_CAP_PU, intact_assessment=intact.value)
    st.download_button("Download register (CSV)", register.to_csv(index=False), mime="text/csv",
                       file_name=f"gridscope-b122-{mw}mw-demand-{scale * 100:g}pct.csv", on_click="ignore")
    st.caption("ATTEST PT_Tx_2020 transmission section · published summer thermal ratings · unity power factor · "
               f"solar study voltage setpoints capped at {SOLAR_VOLTAGE_CAP_PU:g} p.u. · B239 is the sole reference")


def show_explanation(net, result, base, scenario_key, context, demand_mw, comparison, executed):
    mode, _, outage, solar, _ = scenario_key
    with st.container(key="scenario_interpretation", border=True):
        st.subheader("Revisão dos resultados por IA", anchor="interpretacao-tecnica")
        st.caption(mode)
        st.markdown(f"**{escape(context)}**")
        api_key = openrouter_key(ENV_PATH)
        if not api_key:
            st.info("Adiciona a tua chave em OPENROUTER_API_KEY no ficheiro .env para ativar a interpretação.")
        if executed and api_key:
            st.session_state.pop("scenario_explanation", None)
            comparison_data = None
            if comparison is not None:
                comparison_data = {
                    "tipo": "Contingências N‑1" if mode == MODES[1] else "Varredura solar",
                    "cenarios": json.loads(comparison.to_json(orient="records")),
                }
                if mode == MODES[1]:
                    comparison_data["contagem_por_avaliacao"] = comparison["assessment"].value_counts().to_dict()
            data = explanation_context(
                net, result, base, mode=mode, scenario=context, demand_mw=demand_mw,
                outage=outage, solar=solar, comparison=comparison_data,
            )
            with st.spinner("A interpretar os resultados…"):
                try:
                    answer, _ = explain_scenario(api_key, data)
                except ExplanationError as error:
                    st.error(str(error))
                else:
                    st.session_state["scenario_explanation"] = (scenario_key, answer)
        saved = st.session_state.get("scenario_explanation")
        if saved and saved[0] == scenario_key:
            st.markdown(saved[1])
        elif api_key and not executed:
            st.caption("Carrega em Executar cenário para rever os resultados calculados pelo GridScope.")


def main():
    st.set_page_config(page_title="GridScope · Rede portuguesa", layout="wide")
    st.html("""
        <style>
        div.block-container { max-width: 1520px; padding: .9rem clamp(1rem, 3vw, 3rem) 2rem; }
        div.block-container > [data-testid="stVerticalBlock"] { gap: .65rem; }
        .dashboard-brand { display: flex; flex-wrap: wrap; align-items: baseline; gap: .18rem .85rem; }
        .dashboard-brand h1 { font-size: 1.62rem; line-height: 1.12; margin: 0; padding: 0; }
        .dashboard-brand p { color: #B7C9DD; font-size: .82rem; margin: 0; }
        .st-key-dashboard_header > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] {
            display: grid; grid-template-columns: minmax(0, 1fr) auto auto; align-items: center;
        }
        .st-key-dashboard_header [data-testid="stColumn"] { width: auto; min-width: 0; }
        .st-key-scenario_interpretation { padding: 1rem 1.1rem 1.25rem; background: #101C2D; }
        .st-key-scenario_interpretation h3 { font-size: 1.25rem; padding: 0; }
        .st-key-scenario_interpretation [data-testid="stMarkdownContainer"] { overflow-wrap: anywhere; }
        .st-key-dashboard_controls { padding: .5rem .75rem; }
        /* The selector updates before the server replaces the controls. */
        .st-key-dashboard_controls > [data-testid="stLayoutWrapper"] { display: none; }
        :is(
            .block-container:has(.st-key-study_mode [role="radio"]:nth-child(2)[aria-checked="true"])
                .st-key-dashboard_controls > :has(> .st-key-mode_controls_0),
            .block-container:has(.st-key-study_mode [role="radio"]:nth-child(3)[aria-checked="true"])
                .st-key-dashboard_controls > :has(> .st-key-mode_controls_1),
            .block-container:has(.st-key-study_mode [role="radio"]:nth-child(4)[aria-checked="true"])
                .st-key-dashboard_controls > :has(> .st-key-mode_controls_2)
        ):has([data-testid="stButton"]) {
            display: flex;
        }
        .st-key-dashboard_schematic, .st-key-dashboard_inspector { padding: .65rem .75rem; gap: .55rem; }
        .st-key-dashboard_schematic [data-testid="stVerticalBlock"] { gap: .26rem; }
        .diagram-title h2, .st-key-dashboard_inspector h3 { font-size: 1.25rem; line-height: 1.2; margin: 0; padding: 0; }
        .diagram-title p { color: #B7C9DD; font-size: .79rem; line-height: 1.3; margin: .16rem 0 0; }
        .st-key-dashboard_schematic [data-testid="stCaptionContainer"] p { margin: 0; }
        .st-key-dashboard_schematic .st-key-diagram_viewport {
            --diagram-height: clamp(235px, calc(100dvh - 374px), 690px);
            flex: none; height: var(--diagram-height); min-height: 0;
        }
        .st-key-diagram_viewport > .st-key-topology {
            height: var(--diagram-height); min-height: 0;
        }
        .st-key-dashboard_metrics [data-testid="stMetric"] > div:first-child {
            display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center;
            column-gap: .45rem; padding: .56rem .78rem;
        }
        .st-key-dashboard_metrics [data-testid="stMetricLabel"] { grid-column: 1 / -1; }
        button[data-testid="stBaseButton-primary"] { color: #0B1423; font-weight: 650; }
        div[data-testid="stMetricValue"] { font-size: clamp(1.05rem, 2vw, 1.55rem); }
        div[data-testid="stCaptionContainer"] p { font-size: .875rem; }
        .st-key-dashboard_schematic [data-testid="stElementContainer"][data-stale="true"] { opacity: 1; }
        .network-legends { display: flex; flex-wrap: wrap; gap: .24rem 1.45rem; }
        .network-legend { display: flex; flex-wrap: wrap; gap: .24rem .62rem; font-size: .78rem; }
        .network-legend span { display: inline-flex; align-items: center; gap: .3rem; white-space: nowrap; }
        .network-legend b { min-width: .8rem; text-align: center; }
        .legend-transformer { letter-spacing: -.2em; padding-right: .2em; }
        .legend-generator { border: 1px solid currentColor; border-radius: 50%; font-size: .62rem; line-height: .72rem; }
        .legend-capacitor { height: .37rem; border-block: 1.5px solid currentColor; }
        .legend-reactor { transform: rotate(90deg); }
        .legend-inverter {
            height: .65rem; border: 1px solid currentColor;
            background: linear-gradient(to bottom right, transparent 45%, currentColor 48% 52%, transparent 55%);
        }
        .spec-grid {
            display: grid; grid-template-columns: 1.3fr 1fr; gap: .28rem .7rem;
            margin: 0; font-size: .86rem; line-height: 1.35;
        }
        .spec-grid dt { color: #B7C9DD; }
        .spec-grid dd { margin: 0; text-align: right; font-variant-numeric: tabular-nums; }
        @media (min-width: 1200px) {
            .st-key-scenario_interpretation {
                position: fixed; inset: 0 0 0 auto; z-index: 100;
                width: 380px; max-height: 100dvh;
                border-width: 0 0 0 1px; border-radius: 0;
                overflow: auto; overscroll-behavior: contain;
            }
            [data-testid="stMain"]:has(.st-key-scenario_interpretation) { padding-right: 380px; }
            .block-container { padding-inline: 1.35rem; }
            .dashboard-brand p { font-size: .75rem; }
            .st-key-dashboard_controls { min-height: 6.75rem; justify-content: center; }
            .st-key-dashboard_controls [data-testid="stHorizontalBlock"] {
                column-gap: .55rem;
            }
            .st-key-diagram_heading > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] {
                display: grid; grid-template-columns: minmax(0, 1fr) auto auto; align-items: center;
            }
            .st-key-diagram_heading [data-testid="stColumn"] {
                width: auto; min-width: 0;
            }
            .st-key-dashboard_schematic .st-key-diagram_viewport {
                --diagram-height: clamp(205px, calc(100dvh - 433px), 690px);
            }
        }
        @media (max-width: 720px) {
            .st-key-dashboard_schematic .st-key-diagram_viewport { --diagram-height: clamp(235px, 66vw, 420px); }
            .st-key-dashboard_header > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] {
                grid-template-columns: minmax(0, 1fr) auto; gap: .5rem;
            }
            .st-key-dashboard_header [data-testid="stColumn"] { width: 100%; min-width: 0; }
            .st-key-dashboard_header [data-testid="stColumn"]:nth-child(2) { grid-area: 2 / 1 / 3 / 3; }
            .st-key-dashboard_header [data-testid="stColumn"]:nth-child(3) { grid-area: 1 / 2; }
            :is(.st-key-dashboard_metrics, [class*="st-key-mode_controls_"], .st-key-diagram_heading)
            > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] {
                display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .5rem;
            }
            :is(.st-key-dashboard_metrics, [class*="st-key-mode_controls_"], .st-key-diagram_heading)
            > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
                width: 100%; min-width: 0;
            }
            .st-key-diagram_heading [data-testid="stColumn"]:first-child { grid-column: 1 / -1; }
            .st-key-dashboard_controls [data-testid="stColumn"]:not(:has([data-testid="stElementContainer"])) { display: none; }
        }
        </style>
    """)
    net = load_dashboard_case()
    reference_demand_mw = scheduled_demand_mw(net)
    with st.container(key="dashboard_header"):
        brand, navigation, actions = st.columns([1.8, 1, 0.31], gap="small", vertical_alignment="center")
        mode = navigation.segmented_control(
            "Study", (CONNECTION_MODE, *MODES), default=CONNECTION_MODE, required=True, key="study_mode",
            on_change=focus_mode, label_visibility="collapsed",
        )
        subtitle = ("Portuguese transmission network · ATTEST 2020" if mode == CONNECTION_MODE else
                    f"Recorte da rede portuguesa de transporte · ATTEST 2020 · {len(net.bus)} barramentos · "
                    f"{len(net.line)} linhas · {len(net.trafo)} transformadores")
        brand.html(f'<header class="dashboard-brand"><h1>GridScope</h1><p>{subtitle}</p></header>')
        if mode != CONNECTION_MODE:
            run_scenario = actions.button("Executar cenário", type="primary", icon=":material/play_arrow:",
                                          key="run_scenario", width="stretch")
    if mode == CONNECTION_MODE:
        show_connection_case(net)
        return
    if "equipment" not in st.session_state:
        st.session_state["equipment"] = REFERENCE_BUS
    with st.container(key="dashboard_controls", border=True):
        control_panels = [st.container(key=f"mode_controls_{index}") for index in range(len(MODES))]
    with control_panels[MODES.index(mode)]:
        if mode == MODES[2]:
            scale, outage, solar, solar_config = show_solar_controls(net, reference_demand_mw)
        else:
            scale, outage = show_ac_controls(net, mode)
            solar = None

    scenario, result = dashboard_point(scale, outage, solar)
    demand_mw = scheduled_demand_mw(scenario)
    base = None
    context = f"Carga {demand_mw:.1f} MW · " if solar else f"Carga {scale:.0%} · "
    context += f"{equipment_label(net, outage)} fora de serviço" if outage else "Rede intacta"
    if solar:
        bus, mw = solar
        context += f" · Solar B{net.bus.at[bus, 'name']} · {mw:g} MW"
        if mw != 0:
            base = dashboard_point(scale, outage, (bus, 0.0))[1]
            context += " · Δ face a 0 MW solares"
    elif outage:
        base = dashboard_point(scale)[1]
        context += " · Δ face à rede intacta"
    elif scale != 1:
        base = dashboard_point(1.0)[1]
        context += " · Δ face a 100% de carga"
    if result.summary is None:
        context += f" · {STATUS_LABELS[result.status]}"

    with st.container(key="dashboard_metrics"):
        show_study_status(demand_mw, result, base)
    topology, inspector = st.columns([3.05, 1.05], gap="small")
    with topology, st.container(key="dashboard_schematic", border=True):
        show_schematic(scenario, result, outage, context, figures={})
        show_schematic_legend(scenario, result, outage, solar)
    with inspector, st.container(key="dashboard_inspector", border=True):
        show_inspector(scenario, result, base, outage)
    comparison = comparison_key = None
    if mode == MODES[1] and st.session_state.get("n1_run_scale") == scale:
        comparison = show_contingency_comparison(net, scale, outage)
        comparison_key = scale
    if mode == MODES[2] and st.session_state.get("solar_run_config") == solar_config:
        comparison = show_solar_comparison(net, solar_config, outage)
        comparison_key = solar_config
    if result.summary:
        show_results(scenario, result)
    scenario_key = (mode, scale, outage, solar, comparison_key)
    show_explanation(scenario, result, base, scenario_key, context, demand_mw, comparison, run_scenario)


main()

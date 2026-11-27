"""Local GridScope frontend. Run with `python -m streamlit run app.py`."""

import logging
from html import escape

import pandas as pd
import streamlit as st

from gridscope.calculations import (
    show_contingency_calculations, show_difference, show_equipment_calculations, show_scenario_calculations,
    show_solar_calculations,
)
from gridscope.diagram import (
    GENERATOR, LINE, LOAD, OUTAGE, SHUNT, SOLAR, TRANSFORMER, UNSUPPLIED, VIOLATION,
    highlight_equipment, network_diagram, nominal_voltage_color, shunt_reactive_power,
)
from gridscope.network import load_portugal_transmission
from gridscope.power_flow import FlowStatus, run_power_flow
from gridscope.studies import (
    BRANCH_TERMINALS, SOLAR_GENERATOR_TYPE, SOLAR_VOLTAGE_CAP_PU, TRANSMISSION_SOLAR_MAX_MW, TRANSMISSION_SOLAR_OUTAGE,
    N1Status, assess_n1_point, branch_connection, branch_outages, contingency_table, limit_coverage,
    operating_case, run_n_minus_one, run_solar_screen, unsupplied_buses,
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
DEFAULT_SOLAR_BUS = 122
DEFAULT_SOLAR_MW = 600.0
REFERENCE_BUS = ("bus", 239)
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
EQUIPMENT_DELTA = {"bus": ("Tensão", "vm_pu", "p.u."), "line": ("P envio", "p_from_mw", "MW"),
                   "trafo": ("P AT", "p_hv_mw", "MW")}
diagram_size_probe = st.components.v2.component(
    "gridscope.diagram_size",
    isolate_styles=False,
    js="""
        export default function ({parentElement, data, setStateValue}) {
            const viewport = parentElement.closest('.st-key-diagram_viewport');
            if (!viewport) return;
            let timer;
            let previous = data;
            const observer = new ResizeObserver(([entry]) => {
                const {width, height} = entry.contentRect;
                const size = [Math.round(width), Math.round(height)];
                clearTimeout(timer);
                if (!size[0] || !size[1] || (size[0] === previous?.[0] && size[1] === previous?.[1])) return;
                timer = setTimeout(() => {
                    previous = size;
                    setStateValue('size', size);
                }, 120);
            });
            observer.observe(viewport);
            return () => { clearTimeout(timer); observer.disconnect(); };
        }
    """,
)


def equipment_label(net, key, *, compact=False):
    kind, index = key
    if kind == "bus":
        return f"Barramento {net.bus.at[index, 'name']}"
    name = "Trafo" if compact and kind == "trafo" else EQUIPMENT[kind]
    return f"{name} {branch_connection(net, key)}"


def violation_label(net, issue):
    label = equipment_label(net, (issue.element, issue.index))
    return (f"{label} · {VIOLATION_LABELS[issue.constraint]} "
            f"({issue.value:.7g} {issue.unit} · limite {issue.limit:g} {issue.unit})")


def select_from_diagram():
    points = st.session_state["topology"].selection.points
    if points and "customdata" in points[-1]:
        kind, index = points[-1]["customdata"]
        st.session_state["equipment"] = (kind, int(index))
        st.rerun(["equipment_view", "analysis_view"])


def show_specs(rows):
    items = "".join(f"<dt>{escape(label)}</dt><dd>{escape(value)}</dd>" for label, value in rows)
    st.html(f'<dl class="spec-grid">{items}</dl>')


@st.fragment(key="equipment_view")
def show_inspector(net, result, base, outage):
    st.header("Equipamento", anchor="valores")
    st.caption("Seleciona no unifilar ou na lista.")
    options = [(kind, index) for kind in EQUIPMENT for index in net[kind].index]
    kind, index = st.selectbox(
        "Elemento da rede", options, format_func=lambda key: equipment_label(net, key), key="equipment",
        label_visibility="collapsed", on_change=lambda: st.rerun(["equipment_view", "schematic", "analysis_view"]),
    )
    with st.container(key="equipment_values"):
        if result.summary is None:
            buses = result.topology.unsupplied_buses
            affected = unsupplied_buses(net, result) if len(buses) <= 8 else f"{len(buses)} barramentos sem alimentação"
            st.error(f"{STATUS_LABELS[result.status]} · {affected or result.message}")
        show_equipment_values(net, result, base, outage, kind, index)


@st.fragment(key="analysis_view")
def show_analysis(tab, net, result, base, outage, scale, reference_demand, demand, *, compare_n1, solar):
    if tab == "Cálculos":
        kind, index = st.session_state["equipment"]
        st.caption(equipment_label(net, (kind, index)))
        show_equipment_calculations(net, result, kind, index)
        if comparison := equipment_difference(result, base, kind, index):
            with st.expander("Variação face à referência"):
                show_difference(*comparison)
    elif tab == "Cenário":
        show_scenario_calculations(net, result, base, scale, reference_demand, demand)
        if compare_n1:
            show_contingency_calculations(dashboard_contingencies(scale, solar), outage, N1_LABELS)


def equipment_difference(result, base, kind, index):
    if result.summary and base and base.summary and index in result.tables[kind].index and index in base.tables[kind].index:
        label, column, unit = EQUIPMENT_DELTA[kind]
        return label, result.tables[kind].at[index, column], base.tables[kind].at[index, column], unit
    return None


def show_equipment_values(net, result, base, outage, kind, index):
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

    with st.expander("Parâmetros e ligações", expanded=result.summary is None or (kind, index) == outage):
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

    if comparison := equipment_difference(result, base, kind, index):
        label, current, reference, unit = comparison
        st.markdown("**Variação face à referência**")
        show_specs([(label, f"{current - reference:+z.4f} {unit}")])


def scheduled_demand_mw(net):
    active = net.load.loc[net.load.in_service]
    return (active.p_mw * active.scaling).sum()


def show_study_status(net, demand_mw, result, base):
    summary = result.summary
    cards = st.columns(4, gap=None)
    with cards[0], st.container(key="study_status"):
        if summary is None:
            st.metric("Limites por verificar", "Sem resultado AC", help=STATUS_LABELS[result.status])
        elif result.violations:
            count = len(result.violations)
            label = "violação" if count == 1 else "violações"
            with st.popover(f"Limites do cenário **{count} {label}**", type="tertiary",
                            width="stretch", key="violation_card"):
                st.markdown("**Violações do cenário**")
                st.markdown("\n".join(f"- {violation_label(net, issue)}" for issue in result.violations), width=420)
        else:
            st.metric("Limites do cenário", "0 violações", help="Inclui os limites disponíveis para este cenário.")

    cards[1].metric("Carga programada", f"{demand_mw:.1f} MW")
    if summary is None:
        cards[2].metric("Perdas ativas nos ramos", "—")
        cards[3].metric("Tensão mín./máx. (p.u.)", "—")
        return

    delta = f"{summary.branch_loss_mw - base.summary.branch_loss_mw:+z.2f} MW" if base and base.summary else None
    cards[2].metric("Perdas ativas nos ramos", f"{summary.branch_loss_mw:.2f} MW", delta, delta_color="inverse")
    with cards[3].popover(f"Tensão mín./máx. (p.u.) **{summary.min_vm_pu:.3f} / {summary.max_vm_pu:.3f}**",
                          type="tertiary", width="stretch", key="voltage_card"):
        buses = result.tables["bus"]
        for label, value in (("Tensão mínima", summary.min_vm_pu), ("Tensão máxima", summary.max_vm_pu)):
            rows = [f"- {equipment_label(net, ('bus', row.Index))} · **{row.vm_pu:.5f} p.u.** · {row.vm_kv:.2f} kV"
                    for row in buses.loc[buses.vm_pu.eq(value)].itertuples()]
            st.markdown(f"**{label}**\n\n" + "\n".join(rows), width=320)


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
def show_schematic(net, result, outage, context, point, *, has_results):
    heading = st.container(key="diagram_heading")
    title, flow, voltage = heading.columns([2.1, 1, 1], vertical_alignment="center")
    results_link = '<a href="#resultados">Resultados ↓</a>' if has_results else ""
    title.html('<div class="diagram-heading"><h2 class="diagram-title">Diagrama unifilar</h2>'
               '<nav aria-label="Painéis do estudo"><a class="panel-link" href="#valores">Valores ↓</a>'
               f'<a class="panel-link" href="#analise">Análise ↓</a>{results_link}</nav></div>')
    solved = result.summary is not None
    show_flow = flow.toggle("Setas de fluxo", value=True, key="show_flow_arrows", disabled=not solved)
    show_voltage = voltage.toggle("Tensões (p.u.)", value=True, key="show_bus_voltages", disabled=not solved)
    heading.html(f'<p class="diagram-context">{escape(context)}</p>')
    with st.container(key="diagram_viewport"):
        measured = diagram_size_probe(key="diagram_size", data=st.session_state.get("diagram_size", {}).get("size"),
                                      width=1, height=1, on_size_change=lambda: None).get("size")
        viewport = tuple(measured) if isinstance(measured, list) and len(measured) == 2 and all(
            type(value) is int and value > 0 for value in measured
        ) else None
        figures = st.session_state.setdefault("diagram_figures", {})
        view = (point, show_flow, show_voltage, viewport)
        if view not in figures:
            if len(figures) >= 8:
                figures.pop(next(iter(figures)))
            figures[view] = network_diagram(net, result, show_flow, outage, show_voltage=show_voltage, viewport=viewport)
        figure = figures[view]
        highlight_equipment(figure, st.session_state.get("equipment", REFERENCE_BUS))
        st.plotly_chart(
            figure, key="topology", theme=None, on_select=select_from_diagram,
            selection_mode="points", width="stretch", height=viewport[1] if viewport else "stretch",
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
    if any(issue.constraint == "overload" for issue in result.violations):
        voltage.append(("violation", "%", VIOLATION, "Sobrecarga térmica"))
    if any(issue.element == "bus" for issue in result.violations):
        voltage.append(("violation", "↑/↓", VIOLATION, "Tensão fora dos limites (p.u.)"))
    if outage:
        voltage.append(("line", "┄", OUTAGE, "Ramo fora de serviço"))
    if result.topology.unsupplied_buses:
        voltage.append(("bar", "━", UNSUPPLIED, "Sem alimentação"))
    groups = []
    for label, entries in (("Tensão e estado da rede", voltage), ("Equipamentos", items)):
        spans = "".join(f'<span><b class="legend-{symbol}" style="color:{color}" aria-hidden="true">{mark}</b>{name}</span>'
                        for symbol, mark, color, name in entries)
        groups.append(f'<div class="network-legend" role="group" aria-label="{label}">{spans}</div>')
    with st.container(key="diagram_legend"):
        timeline = st.container(key="solar_timeline")
        st.html(f'<div class="network-legends">{"".join(groups)}</div>')
    coverage = [limit_coverage(result, kind) for kind in BRANCH_TERMINALS]
    caption = f"Limites térmicos disponíveis · {sum(known for known, _ in coverage)}/{sum(total for _, total in coverage)} ramos"
    if result.summary:
        caption += " · A espessura dos ramos acompanha a potência ativa."
    st.html(f'<p class="diagram-footer">{escape(caption)}</p>')
    return timeline


@st.cache_data(show_spinner=False, max_entries=1)
def load_dashboard_case():
    return load_portugal_transmission()


@st.cache_data(show_spinner=False, max_entries=32)
def dashboard_point(scale, outage=None, solar=None):
    case = operating_case(load_dashboard_case(), scale, outage, solar)
    return case, run_power_flow(case, capture_phasors=True)


@st.cache_data(show_spinner=False, max_entries=4)
def dashboard_contingencies(scale, solar=None):
    return run_n_minus_one(operating_case(load_dashboard_case(), scale, solar=solar))


@st.cache_data(show_spinner=False, max_entries=4)
def dashboard_solar(bus, scales, outage, ceiling, samples):
    screens = run_solar_screen(load_dashboard_case(), bus, scales, outage, ceiling, samples, capture_phasors=True)
    results = {(screen.demand_scale, screen.outage, point.mw): point.result
               for screen in screens for point in screen.points}
    return screens, results


def solar_study(config, scale, outage, mw):
    new_study = st.session_state.get("solar_study_config") != config
    if new_study:
        with st.spinner("A testar a injeção solar nos quatro cenários…"):
            st.session_state["solar_study"] = dashboard_solar(*config)
        st.session_state["solar_study_config"] = config
    screens, results = st.session_state["solar_study"]
    if (new_study or (scale, outage, mw) not in results) and st.session_state.get("solar_preview_key") != (config, mw):
        bus = config[0]
        previews = results.copy()
        # A selected power can fall between samples or beyond an earlier stop.
        for screen in screens:
            key = (screen.demand_scale, screen.outage, mw)
            if key not in previews:
                previews[key] = dashboard_point(screen.demand_scale, screen.outage, (bus, mw))[1]
        if mw == 0 and (1.0, None, 0.0) not in results:
            previews[1.0, None, 0.0] = dashboard_point(1.0, solar=(bus, 0.0))[1]
        st.session_state["solar_previews"] = previews
        st.session_state["solar_preview_key"] = (config, mw)
    return screens


def operating_point(net, scale, outage, solar, samples):
    if solar is not None:
        result = samples.get((scale, outage, solar[1]))
        if result is not None:
            return operating_case(net, scale, outage, solar), result
    return dashboard_point(scale, outage, solar)


def focus_outage():
    outage = st.session_state["outage"]
    if outage is None and st.session_state["solar_enabled"]:
        focus_solar_bus()
    else:
        st.session_state["equipment"] = outage or REFERENCE_BUS


def focus_solar_bus():
    st.session_state["equipment"] = ("bus", st.session_state.get("solar_bus", DEFAULT_SOLAR_BUS))


def show_scenario_controls(net, reference_demand_mw):
    st.session_state.setdefault("demand_mw", reference_demand_mw)
    st.session_state.setdefault("solar_mw", DEFAULT_SOLAR_MW)
    st.session_state.setdefault("outage", TRANSMISSION_SOLAR_OUTAGE)
    load, topology, injection, connection, power, n1, sweep = st.columns(
        [1.15, 1.65, 1, 1.03, 1.2, .95, 1.06], gap="small", vertical_alignment="bottom",
    )
    outages = branch_outages(net)
    buses = net.bus.index[net.bus.in_service].tolist()
    demand_mw = load.number_input(
        "Carga da rede (MW)", min_value=0.0, step=10.0, format="%.1f", key="demand_mw", persist_state="page", required=True,
        help=f"Escala as cargas ativa e reativa. A carga de referência é {reference_demand_mw:.1f} MW.",
    )
    outage = topology.selectbox(
        "Rede no unifilar", [None, *outages], key="outage", on_change=focus_outage, persist_state="page",
        format_func=lambda item: equipment_label(net, item, compact=True) if item else "Rede intacta",
    )
    solar_enabled = injection.toggle(
        "Injeção solar", value=True, key="solar_enabled", persist_state="page",
        help=f"Aplica a injeção e o limite de {SOLAR_VOLTAGE_CAP_PU:g} p.u. aos ajustes de tensão.",
    )
    bus = connection.selectbox(
        "Barramento solar", buses, index=buses.index(DEFAULT_SOLAR_BUS), key="solar_bus", persist_state="page",
        format_func=lambda index: f"B{net.bus.at[index, 'name']}", on_change=focus_solar_bus, disabled=not solar_enabled,
    )
    mw = power.number_input("Potência solar (MW)", min_value=0.0, step=10.0, key="solar_mw",
                            persist_state="page", disabled=not solar_enabled, required=True)
    scale = demand_mw / reference_demand_mw
    solar = (bus, mw) if solar_enabled else None
    if n1.button("Avaliar N‑1", type="primary", width="stretch",
                 help=f"Testa as {len(outages)} saídas, uma de cada vez, com a carga e a injeção selecionadas."):
        st.session_state["n1_run_point"] = (scale, solar)
    compare_n1 = st.session_state.get("n1_run_point") == (scale, solar)

    # Recreate the popover after the run starts so it leaves the comparison visible.
    options_revision = st.session_state.get("solar_options_revision", 0)
    with sweep.popover("Varredura solar", width="stretch", disabled=not solar_enabled, key=f"solar_options_{options_revision}"):
        branch = st.selectbox("Ramo para a varredura solar", outages, index=outages.index(TRANSMISSION_SOLAR_OUTAGE),
                              format_func=lambda item: equipment_label(net, item), key="solar_branch",
                              persist_state="page")
        fields = st.columns(2)
        first_demand = fields[0].number_input("Consumo 1 (MW)", min_value=0.0, step=10.0, format="%.1f",
                                              value=0.6 * reference_demand_mw, key="solar_demand_1", persist_state="page", required=True)
        second_demand = fields[1].number_input("Consumo 2 (MW)", min_value=0.0, step=10.0, format="%.1f",
                                               value=reference_demand_mw, key="solar_demand_2", persist_state="page", required=True)
        ceiling = fields[0].number_input("Máximo a testar (MW)", min_value=1.0, value=TRANSMISSION_SOLAR_MAX_MW, step=50.0,
                                         key="solar_ceiling", persist_state="page", required=True)
        samples = fields[1].number_input("Pontos por cenário", min_value=2, max_value=51, value=17,
                                         key="solar_samples", persist_state="page", required=True)
        st.caption(f"Injeção a fator de potência unitário. Ajustes de tensão limitados a {SOLAR_VOLTAGE_CAP_PU:g} p.u. no estudo solar.")
        if first_demand >= second_demand:
            st.warning("Para comparar os quatro cenários, o consumo 1 deve ser inferior ao consumo 2.")
        scales = (first_demand / reference_demand_mw, second_demand / reference_demand_mw)
        config = (bus, scales, branch, ceiling, samples)
        can_compare = solar_enabled and first_demand < second_demand
        if st.button("Comparar 4 cenários", type="primary", width="stretch", disabled=not can_compare,
                     on_click=lambda: st.session_state.update(solar_options_revision=options_revision + 1)) and can_compare:
            st.session_state.update(solar_run_config=config, analysis_tab="Solar")
    solar_sweep = config if solar_enabled and st.session_state.get("solar_run_config") == config else None
    return scale, outage, solar, compare_n1, solar_sweep


def sync_table_row(key, index):
    rows = [] if index is None else [index]
    if st.session_state.get(key, {}).get("selection", {}).get("rows", []) != rows:
        st.session_state[key] = {"selection": {"rows": rows}}


def choose_n1_row(branches):
    rows = st.session_state["n1_table"].selection.rows
    st.session_state["outage"] = branches[rows[0]] if rows else None
    focus_outage()


def show_contingency_comparison(net, scale, outage, solar=None):
    with st.spinner("A comparar as saídas de linhas e transformadores…"):
        study = dashboard_contingencies(scale, solar)
    table = contingency_table(net, study)
    branches = list(study.outages)
    base_status = assess_n1_point(study.base)
    if solar is not None:
        order = (N1Status.VIOLATION, N1Status.ISLANDED, N1Status.UNVERIFIED, N1Status.PASSED)
        table = table.sort_values("assessment", key=lambda column: column.map(order.index), kind="stable")
        branches = [branches[index] for index in table.index]
        bus, mw = solar
        bus_number = net.bus.at[bus, "name"]
        register = table.assign(
            case=net.name, load_scale=scale, demand_mw=scheduled_demand_mw(net) * scale,
            solar_bus=bus_number, solar_mw=mw, solar_q_mvar=0.0,
            voltage_setpoint_cap_pu=SOLAR_VOLTAGE_CAP_PU, intact_assessment=base_status.value,
        )
    table["outage"] = [equipment_label(net, branch) for branch in branches]
    table["status"] = table["status"].map(STATUS_LABELS)
    counts = table["assessment"].value_counts()
    passed = counts.get(N1Status.PASSED, 0)
    islands = counts.get(N1Status.ISLANDED, 0)
    violations = counts.get(N1Status.VIOLATION, 0)
    unverified = counts.get(N1Status.UNVERIFIED, 0)
    table["assessment"] = table["assessment"].map(N1_LABELS)
    solved = sum(result.summary is not None for result in study.outages.values())
    st.subheader("Contingências do ponto solar" if solar is not None else "Comparação de contingências", anchor=False)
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
    if solar is not None:
        columns = {
            "outage": "Ramo retirado", "assessment": "Avaliação N‑1",
            "new_violations": st.column_config.TextColumn("Novas violações", width="large"),
            "existing_violations": "Violações preexistentes",
            "unsupplied_buses": st.column_config.TextColumn("Barramentos sem referência", width="medium"),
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
    if solar is not None:
        st.download_button("Descarregar registo (CSV)", register.to_csv(index=False), mime="text/csv",
                           file_name=f"gridscope-b{bus_number}-{mw:g}mw-demand-{scale * 100:g}pct.csv", on_click="ignore")
        st.caption("Antes de recomendar a ligação, compara a fronteira em B239 com o modelo ATTEST completo "
                   "e verifica a capacidade de geração P/Q.")


def choose_solar_scenario(screens, demands):
    index = st.session_state["solar_scenario"]
    if index is not None:
        st.session_state.update(demand_mw=demands[index], outage=screens[index].outage)
        focus_outage()


def choose_solar_point(key):
    mw = st.session_state[key]
    if mw is not None:
        st.session_state["solar_mw"] = mw


def show_solar_timeline(screen, index, mw):
    points = [point.mw for point in screen.points]
    selected = mw if mw in points else None
    key = f"solar_point_{index}" if selected is None else f"solar_point_{index}_active"
    if st.session_state.get(key) != selected:
        st.session_state[key] = selected
    end = "valid" if screen.points[-1].passes else "critical"
    with st.container(key=f"solar_timeline_{end}"):
        st.radio("Potência solar nos pontos testados", points, index=None, key=key, horizontal=True,
                 label_visibility="collapsed", width="stretch", format_func=lambda value: f"{value:.10g} MW",
                 on_change=choose_solar_point, args=(key,))


def show_solar_comparison(net, screens, current):
    demands = [st.session_state[key] for key in ("solar_demand_1", "solar_demand_2") for _ in range(2)]
    labels, limits = [], []
    for demand, screen in zip(demands, screens, strict=True):
        topology = equipment_label(net, screen.outage, compact=True) if screen.outage else "Rede intacta"
        last = screen.points[-1]
        valid = next((point for point in reversed(screen.points) if point.passes), None)
        critical = None if last.passes else last
        limits.append((valid, critical))
        valid_label = f"{valid.mw:g} MW" if valid else "—"
        critical_label = f"{critical.mw:g} MW" if critical else "—"
        labels.append(f"**{demand:.1f} MW · {topology}**  \nVálido {valid_label} · Crítico {critical_label}")
    if st.session_state.get("solar_scenario") != current:
        st.session_state["solar_scenario"] = current
    st.radio("Comparação dos quatro cenários", range(len(screens)), index=None, key="solar_scenario",
             format_func=labels.__getitem__, on_change=choose_solar_scenario, args=(screens, demands),
             help="Os intervalos entre pontos ficam por verificar. Seleciona um cenário para ver os pontos acima da legenda.")
    if current is None:
        return
    valid, critical = limits[current]
    if valid is not None:
        st.button(f"Ver último ponto válido · {valid.mw:g} MW", width="stretch",
                  on_click=lambda: st.session_state.update(solar_mw=valid.mw))
    if critical is not None:
        st.button(f"Ver primeiro ponto crítico · {critical.mw:g} MW", width="stretch",
                  on_click=lambda: st.session_state.update(solar_mw=critical.mw))
        result = critical.result
        if result.violations:
            st.caption(" · ".join(violation_label(net, issue) for issue in result.violations))
        else:
            status = STATUS_LABELS[result.status]
            buses = unsupplied_buses(net, result)
            st.caption(f"{status} · {buses}" if buses else status)
    else:
        st.caption("O cenário passou até ao máximo testado.")


def main():
    st.set_page_config(page_title="GridScope · Rede portuguesa", layout="wide")
    st.html("""
        <style>
        div.block-container {
            --page-edge: clamp(.65rem, 1.6vw, 2rem);
            --workspace-gap: .75rem;
            --section-divider: #293C54;
            --muted-text: #B7C9DD;
            --action-color: #8FDFC9;
            width: 100%; max-width: none;
            padding: .75rem var(--page-edge) 1.5rem;
        }
        .st-key-dashboard_screen, .st-key-dashboard_results { gap: var(--workspace-gap); }
        .dashboard-brand { display: flex; flex-wrap: wrap; align-items: baseline; gap: .15rem .75rem; }
        .dashboard-brand h1 { font-size: 1.7rem; line-height: 1.1; margin: 0; padding: 0; }
        .dashboard-brand p { color: var(--muted-text); font-size: .82rem; margin: 0; }
        .st-key-dashboard_header > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] {
            display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center;
        }
        .st-key-dashboard_header [data-testid="stColumn"] { width: auto; min-width: 0; }
        :is(.st-key-dashboard_controls, .st-key-dashboard_metrics) {
            padding-block-end: .55rem; border-block-end: 1px solid var(--section-divider);
        }
        .st-key-dashboard_controls [data-testid="stHorizontalBlock"] { gap: .6rem; }
        .st-key-dashboard_metrics [data-testid="stColumn"] {
            padding: 0 clamp(.4rem, .8vw, .85rem); min-width: 0;
        }
        .st-key-dashboard_metrics [data-testid="stColumn"] + [data-testid="stColumn"] {
            border-inline-start: 1px solid var(--section-divider);
        }
        :is(.st-key-dashboard_schematic, .st-key-dashboard_inspector, .st-key-dashboard_analysis) {
            gap: .65rem;
        }
        [data-testid="stExpander"] details {
            border: 0; border-block-start: 1px solid var(--section-divider); border-radius: 0; background: transparent;
        }
        [data-testid="stExpander"] :is(summary, [data-testid="stExpanderDetails"]) {
            padding-inline: 0; border-radius: 0; background: transparent;
        }
        .st-key-dashboard_schematic [data-testid="stVerticalBlock"] { gap: .36rem; }
        .st-key-dashboard_schematic > [data-testid="stElementContainer"] { flex: none; }
        .diagram-title, :is(.st-key-dashboard_inspector, .st-key-dashboard_analysis) h2 {
            font-size: 1.05rem; font-weight: 650; line-height: 1.2; margin: 0; padding: 0;
        }
        .diagram-title { font-size: 1.35rem; }
        .diagram-heading {
            display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline;
            gap: .15rem .5rem;
        }
        .diagram-context, .diagram-footer { font-size: .8rem; line-height: 1.35; margin: 0; color: var(--muted-text); }
        .diagram-heading nav { display: flex; flex-wrap: wrap; gap: .15rem .6rem; }
        .diagram-heading a { color: var(--action-color); font-size: .79rem; white-space: nowrap; }
        .diagram-heading .panel-link { display: none; }
        .st-key-analysis_tab code {
            white-space: normal; overflow-wrap: anywhere; padding: 0; background: transparent;
        }
        .st-key-diagram_legend { position: relative; }
        .st-key-diagram_legend > [data-testid="stLayoutWrapper"]:has(> .st-key-solar_timeline) {
            position: absolute; inset-inline: 0; bottom: calc(100% + .15rem); z-index: 2; pointer-events: none;
        }
        .st-key-solar_timeline [role="radiogroup"] {
            width: 100%; flex-wrap: nowrap; gap: 0; overflow-x: auto; scrollbar-width: thin; align-items: stretch;
            pointer-events: auto;
        }
        .st-key-solar_timeline [role="radiogroup"] > div { position: relative; flex: 1 0 1rem; min-width: 0; }
        .st-key-solar_timeline [role="radiogroup"] > div:only-child { flex-grow: 0; }
        .st-key-solar_timeline [data-testid="stRadioOption"] {
            position: relative; width: 100%; min-height: 2.15rem; margin: 0; padding: 0;
        }
        .st-key-solar_timeline [data-testid="stRadioOption"] > div { justify-content: center; }
        .st-key-solar_timeline [role="radiogroup"] > div:not(:last-child)::after {
            content: ""; position: absolute; top: 8px; left: 50%; width: 100%;
            height: 1px; background: var(--section-divider); pointer-events: none;
        }
        .st-key-solar_timeline [data-testid="stRadioOption"] > div > div:first-child { z-index: 1; }
        .st-key-solar_timeline [role="radiogroup"] [data-testid="stMarkdownContainer"] {
            position: absolute; inset-block-start: 1.06rem; left: 50%; translate: -50% 0; opacity: 0;
            pointer-events: none; background: #0B1423;
        }
        .st-key-solar_timeline [role="radiogroup"] p { font-size: .68rem; white-space: nowrap; }
        .st-key-solar_timeline [role="radiogroup"]:not(:hover, :focus-within, :has(input:checked))
        > div:is(:first-child, :last-child) [data-testid="stMarkdownContainer"],
        .st-key-solar_timeline [data-testid="stRadioOption"]:is(:hover:not(:has(input:checked)), [data-focus-visible])
        [data-testid="stMarkdownContainer"] { opacity: 1; z-index: 1; }
        .st-key-solar_timeline [role="radiogroup"] > div:nth-child(-n+3) [data-testid="stMarkdownContainer"] {
            left: 0; translate: none;
        }
        .st-key-solar_timeline [role="radiogroup"] > div:nth-last-child(-n+3):not(:first-child) [data-testid="stMarkdownContainer"] {
            left: auto; right: 0; translate: none;
        }
        .st-key-solar_timeline [data-testid="stRadioOption"][data-focus-visible] > div > div:first-child {
            outline: 1px solid var(--action-color); outline-offset: 2px;
        }
        .st-key-solar_timeline_critical [role="radiogroup"] > div:last-child label > div > div:first-child {
            border-color: #FF9D95;
        }
        @media (pointer: coarse) {
            .st-key-solar_timeline [role="radiogroup"] > div { flex-basis: 1.5rem; }
        }
        .st-key-analysis_tab [class*="st-key-calculation_note_"] [data-testid="stPopoverButton"] {
            position: relative;
            width: 1.75rem; min-width: 1.75rem; min-height: 1.75rem; padding: 0;
            color: #9FB8CB;
        }
        .st-key-analysis_tab [class*="st-key-calculation_note_"] [data-testid="stPopoverButton"]:hover { color: #8FDFC9; }
        .st-key-analysis_tab [class*="st-key-calculation_note_"] [data-testid="stPopoverButton"] > div > [aria-hidden="true"] {
            display: none;
        }
        .st-key-analysis_tab [class*="st-key-calculation_note_"] [data-testid="stPopoverButton"] [data-testid="stMarkdownContainer"] {
            position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px;
            overflow: hidden; clip-path: inset(50%); white-space: nowrap;
        }
        .st-key-dashboard_workspace > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] {
            display: grid; grid-template-columns: minmax(0, 1fr);
            grid-template-areas: "diagram" "values" "analysis"; gap: var(--workspace-gap);
        }
        .st-key-dashboard_workspace > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
            width: auto; min-width: 0;
        }
        .st-key-dashboard_workspace [data-testid="stColumn"]:has(.st-key-dashboard_schematic) { grid-area: diagram; }
        .st-key-dashboard_workspace [data-testid="stColumn"]:has(.st-key-dashboard_inspector) { grid-area: values; }
        .st-key-dashboard_workspace [data-testid="stColumn"]:has(.st-key-dashboard_analysis) { grid-area: analysis; }
        .st-key-diagram_heading > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] {
            display: grid; grid-template-columns: minmax(0, 1fr) auto auto; align-items: center;
        }
        .st-key-diagram_heading [data-testid="stColumn"] { width: auto; min-width: 0; }
        .st-key-diagram_viewport { height: clamp(300px, 70vw, 610px); flex: none; }
        .st-key-diagram_viewport > .st-key-diagram_size { display: none; }
        .st-key-diagram_viewport > .st-key-topology { height: 100%; min-height: 0; }
        .st-key-dashboard_metrics [data-testid="stMetric"] > div:first-child {
            display: flex; flex-wrap: wrap; align-items: baseline; column-gap: .55rem; row-gap: .1rem;
        }
        .st-key-dashboard_metrics [data-testid="stMetricLabel"] { flex-basis: 100%; }
        .st-key-dashboard_metrics [data-testid="stMetric"] { padding: .22rem 0; }
        .st-key-dashboard_metrics [data-testid="stMetricDelta"], [data-testid="stBadge"] {
            border-radius: 0; padding: 0; background: transparent;
        }
        .st-key-dashboard_metrics [data-testid="stMetricValue"] {
            font-size: clamp(1.05rem, 1.55vw, 1.45rem); font-variant-numeric: tabular-nums; font-weight: 650;
        }
        .st-key-study_status [data-testid="stMetricValue"] > div { white-space: normal; }
        .st-key-dashboard_metrics [data-testid="stPopoverButton"] {
            justify-content: flex-start; text-align: left;
            padding: .22rem 0; border: 0; background: transparent;
        }
        .st-key-dashboard_metrics [data-testid="stPopoverButton"] > div:first-child {
            width: 100%; justify-content: space-between;
        }
        .st-key-dashboard_metrics [data-testid="stPopoverButton"] > div > div:first-child { justify-content: flex-start; }
        .st-key-dashboard_metrics :is([data-testid="stMetricLabel"], [data-testid="stPopoverButton"]) p {
            font-size: .82rem; line-height: 1.4; color: var(--muted-text); white-space: normal;
        }
        .st-key-dashboard_metrics [data-testid="stPopoverButton"] strong {
            display: block; font-size: clamp(1.05rem, 1.55vw, 1.45rem);
            font-weight: 650; font-variant-numeric: tabular-nums; color: #E7F0FA;
        }
        .st-key-violation_card [data-testid="stPopoverButton"] strong { color: #FF9D95; }
        .st-key-dashboard_metrics [data-testid="stPopoverButton"]:is(:hover, :focus-visible, [aria-expanded="true"]) {
            color: var(--action-color);
        }
        button[data-testid="stBaseButton-primary"] { color: #0B1423; font-weight: 650; }
        div[data-testid="stCaptionContainer"] p { font-size: .875rem; }
        .st-key-dashboard_schematic [data-testid="stElementContainer"][data-stale="true"] { opacity: 1; }
        .network-legends { display: grid; gap: .22rem; padding-top: .15rem; }
        .network-legend { display: flex; flex-wrap: wrap; gap: .22rem .72rem; font-size: .79rem; }
        .network-legend + .network-legend { color: var(--muted-text); }
        .network-legend span { display: inline-flex; align-items: center; gap: .3rem; white-space: nowrap; }
        .network-legend b { min-width: .8rem; text-align: center; }
        .legend-transformer { letter-spacing: -.2em; padding-right: .2em; }
        .legend-violation { border: 1px solid currentColor; padding-inline: .18rem; line-height: 1; }
        .legend-generator { border: 1px solid currentColor; border-radius: 50%; font-size: .62rem; line-height: .72rem; }
        .legend-capacitor { height: .37rem; border-block: 1.5px solid currentColor; }
        .legend-reactor { transform: rotate(90deg); }
        .legend-inverter {
            height: .65rem; border: 1px solid currentColor;
            background: linear-gradient(to bottom right, transparent 45%, currentColor 48% 52%, transparent 55%);
        }
        .spec-grid {
            display: grid; grid-template-columns: minmax(0, 1.3fr) minmax(0, 1fr); gap: 0 .55rem;
            margin: 0; padding: 0; font-size: .86rem; line-height: 1.35;
        }
        .st-key-equipment_values dl.spec-grid { padding-inline-start: 0; }
        .spec-grid dt { color: var(--muted-text); }
        .spec-grid :is(dt, dd) { margin: 0; padding-block: .22rem; overflow-wrap: anywhere; }
        .spec-grid dd { text-align: right; font-weight: 550; font-variant-numeric: tabular-nums; }
        @media (min-width: 1100px) {
            .block-container > [data-testid="stVerticalBlock"] > :has(> .st-key-dashboard_screen) {
                height: max(40rem, calc(100dvh - 1.5rem)); flex: none;
            }
            .st-key-dashboard_screen { height: 100%; min-height: 0; }
            .st-key-dashboard_screen > :has(> .st-key-dashboard_workspace) { flex: 1 1 0; min-height: 0; }
            .st-key-dashboard_workspace > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] {
                grid-template-columns: clamp(13rem, 17vw, 20rem) minmax(0, 1fr) clamp(15rem, 21vw, 27rem);
                grid-template-rows: minmax(0, 1fr);
                grid-template-areas: "values diagram analysis";
            }
            .st-key-dashboard_workspace,
            .st-key-dashboard_workspace > [data-testid="stLayoutWrapper"],
            .st-key-dashboard_workspace > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"],
            .st-key-dashboard_workspace [data-testid="stColumn"]:has(:is(.st-key-dashboard_schematic, .st-key-dashboard_inspector, .st-key-dashboard_analysis)),
            .st-key-dashboard_workspace [data-testid="stVerticalBlock"]:has(> [data-testid="stLayoutWrapper"] > :is(.st-key-dashboard_schematic, .st-key-dashboard_inspector, .st-key-dashboard_analysis)),
            .st-key-dashboard_workspace [data-testid="stLayoutWrapper"]:has(> :is(.st-key-dashboard_schematic, .st-key-dashboard_inspector, .st-key-dashboard_analysis)),
            :is(.st-key-dashboard_schematic, .st-key-dashboard_inspector, .st-key-dashboard_analysis) {
                height: 100%; min-height: 0;
            }
            .st-key-dashboard_schematic > [data-testid="stLayoutWrapper"]:has(.st-key-diagram_viewport),
            .st-key-dashboard_schematic [data-testid="stLayoutWrapper"]:has(> .st-key-diagram_viewport),
            .st-key-diagram_viewport {
                flex: 1 1 0; min-height: 0;
            }
            .st-key-dashboard_schematic [data-testid="stVerticalBlock"]:has(> [data-testid="stLayoutWrapper"] > .st-key-diagram_viewport),
            :is(.st-key-dashboard_inspector, .st-key-dashboard_analysis) > [data-testid="stLayoutWrapper"],
            :is(.st-key-dashboard_inspector, .st-key-dashboard_analysis) > [data-testid="stLayoutWrapper"] > [data-testid="stVerticalBlock"],
            .st-key-analysis_tab {
                min-height: 0;
            }
            .st-key-diagram_viewport { height: 100%; }
            :is(.st-key-dashboard_inspector, .st-key-dashboard_analysis) > [data-testid="stLayoutWrapper"],
            [data-testid="stLayoutWrapper"]:has(> .st-key-equipment_values), .st-key-analysis_tab { flex: 1 1 0; min-height: 0; }
            .st-key-analysis_tab > :has(> [role="tablist"]) {
                display: flex; flex-direction: column; height: 100%; min-height: 0;
            }
            .st-key-analysis_tab [role="tablist"] { flex: none; }
            .st-key-equipment_values, .st-key-analysis_tab [role="tabpanel"] {
                overflow-y: auto; min-height: 0; padding-inline-end: .35rem;
            }
        }
        @media (min-width: 721px) and (max-width: 1199px) {
            .st-key-dashboard_controls > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] {
                display: grid; grid-template-columns: repeat(4, minmax(0, 1fr));
            }
            .st-key-dashboard_controls > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
                width: auto; min-width: 0;
            }
        }
        @media (min-width: 721px) and (max-width: 1099px) {
            .st-key-dashboard_workspace > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] {
                grid-template-columns: repeat(2, minmax(0, 1fr));
                grid-template-areas: "diagram diagram" "values analysis";
            }
        }
        @media (max-width: 1099px) {
            .diagram-heading .panel-link, .diagram-heading a { display: inline-flex; align-items: center; min-height: 1.6rem; }
        }
        @media (max-width: 720px) {
            .diagram-title { font-size: 1.17rem; }
            .dashboard-brand h1 { font-size: 1.35rem; }
            .dashboard-brand p { font-size: .78rem; }
            .st-key-dashboard_header > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] {
                grid-template-columns: minmax(0, 1fr); gap: .5rem;
            }
            .st-key-dashboard_header [data-testid="stColumn"] { width: 100%; min-width: 0; }
            :is(.st-key-dashboard_metrics, .st-key-dashboard_controls, .st-key-diagram_heading)
            > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] {
                display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .5rem;
            }
            :is(.st-key-dashboard_metrics, .st-key-dashboard_controls, .st-key-diagram_heading)
            > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
                width: 100%; min-width: 0;
            }
            .st-key-diagram_heading [data-testid="stColumn"]:first-child { grid-column: 1 / -1; }
            .st-key-diagram_viewport .annotation-text { font-size: clamp(8px, 2.3vw, 12px) !important; }
            .st-key-dashboard_metrics [data-testid="stColumn"] { padding: .08rem .3rem; }
            .st-key-dashboard_metrics [data-testid="stColumn"]:nth-child(odd) { border-inline-start: 0; }
            .st-key-voltage_card [data-testid="stPopoverButton"] p { font-size: .75rem; }
        }
        </style>
    """)
    net = load_dashboard_case()
    reference_demand_mw = scheduled_demand_mw(net)
    screen = st.container(key="dashboard_screen")
    with screen, st.container(key="dashboard_header"):
        brand, reset = st.columns([1.8, 1], gap="small", vertical_alignment="center")
        brand.html('<header class="dashboard-brand"><h1>GridScope</h1><p>Rede portuguesa de transporte · ATTEST 2020</p></header>')
        reset.button("Repor carga a 100%", on_click=lambda: st.session_state.update(demand_mw=reference_demand_mw))
    with screen, st.container(key="dashboard_controls"):
        scale, outage, solar, compare_n1, sweep = show_scenario_controls(net, reference_demand_mw)
    if "equipment" not in st.session_state:
        if solar is not None:
            focus_solar_bus()
        else:
            st.session_state["equipment"] = REFERENCE_BUS

    screens, samples = (), {}
    if sweep and st.session_state.get("solar_study_config") == sweep:
        screens, samples = st.session_state["solar_study"]
        if st.session_state.get("solar_preview_key") == (sweep, solar[1]):
            samples = st.session_state["solar_previews"]
    scenario, result = operating_point(net, scale, outage, solar, samples)
    demand_mw = scheduled_demand_mw(scenario)
    base = None
    context = f"Carga {demand_mw:.1f} MW · "
    context += f"{equipment_label(net, outage)} fora de serviço" if outage else "Rede intacta"
    if solar:
        bus, mw = solar
        context += f" · Solar B{net.bus.at[bus, 'name']} · {mw:g} MW"
    if outage:
        base = operating_point(net, scale, None, solar, samples)[1]
        context += " · Δ face à rede intacta"
    elif solar and mw != 0:
        base = operating_point(net, scale, None, (bus, 0.0), samples)[1]
        context += " · Δ face a 0 MW solares"
    elif scale != 1:
        base = operating_point(net, 1.0, None, solar, samples)[1]
        context += " · Δ face a 100% de carga"
    if result.summary is None:
        context += f" · {STATUS_LABELS[result.status]}"

    has_results = bool(compare_n1 or result.summary)
    with screen, st.container(key="dashboard_metrics"):
        show_study_status(scenario, demand_mw, result, base)
    with screen, st.container(key="dashboard_workspace"):
        topology, inspector, analysis = st.columns([3, 1, 1], gap="small")
        with topology, st.container(key="dashboard_schematic"):
            show_schematic(scenario, result, outage, context, (scale, outage, solar), has_results=has_results)
            timeline = show_schematic_legend(scenario, result, outage, solar)
        with inspector, st.container(key="dashboard_inspector"):
            show_inspector(scenario, result, base, outage)
        with analysis, st.container(key="dashboard_analysis"):
            st.header("Análise", anchor="analise")
            tabs = st.tabs(["Cálculos", "Cenário", "Solar"], key="analysis_tab", on_change="rerun")
            with next(tab for tab in tabs if tab.open):
                show_analysis(st.session_state["analysis_tab"], scenario, result, base, outage, scale,
                              reference_demand_mw, demand_mw, compare_n1=compare_n1, solar=solar)
                if tabs[2].open:
                    if sweep:
                        try:
                            screens = solar_study(sweep, scale, outage, solar[1])
                        except Exception:
                            logging.exception("Solar sweep failed")
                            st.error("A varredura solar falhou. O cenário atual continua disponível no unifilar.")
                        else:
                            current = next((i for i, case in enumerate(screens)
                                            if (case.demand_scale, case.outage) == (scale, outage)), None)
                            show_solar_comparison(net, screens, current)
                            show_solar_calculations(screens, sweep, reference_demand_mw, outage, scale)
                    else:
                        st.caption("Usa a Varredura solar para comparar os quatro cenários.")
    for index, case in enumerate(screens):
        if (case.demand_scale, case.outage) == (scale, outage):
            with timeline:
                show_solar_timeline(case, index, solar[1])
            break
    if has_results:
        with st.container(key="dashboard_results"):
            st.html('<div id="resultados"></div>')
            if compare_n1:
                show_contingency_comparison(net, scale, outage, solar)
            if result.summary:
                show_results(scenario, result)


main()

"""Scenario calculations shown in the GridScope inspector."""

from math import hypot, sqrt

import pandas as pd
import streamlit as st

from .constraints import GENERATION_ELEMENTS, LOADING_TOLERANCE_PERCENT, VOLTAGE_TOLERANCE_PU
from .power_flow import BALANCE_TOLERANCE, POWER_COLUMNS
from .studies import BRANCH_TERMINALS, SOLAR_GENERATOR_TYPE, assess_n1_point, limit_coverage


def _equation(label, *steps, note=None):
    heading = f"**{label}**"
    formulas = [f"`{step}`" for step in steps]
    if note is None:
        st.markdown("  \n".join([heading, *formulas]))
        return
    with st.container(horizontal=True, gap="xxsmall", vertical_alignment="center"):
        st.markdown(heading, width="content")
        with st.popover(f"Sobre {label}", icon=":material/info:", type="tertiary", key=f"calculation_note_{label}"):
            st.markdown(heading)
            st.markdown(note, width=340)
    if formulas:
        st.markdown("  \n".join(formulas))


def _complex(value):
    return f"({value.real:.8f}{value.imag:+.8f}j)"


def _operating_inputs(net, bus):
    with st.expander("Carga e geração programadas"):
        loads = net.load.loc[net.load.in_service & net.load.bus.eq(bus)]
        for column, label, unit in (("p_mw", "Carga ativa", "MW"), ("q_mvar", "Carga reativa", "MVAr")):
            terms = " + ".join(f"({value:g} × {scale:g})" for value, scale in zip(loads[column], loads.scaling, strict=True))
            _equation(label, "Σ(valor de base × fator de carga)", f"{terms or '0'} = {(loads[column] * loads.scaling).sum():.4f} {unit}")
        for kind, title in (("gen", "Geração PV"), ("sgen", "Geração fixa")):
            generators = net[kind].loc[net[kind].in_service & net[kind].bus.eq(bus)]
            groups = [(title, generators)] if kind == "gen" else [
                ("Solar programada", generators.loc[generators.type.eq(SOLAR_GENERATOR_TYPE)]),
                (title, generators.loc[~generators.type.eq(SOLAR_GENERATOR_TYPE)]),
            ]
            for label, rows in groups:
                if rows.empty:
                    continue
                terms = " + ".join(f"({p:g} × {scale:g})" for p, scale in zip(rows.p_mw, rows.scaling, strict=True))
                _equation(label, "Σ(P programada × fator de escala)", f"{terms} = {(rows.p_mw * rows.scaling).sum():.4f} MW")


def _bus_calculations(net, result, bus, solved):
    with st.expander("Tensão, ângulo e limites", expanded=True):
        _equation("Tensão absoluta", "V (kV) = V (p.u.) × V nominal",
                  f"{solved.vm_pu:.8f} × {net.bus.at[bus, 'vn_kv']:g} ≈ {solved.vm_kv:.6f} kV")
        _equation("Fasor de tensão", f"V = {solved.vm_pu:.8f} ∠ {solved.va_degree:.6f}° p.u.")
        _equation("Balanço do fluxo AC", "S injetada (p.u.) = V × conjugado(Y × V)", "Y = matriz de admitâncias da rede",
                  note="Newton–Raphson ajusta as tensões e os ângulos livres até fechar o balanço AC. "
                       "A referência fixa magnitude e ângulo. Os barramentos PV fixam P e a magnitude da tensão. "
                       "Nos PQ fixam-se P e Q.")
        bounds = [f"{label} {solved[column]:g} p.u." for column, label in
                  (("min_vm_pu", "Mínimo"), ("max_vm_pu", "Máximo")) if pd.notna(solved[column])]
        _equation("Limites de tensão", *(bounds or ["Limites indisponíveis"]),
                  note=f"A verificação dos limites usa uma tolerância de {VOLTAGE_TOLERANCE_PU:g} p.u.")
        for issue in result.violations:
            if (issue.element, issue.index) == ("bus", bus):
                comparison = ">" if issue.constraint == "overvoltage" else "<"
                _equation("Tensão fora do limite", f"{issue.value:.8f} {comparison} {issue.limit:g} p.u.")

    with st.expander("Potência líquida no barramento"):
        totals = {
            kind: result.tables[kind].loc[result.tables[kind].index.intersection(net[kind].index[net[kind].bus.eq(bus)]),
                                          POWER_COLUMNS].sum()
            for kind in ("load", "shunt", "ext_grid", "gen", "sgen")
        }
        for column, label, unit in (("p_mw", "P líquida", "MW"), ("q_mvar", "Q líquida", "MVAr")):
            load, shunt, grid, pv, pq = (values[column] for values in totals.values())
            _equation(label, "carga + shunts − (referência + PV + geração fixa)",
                      f"{load:.6f} + ({shunt:.6f}) − ({grid:.6f} + {pv:.6f} + {pq:.6f}) ≈ {solved[column]:.6f} {unit}",
                      note="Um valor positivo de P ou Q indica consumo líquido." if column == "p_mw" else None)


def _branch_limit(branch, result, kind, index, limit):
    unit = "kA" if kind == "line" else "MVA"
    note = f"O limite corresponde a 100%. Há sobrecarga acima de {100 + LOADING_TOLERANCE_PERCENT:.4f}%."
    if result.limits[kind].at[index, "source"] == "illustrative":
        _equation("Limite térmico efetivo", f"{limit:.8g} {unit}",
                  note="O estudo fornece este limite efetivo como hipótese. " + note)
        return
    rating = branch.max_i_ka if kind == "line" else branch.sn_mva
    max_pct = branch.get("max_loading_percent", 100)
    max_pct = 100 if pd.isna(max_pct) else max_pct
    _equation("Limite térmico efetivo", "limite do modelo × fator de redução × circuitos em paralelo × percentagem admissível / 100",
              f"{rating:.8g} × {branch.df:g} × {branch.parallel:g} × {max_pct:g} / 100 ≈ {limit:.8g} {unit}", note=note)


def _branch_calculations(net, result, kind, index, solved):
    branch = net[kind].loc[index]
    labels = ("Envio", "Receção") if kind == "line" else ("AT", "BT")
    suffixes = ("from", "to") if kind == "line" else ("hv", "lv")
    buses = [branch[terminal] for terminal in BRANCH_TERMINALS[kind]]
    values = [(solved[f"p_{side}_mw"], solved[f"q_{side}_mvar"], solved[f"i_{side}_ka"])
              for side in suffixes]
    with st.expander("Carregamento", expanded=True):
        limit = solved.limit_ka if kind == "line" else solved.limit_mva
        if pd.isna(limit):
            st.info("Carregamento indisponível. Falta o limite térmico do ramo.")
        else:
            _branch_limit(branch, result, kind, index, limit)
            first, second = (value[2] for value in values)
            if kind == "line":
                _equation("Carregamento da linha", "100 × máx(I envio, I receção) / limite térmico",
                          f"100 × máx({first:.8f}, {second:.8f}) / {limit:.8f} ≈ {solved.loading_percent:.3f}%")
            else:
                for label, voltage, (_, _, current) in zip(labels, (branch.vn_hv_kv, branch.vn_lv_kv), values, strict=True):
                    rated = limit / (sqrt(3) * voltage)
                    _equation(f"Enrolamento {label}", f"I de limite = {limit:g} / (√3 × {voltage:g}) ≈ {rated:.8f} kA",
                              f"100 × {current:.8f} / {rated:.8f} ≈ {100 * current / rated:.3f}%")
                st.markdown(f"**Carregamento do transformador** · maior percentagem dos dois enrolamentos **{solved.loading_percent:.3f}%**")

    with st.expander("Correntes e potências nos terminais"):
        phasors = result.branch_phasors.get((kind, index))
        for position, (label, bus, (p, q, current)) in enumerate(zip(labels, buses, values, strict=True)):
            voltage = result.tables["bus"].at[bus, "vm_kv"] if bus in result.tables["bus"].index else None
            _equation(f"{label} · B{net.bus.at[bus, 'name']}",
                      note=("A potência positiva entra no ramo. O fluxo AC obtém os fasores de tensão "
                            "e calcula a corrente com as admitâncias do modelo do ramo.") if position == 0 else None)
            if phasors:
                terminal = phasors[position]
                terms = " + ".join(f"{_complex(admittance)} × {_complex(v)}" for admittance, v in terminal.terms)
                _equation("Fasor da corrente", "I (p.u.) = Σ(admitância × tensão)", f"{terms or '0'} ≈ {_complex(terminal.current)} p.u.")
                _equation("Potência ativa e reativa", "P + jQ = S base × V × conjugado(I)",
                          f"{net.sn_mva:g} × {_complex(terminal.voltage)} × {_complex(terminal.current.conjugate())}",
                          f"P ≈ {p:.6f} MW · Q ≈ {q:.6f} MVAr")
            _equation("Potência aparente", f"√(({p:.6f})² + ({q:.6f})²) ≈ {hypot(p, q):.6f} MVA")
            if voltage is not None:
                _equation("Corrente", "|S| / (√3 × tensão entre fases)",
                          f"{hypot(p, q):.6f} / (√3 × {voltage:.6f}) ≈ {current:.8f} kA")

    with st.expander("Perdas e absorção reativa"):
        _equation("Perdas ativas", f"P {labels[0]} + P {labels[1]}",
                  f"{values[0][0]:.6f} + ({values[1][0]:.6f}) ≈ {solved.pl_mw:.6f} MW")
        _equation("Absorção reativa", f"Q {labels[0]} + Q {labels[1]}",
                  f"{values[0][1]:.6f} + ({values[1][1]:.6f}) ≈ {solved.ql_mvar:.6f} MVAr")


def show_equipment_calculations(net, result, kind, index):
    if kind == "bus":
        _operating_inputs(net, index)
    if result.summary is None or index not in result.tables[kind].index:
        st.info("Valores elétricos indisponíveis para este elemento no cenário selecionado.")
        if kind in BRANCH_TERMINALS and index in result.limits[kind].index:
            column = "limit_ka" if kind == "line" else "limit_mva"
            limit = result.limits[kind].at[index, column]
            if pd.notna(limit):
                with st.expander("Limite térmico"):
                    _branch_limit(net[kind].loc[index], result, kind, index, limit)
        return
    solved = result.tables[kind].loc[index]
    if kind == "bus":
        _bus_calculations(net, result, index, solved)
    else:
        _branch_calculations(net, result, kind, index, solved)


def show_difference(title, current, reference, unit):
    _equation(title, "valor no cenário − valor na referência",
              f"{current:.6f} − ({reference:.6f}) ≈ {current - reference:+z.6f} {unit}")


def show_scenario_calculations(net, result, base, scale, reference_demand, demand):
    with st.expander("Carga programada", expanded=True):
        _equation("Carga ativa da rede", "Σ(P de base × fator de carga)",
                  f"{reference_demand:.6f} × {scale:.8g} ≈ {demand:.6f} MW")
        loads = net.load.loc[net.load.in_service]
        _equation("Carga reativa da rede", "Σ(Q de base × fator de carga)",
                  f"Σ(Q de base × escala) ≈ {(loads.q_mvar * loads.scaling).sum():.6f} MVAr")
    if result.summary is None:
        st.info("Resultados elétricos indisponíveis para este cenário.")
        return
    summary = result.summary
    with st.expander("Perdas e tensões", expanded=True):
        line_mw, trafo_mw = (result.tables[kind].pl_mw.sum() for kind in BRANCH_TERMINALS)
        _equation("Perdas ativas nos ramos", "Σ perdas nas linhas + Σ perdas nos transformadores",
                  f"{line_mw:.6f} + ({trafo_mw:.6f}) ≈ {summary.branch_loss_mw:.6f} MW")
        if base and base.summary:
            show_difference("Variação das perdas", summary.branch_loss_mw, base.summary.branch_loss_mw, "MW")
        voltages = result.tables["bus"].vm_pu
        for label, index in (("Tensão mínima", voltages.idxmin()), ("Tensão máxima", voltages.idxmax())):
            _equation(label, f"B{net.bus.at[index, 'name']} · {voltages.at[index]:.8f} p.u.")

    with st.expander("Balanço ativo e reativo"):
        for column, unit, shunt, branch, balance in (
            ("p_mw", "MW", summary.shunt_absorption_mw, summary.branch_loss_mw, summary.balance_mw),
            ("q_mvar", "MVAr", summary.shunt_absorption_mvar, summary.branch_absorption_mvar, summary.balance_mvar),
        ):
            grid, pv, pq = (result.tables[kind][column].sum() for kind in ("ext_grid", "gen", "sgen"))
            load = result.tables["load"][column].sum()
            _equation(f"Geração líquida ({unit})", "Σ referência + Σ PV + Σ geração fixa",
                      f"{grid:.6f} + ({pv:.6f}) + ({pq:.6f}) ≈ {grid + pv + pq:.6f} {unit}")
            _equation(f"Resíduo ({unit})", "geração − cargas − shunts − ramos",
                      f"{grid + pv + pq:.6f} − {load:.6f} − ({shunt:.6f}) − ({branch:.6f}) ≈ {balance:.2e} {unit}",
                      note=f"O balanço aceita um resíduo absoluto até {BALANCE_TOLERANCE:g} MW ou MVAr."
                      if column == "p_mw" else None)

    with st.expander("Violações e cobertura"):
        counts = [sum(issue.element == kind for issue in result.violations) for kind in ("bus", "line", "trafo")]
        categories = "barramentos + linhas + transformadores"
        if "ext_grid" in result.limits:
            categories += " + geração"
            counts.append(sum(issue.element in GENERATION_ELEMENTS for issue in result.violations))
        _equation("Violações", categories, " + ".join(map(str, counts)) + f" = {sum(counts)}",
                  note=f"Tolerâncias de {VOLTAGE_TOLERANCE_PU:g} p.u. na tensão e "
                       f"{LOADING_TOLERANCE_PERCENT:g} pontos percentuais no carregamento.")
        for kind, label in (("bus", "Barramentos"), ("line", "Linhas"), ("trafo", "Transformadores")):
            known, total = limit_coverage(result, kind)
            _equation(label, f"{known} / {total} elementos em serviço com limites completos")


def show_contingency_calculations(study, outage, labels):
    with st.expander("Comparação N‑1"):
        counts = pd.Series([assess_n1_point(result) for result in study.outages.values()]).value_counts()
        solved = sum(result.summary is not None for result in study.outages.values())
        _equation("Saídas com fluxo validado", f"{solved} / {len(study.outages)} saídas",
                  note="Cada saída mantém a carga e a geração programadas. A classificação dentro dos limites exige "
                       "um fluxo validado, cobertura completa dos limites e zero violações.")
        for status, label in labels.items():
            _equation(label, f"{counts.get(status, 0)} / {len(study.outages)} saídas")
        if outage is not None:
            current = study.outages[outage]
            st.markdown(f"**Saída selecionada** · {labels[assess_n1_point(current)]}")
            if study.base.summary and current.summary:
                base_keys = {(issue.element, issue.index, issue.constraint) for issue in study.base.violations}
                existing = sum((issue.element, issue.index, issue.constraint) in base_keys for issue in current.violations)
                _equation("Violações nesta saída", "preexistentes = mesmo elemento e restrição na rede intacta",
                          f"{len(current.violations)} − {existing} preexistentes = {len(current.violations) - existing} novas")
                show_difference("Δ perdas face à rede intacta", current.summary.branch_loss_mw, study.base.summary.branch_loss_mw, "MW")


def show_solar_calculations(screens, config, reference_demand, outage, scale):
    with st.expander("Varredura solar"):
        _, _, _, maximum, samples = config
        step = maximum / (samples - 1)
        _equation("Passo de injeção", "máximo solicitado / (número de amostras − 1)",
                  f"{maximum:g} / ({samples} − 1) ≈ {step:.6f} MW",
                  note="A partir de 0 MW, incrementa-se a injeção até ao primeiro resultado com violação "
                       "ou fluxo por verificar, ou até ao máximo solicitado.")
        screen = next((item for item in screens if item.outage == outage and abs(item.demand_scale - scale) < 1e-9), None)
        if screen:
            _equation("Carga no cenário da varredura", f"{reference_demand:.6f} × {screen.demand_scale:.8g} ≈ {reference_demand * screen.demand_scale:.6f} MW")
            last = screen.points[-1]
            last_index = len(screen.points) - 1
            good_index = last_index if last.passes else last_index - 1
            _equation("Último ponto válido", f"{good_index} × {step:.6f} ≈ {screen.points[good_index].mw:.6f} MW"
                      if good_index >= 0 else "Nenhum ponto passou")
            _equation("Primeiro ponto crítico", f"{last_index} × {step:.6f} ≈ {last.mw:.6f} MW"
                      if not last.passes else "Máximo solicitado testado")

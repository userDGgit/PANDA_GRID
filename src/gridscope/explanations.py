"""Explain the calculated operating case using OpenRouter's free models."""

import json
import os
from dataclasses import asdict
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .studies import BRANCH_TERMINALS, SOLAR_VOLTAGE_CAP_PU, branch_label, limit_coverage

MODEL = "baidu/ernie-5.5-flash-preview:free"
ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
INSTRUCTIONS = """Revê exclusivamente os resultados já calculados pelo GridScope.
Escreve em português de Portugal e usa três secções curtas.
- Resultado do cenário. Indica o estado do fluxo AC, as violações e os equipamentos afetados.
  Para uma ilha sem referência, usa «Fluxo AC não executado», identifica as barras
  sem referência e indica que os limites ficaram por verificar. Reserva «não convergiu»
  para o estado numérico non-converged.
  Interpreta uma lista vazia de violações como ausência de violações só se o fluxo convergiu.
- Pontos a rever. Considera também as menores margens de tensão e carregamento, alterações
  de fluxo e perdas, e o intercâmbio P/Q na referência. Destaca apenas o que for relevante.
  Só compara valores elétricos quando ambos os fluxos convergiram.
  Identifica os equipamentos pelo código, cita valores com unidades e indica a referência dos deltas.
  Se sugerires uma causa, apresenta-a como hipótese sustentada pelos valores fornecidos.
- Limites da leitura. Indica os dados em falta ou as hipóteses do modelo que podem alterar a
  interpretação. Quando existir uma comparação, identifica o seu tipo conforme indicado.
  Na comparação N-1, distingue a saída escolhida da avaliação das saídas em conjunto.
  Na varredura solar, apresenta o último ponto válido e o primeiro crítico como amostras.
Na ligação solar, usa o balanço local fornecido para distinguir injeção solar, restante geração,
consumo e injeção líquida na barra. Evita deduzir o consumo local a partir dos fluxos dos ramos.
Usa apenas os dados fornecidos. Omite campos de outros modos e usa os termos da engenharia,
sem mencionar nomes de campos. No terminal de um ramo, P positivo sai da barra para o ramo
e P negativo chega à barra a partir do ramo. No intercâmbio com a referência, usa os sentidos
de P e Q e os deltas com sinal já calculados pelo GridScope. Os carregamentos usam os limites aplicados.
Não inventes resultados, não proponhas alterações de cenário e não aproves ligações."""


class ExplanationError(RuntimeError):
    """A failure that can be displayed without revealing credentials or provider internals."""


def _openrouter_error(code) -> ExplanationError:
    if code in (401, 403):
        return ExplanationError("O OpenRouter recusou a autenticação ou a permissão do pedido. Confirma a chave e as definições da conta.")
    if code == 404:
        return ExplanationError("O OpenRouter não encontrou um modelo gratuito disponível com as definições da tua conta.")
    if code == 429:
        return ExplanationError("O serviço gratuito atingiu um limite de pedidos ou de capacidade. Tenta novamente mais tarde.")
    return ExplanationError(f"O OpenRouter não conseguiu responder (HTTP {code}). Tenta novamente.")


def openrouter_key(env_path: Path) -> str:
    key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if key:
        return key
    try:
        lines = env_path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError):
        return ""
    for line in lines:
        name, separator, value = line.strip().partition("=")
        if separator and name.strip() == "OPENROUTER_API_KEY":
            return value.strip().strip("'\"")
    return ""


def _table_rows(table):
    if table is None:
        return {}
    return table.astype(object).where(table.notna(), None).to_dict(orient="index")


def explanation_context(net, result, base, *, mode, scenario, demand_mw, outage=None, solar=None, comparison=None):
    summaries = {"atual": asdict(result.summary) if result.summary else None}
    reference_tables = {}
    if result.summary is not None and base is not None and base.summary is not None:
        summaries["referencia"] = asdict(base.summary)
        reference_tables = base.tables
    bus_values = _table_rows(result.tables.get("bus"))
    bus_base = _table_rows(reference_tables.get("bus"))
    bus_limits = _table_rows(result.limits["bus"])
    buses = []
    for index, bus in net.bus.iterrows():
        limits = bus_limits.get(index, {})
        lower, upper = limits.get("min_vm_pu"), limits.get("max_vm_pu")
        voltage = bus_values.get(index, {}).get("vm_pu")
        buses.append({
            "barramento": f"B{bus['name']}", "nominal_kv": bus.vn_kv,
            "limites_pu": [lower, upper],
            "fonte_do_limite": limits.get("source"),
            "atual_pu": voltage,
            "referencia_pu": bus_base.get(index, {}).get("vm_pu"),
            "margem_inferior_pu": voltage - lower if voltage is not None and lower is not None else None,
            "margem_superior_pu": upper - voltage if voltage is not None and upper is not None else None,
        })

    branches = []
    for kind, terminals in BRANCH_TERMINALS.items():
        current_rows = _table_rows(result.tables.get(kind))
        baseline_rows = _table_rows(reference_tables.get(kind))
        applied_limits = _table_rows(result.limits[kind])
        ends = ("from", "to") if kind == "line" else ("hv", "lv")
        limit_column, unit = ("limit_ka", "kA") if kind == "line" else ("limit_mva", "MVA")
        for index, branch in net[kind].iterrows():
            current = current_rows.get(index)
            previous = baseline_rows.get(index)
            limits = applied_limits.get(index)
            loading = current.get("loading_percent") if current else None
            branches.append({
                "ramo": branch_label(net, (kind, index)), "em_servico": bool(branch.in_service),
                "terminais": [f"B{net.bus.at[branch[terminal], 'name']}" for terminal in terminals],
                "limite_aplicado": {"valor": limits[limit_column], "unidade": unit, "fonte": limits["source"]}
                if limits is not None else None,
                "potencia_nos_terminais_mw": [current[f"p_{end}_mw"] for end in ends] if current else None,
                "potencia_nos_terminais_referencia_mw": [previous[f"p_{end}_mw"] for end in ends] if previous else None,
                "carregamento_pct": loading,
                "margem_termica_pp": 100 - loading if loading is not None else None,
                "carregamento_referencia_pct": previous.get("loading_percent") if previous else None,
            })

    external = _table_rows(result.tables.get("ext_grid"))
    external_base = _table_rows(reference_tables.get("ext_grid"))
    for readings in (external, external_base):
        for reading in readings.values():
            for column, direction in (("p_mw", "sentido_p"), ("q_mvar", "sentido_q")):
                if reading[column] > 0:
                    reading[direction] = "da referência para a rede do modelo"
                elif reading[column] < 0:
                    reading[direction] = "da rede do modelo para a referência"
                else:
                    reading[direction] = "sem transferência"
    exchanges = [
        {"barramento": f"B{net.bus.at[bus, 'name']}", "atual": external.get(index), "referencia": external_base.get(index)}
        for index, bus in net.ext_grid.loc[net.ext_grid.in_service, "bus"].items()
    ]
    for exchange in exchanges:
        current, previous = exchange["atual"], exchange["referencia"]
        if current is not None and previous is not None:
            exchange["delta_p_mw"] = current["p_mw"] - previous["p_mw"]
            exchange["delta_q_mvar"] = current["q_mvar"] - previous["q_mvar"]
    base_violations = {(issue.element, issue.index, issue.constraint) for issue in base.violations} if base and base.summary else None
    violations = []
    for issue in result.violations:
        label = f"B{net.bus.at[issue.index, 'name']}" if issue.element == "bus" else branch_label(net, (issue.element, issue.index))
        violations.append({"local": label, "tipo": issue.constraint, "valor": issue.value,
                           "limite": issue.limit, "unidade": issue.unit, "fonte_do_limite": issue.source,
                           "preexistente_na_referencia": (issue.element, issue.index, issue.constraint) in base_violations
                           if base_violations is not None else None})
    solar_context = None
    if solar is not None:
        bus, mw = solar
        solar_context = {"barramento": f"B{net.bus.at[bus, 'name']}", "p_mw": mw, "q_mvar": 0,
                         "limite_ajustes_tensao_pu": SOLAR_VOLTAGE_CAP_PU, "balanco_local_mw": None}
        if bus in bus_values:
            local = {
                kind: float(result.tables[kind].p_mw.reindex(net[kind].index[net[kind].bus == bus]).sum())
                for kind in ("load", "gen", "sgen", "ext_grid", "shunt")
            }
            solar_context["balanco_local_mw"] = {
                "consumo": local["load"], "geracao_excluindo_solar_testado": local["gen"] + local["sgen"] - mw,
                "intercambio_referencia": local["ext_grid"], "absorcao_shunt": local["shunt"],
                "injecao_liquida": -bus_values[bus]["p_mw"],
            }
    return {
        "modelo_da_rede": net.name, "estudo": mode, "cenario": scenario, "consumo_programado_mw": demand_mw,
        "estado_fluxo_ac": result.status.value, "estado_fluxo_ac_referencia": base.status.value if base is not None else None,
        "mensagem_fluxo_ac": result.message,
        "barramentos_referencia": [f"B{net.bus.at[index, 'name']}" for index in result.topology.reference_buses],
        "barramentos_sem_alimentacao": [f"B{net.bus.at[index, 'name']}" for index in result.topology.unsupplied_buses],
        "ramo_retirado": branch_label(net, outage) if outage else None,
        "solar": solar_context,
        "resumo_eletrico": summaries, "intercambio_na_referencia": exchanges, "violacoes_do_cenario": violations,
        "cobertura_dos_limites": {
            kind: dict(zip(("disponiveis", "em_servico"), limit_coverage(result, kind), strict=True))
            for kind in result.limits
        },
        "barramentos": buses, "ramos": branches,
        "comparacao_executada": comparison,
        "ambito": "Fluxo AC em regime permanente. A avaliação cobre tensão e carregamento com os limites disponíveis. O balanço na referência e a geração PV não impõem restrições de capacidade P/Q.",
    }


def explain_scenario(api_key: str, context: dict) -> tuple[str, str]:
    body = json.dumps({
        # The selected model shares this budget between mandatory reasoning and visible text.
        "model": MODEL, "max_tokens": 12288, "reasoning": {"exclude": True},
        "messages": [
            {"role": "system", "content": INSTRUCTIONS},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False, allow_nan=False)},
        ],
    }, ensure_ascii=False).encode("utf-8")
    request = Request(ENDPOINT, data=body, headers={
        "Authorization": f"Bearer {api_key}", "Content-Type": "application/json", "X-Title": "GridScope",
    }, method="POST")
    try:
        with urlopen(request, timeout=120) as response:
            payload = json.load(response)
    except HTTPError as error:
        raise _openrouter_error(error.code) from None
    except OSError:
        raise ExplanationError("A ligação ao OpenRouter falhou ou excedeu o tempo de espera.") from None
    except ValueError:
        raise ExplanationError("O OpenRouter devolveu uma resposta inválida.") from None
    if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
        code = payload["error"].get("code")
        if isinstance(code, int):
            raise _openrouter_error(code)
    try:
        answer = payload["choices"][0]["message"]["content"].strip()
    except (AttributeError, IndexError, KeyError, TypeError):
        answer = ""
    if not answer:
        raise ExplanationError("O modelo gratuito devolveu uma resposta vazia. Tenta novamente.")
    return answer, payload.get("model") or MODEL

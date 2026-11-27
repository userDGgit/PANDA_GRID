import json
from io import BytesIO
from urllib.error import HTTPError

import pytest

from gridscope import explanations
from gridscope.constraints import IllustrativeLimits
from gridscope.network import load_case14, load_portugal_transmission
from gridscope.power_flow import run_power_flow
from gridscope.studies import TRANSMISSION_SOLAR_OUTAGE, operating_case


def test_explanation_uses_solved_flows_and_distinguishes_parallel_transformers():
    net = load_portugal_transmission()
    outage = TRANSMISSION_SOLAR_OUTAGE
    scenario = operating_case(net, outage=outage, solar=(122, 600))
    base = run_power_flow(operating_case(net, outage=outage, solar=(122, 0)))
    context = explanations.explanation_context(
        scenario, run_power_flow(scenario), base, mode="Ligação solar", scenario="600 MW em B122",
        demand_mw=663.077, outage=outage, solar=(122, 600),
    )

    assert context["solar"]["barramento"] == "B122"
    assert context["solar"]["balanco_local_mw"] == pytest.approx({
        "consumo": 240.423, "geracao_excluindo_solar_testado": 12.303, "intercambio_referencia": 0,
        "absorcao_shunt": 0, "injecao_liquida": 371.88,
    })
    assert context["ramo_retirado"].endswith("#538")
    assert {item["local"].split("#")[-1] for item in context["violacoes_do_cenario"]} == {"539", "540"}
    assert all(not item["preexistente_na_referencia"] for item in context["violacoes_do_cenario"])
    parallels = [row for row in context["ramos"] if row["terminais"] == ["B83", "B122"]]
    assert [row["em_servico"] for row in parallels] == [False, True, True]
    assert parallels[0]["carregamento_pct"] is None
    assert parallels[0]["limite_aplicado"] is None
    assert parallels[1]["limite_aplicado"] == {"valor": 170.0, "unidade": "MVA", "fonte": "case"}
    assert parallels[1]["carregamento_referencia_pct"] < 100 < parallels[1]["carregamento_pct"]
    assert parallels[1]["margem_termica_pp"] == pytest.approx(-6.14, abs=0.01)
    exchange, = context["intercambio_na_referencia"]
    assert exchange["barramento"] == "B239"
    assert exchange["atual"]["p_mw"] < 0 < exchange["referencia"]["p_mw"]
    assert exchange["atual"]["sentido_p"] == "da rede do modelo para a referência"
    assert exchange["referencia"]["sentido_p"] == "da referência para a rede do modelo"
    assert exchange["atual"]["sentido_q"] == "da referência para a rede do modelo"
    assert exchange["referencia"]["sentido_q"] == "da rede do modelo para a referência"
    assert exchange["delta_p_mw"] == pytest.approx(-599.09, abs=0.02)
    assert exchange["delta_q_mvar"] == pytest.approx(71.38, abs=0.02)
    json.dumps(context, allow_nan=False)


def test_explanation_distinguishes_missing_limits_from_missing_ac_results():
    net = load_case14()
    outage = ("trafo", 3)
    scenario = operating_case(net, outage=outage)
    assumptions = IllustrativeLimits(line_ka={0: 1.2}, bus_voltage_pu={0: (0.96, 1.08)})
    context = explanations.explanation_context(
        scenario, run_power_flow(scenario, assumptions), run_power_flow(net, assumptions),
        mode="Contingências N-1", scenario="Saída do transformador 7–8", demand_mw=259, outage=outage,
    )
    assert context["estado_fluxo_ac"] == "unsupplied island"
    assert context["barramentos_sem_alimentacao"] == ["B8"]
    assert context["resumo_eletrico"]["atual"] is None
    assert context["estado_fluxo_ac_referencia"] == "converged"
    first_bus = context["barramentos"][0]
    assert first_bus["limites_pu"] == [0.96, 1.08]
    assert first_bus["fonte_do_limite"] == "illustrative"
    assert first_bus["margem_superior_pu"] is None
    first_line, second_line = context["ramos"][:2]
    assert first_line["limite_aplicado"] == {"valor": 1.2, "unidade": "kA", "fonte": "illustrative"}
    assert first_line["carregamento_pct"] is None
    assert first_line["carregamento_referencia_pct"] is None
    assert context["intercambio_na_referencia"][0]["referencia"] is None
    assert second_line["limite_aplicado"] == {"valor": None, "unidade": "kA", "fonte": "missing"}
    json.dumps(context, allow_nan=False)


def test_openrouter_request_uses_free_model_and_sends_key_only_in_header(monkeypatch):
    def fake_request(request, timeout):
        assert request.full_url == explanations.ENDPOINT
        assert request.get_header("Authorization") == "Bearer test-token"
        assert timeout == 120
        body = json.loads(request.data)
        assert body["model"] == "baidu/ernie-5.5-flash-preview:free"
        assert body["max_tokens"] == 12288
        assert body["reasoning"] == {"exclude": True}
        assert json.loads(body["messages"][-1]["content"]) == {"consumo_programado_mw": 663.1}
        assert b"test-token" not in request.data
        return BytesIO(b'{"model":"free-test-model","choices":[{"message":{"content":"Resultado simulado."}}]}')

    monkeypatch.setattr(explanations, "urlopen", fake_request)
    assert explanations.explain_scenario("test-token", {"consumo_programado_mw": 663.1}) == (
        "Resultado simulado.", "free-test-model",
    )


def test_openrouter_rate_limit_reports_safe_message(monkeypatch):
    def limited(request, timeout):
        raise HTTPError(request.full_url, 429, "private provider message", None, None)

    monkeypatch.setattr(explanations, "urlopen", limited)
    with pytest.raises(explanations.ExplanationError, match="limite de pedidos"):
        explanations.explain_scenario("test-token", {})


def test_openrouter_key_reads_local_env_file(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    env_file = tmp_path / ".env"
    assert explanations.openrouter_key(env_file) == ""
    env_file.write_text('OPENROUTER_API_KEY="test-key"\n', encoding="utf-8-sig")
    assert explanations.openrouter_key(env_file) == "test-key"
    monkeypatch.setenv("OPENROUTER_API_KEY", "env-key")
    assert explanations.openrouter_key(env_file) == "env-key"

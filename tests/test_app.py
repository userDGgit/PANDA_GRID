from pathlib import Path

import pytest


def test_scenario_controls_share_the_operating_point():
    app_test = pytest.importorskip("streamlit.testing.v1").AppTest
    pytest.importorskip("plotly")
    app = app_test.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=60).run()
    app.number_input(key="demand_mw").set_value(450)
    app.number_input(key="solar_mw").set_value(550)
    app.selectbox(key="outage").select(("line", 233))
    next(button for button in app.button if button.label == "Avaliar N‑1").click().run()

    assert not app.exception
    assert any(len(table.value) == 28 and "assessment" in table.value for table in app.dataframe)
    assert app.session_state["n1_run_point"][1] == (122, 550)

    app.selectbox(key="outage").select(None).run()
    assert any("assessment" in table.value for table in app.dataframe)

    app.toggle(key="solar_enabled").set_value(False).run()
    assert not app.exception
    assert all("assessment" not in table.value for table in app.dataframe)
    assert app.number_input(key="demand_mw").value == 450
    assert app.number_input(key="solar_mw").value == 550


def test_solar_comparison_selects_a_prepared_scenario(monkeypatch):
    app_test = pytest.importorskip("streamlit.testing.v1").AppTest
    pytest.importorskip("plotly")
    app = app_test.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=60).run()
    app.number_input(key="solar_samples").set_value(5)
    app.number_input(key="solar_mw").set_value(425)
    next(button for button in app.button if button.label == "Comparar 4 cenários").click().run()

    assert not app.exception
    assert app.session_state["analysis_tab"] == "Solar"
    assert len(app.radio(key="solar_scenario").options) == 4
    assert app.radio(key="solar_point_3").options[:3] == ["0 MW", "200 MW", "400 MW"]

    def unexpected_solve(*args, **kwargs):
        pytest.fail("Selecting a prepared scenario should not run the AC solver")

    monkeypatch.setattr("gridscope.power_flow.run_power_flow", unexpected_solve)
    app.radio(key="solar_scenario").set_value(0).run()

    assert not app.exception
    assert app.selectbox(key="outage").value is None
    assert app.number_input(key="demand_mw").value == app.number_input(key="solar_demand_1").value
    assert app.number_input(key="solar_mw").value == 425

    app.radio(key="solar_point_0").set_value(400.0).run()
    assert not app.exception
    assert app.selectbox(key="outage").value is None
    assert app.number_input(key="solar_mw").value == 400
    assert app.selectbox(key="equipment").value == ("bus", 122)

    app.radio(key="solar_scenario").set_value(3).run()
    app.radio(key="solar_point_3_active").set_value(600.0).run()
    assert not app.exception
    assert app.number_input(key="demand_mw").value == app.number_input(key="solar_demand_2").value
    assert app.selectbox(key="outage").value == ("trafo", 538)
    assert app.number_input(key="solar_mw").value == 600
    assert any("Sobrecarga" in entry.value for entry in app.caption)


def test_solar_sweep_error_keeps_the_diagram_and_controls_available(monkeypatch):
    app_test = pytest.importorskip("streamlit.testing.v1").AppTest
    pytest.importorskip("plotly")

    def unavailable_sweep(net, bus, scales, outage, ceiling, samples):
        pytest.fail("The old sweep function should reject the new keyword before entering its body")

    monkeypatch.setattr("gridscope.studies.run_solar_screen", unavailable_sweep)
    app = app_test.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=60).run()
    app.number_input(key="solar_samples").set_value(3)
    next(button for button in app.button if button.label == "Comparar 4 cenários").click().run()

    assert not app.exception
    assert app.get("plotly_chart")
    assert app.number_input(key="demand_mw").value > 0
    assert any("A varredura solar falhou" in error.value for error in app.error)


def test_connection_study_reuses_the_dashboard_and_runs_on_request():
    app_test = pytest.importorskip("streamlit.testing.v1").AppTest
    pytest.importorskip("plotly")
    app = app_test.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=60).run()
    app.number_input(key="demand_mw").set_value(450)
    app.button(key="switch_connection_mode").click().run()

    assert not app.exception
    assert app.session_state["analysis_tab"] == "Estudo de ligação"
    assert app.selectbox(key="connection_operating_data").value == "Caso publicado"
    assert app.number_input(key="connection_demand_mw").value > 450
    assert app.selectbox(key="connection_outage").value == ("trafo", 538)
    assert any("fluxo na rede de 304" in element.proto.body for element in app.get("html"))
    assert not any("thermal_margin_pp" in table.value for table in app.dataframe)
    app.button(key="run_connection_study").click().run()

    assert not app.exception
    assert any(metric.label == "B239 a 600 MW · com redespacho" and metric.value == "236.9 MW"
               for metric in app.metric)
    assert any("thermal_margin_pp" in table.value and len(table.value) == 4 for table in app.dataframe)
    assert any("buses_without_reference" in table.value and len(table.value) == 6 for table in app.dataframe)
    chart, = app.get("plotly_chart")
    assert chart.proto.id.endswith("-topology")
    assert "106.1%" in chart.proto.spec
    assert len(app.get("download_button")) == 2

    app.selectbox(key="connection_outage").select_index(0).run()
    assert not app.exception
    assert app.selectbox(key="connection_outage").value is None
    assert "106.1%" not in app.get("plotly_chart")[0].proto.spec

    app.number_input(key="connection_demand_mw").set_value(5300).run()
    assert not app.exception
    assert not any("thermal_margin_pp" in table.value for table in app.dataframe)
    assert any(metric.label == "Carga programada" and metric.value == "5300.0 MW" for metric in app.metric)

    app.selectbox(key="connection_operating_data").select("24 horas ATTEST").run()
    assert not app.exception
    assert app.selectbox(key="connection_hour").value == 19
    app.selectbox(key="connection_hour").select(0).run()
    assert not app.exception
    assert any(field.label == "Carga da rede (MW)" and field.proto.disabled for field in app.number_input)
    assert app.button(key="run_connection_study").label == "Avaliar 24 horas"

    app.button(key="switch_connection_mode").click().run()
    assert not app.exception
    assert app.number_input(key="demand_mw").value == 450

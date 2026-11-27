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
    assert len(app.radio) == 2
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

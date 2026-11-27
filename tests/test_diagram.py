from collections import Counter

import pytest

from gridscope.network import load_case14
from gridscope.power_flow import run_power_flow
from gridscope.studies import operating_case


def test_diagram_labels_are_independent_of_selection():
    pytest.importorskip("plotly")
    from gridscope.diagram import network_diagram

    figure = network_diagram(load_case14(), result=None)
    expected = Counter(R=1, G=4, C=1)
    expected.update(f"B{number}" for number in range(1, 15))

    assert Counter(label.text for label in figure.layout.annotations) == expected
    assert all(label.captureevents is False for label in figure.layout.annotations)
    assert all(trace.text is None for trace in figure.data if trace.customdata is not None)


def test_outage_remains_selectable_and_unsupplied_bus_keeps_its_label():
    pytest.importorskip("plotly")
    from gridscope.diagram import OUTAGE, UNSUPPLIED, network_diagram

    original = load_case14()
    outage = ("trafo", 3)
    disconnected = operating_case(original, outage=outage)
    figure = network_diagram(disconnected, run_power_flow(disconnected), outage=outage)
    opened = next(trace for trace in figure.data
                  if trace.mode == "lines+markers" and tuple(trace.customdata[0]) == outage)
    assert opened.line.color == OUTAGE and opened.line.dash == "dash"
    assert next(annotation for annotation in figure.layout.annotations if annotation.text == "B8").font.color == UNSUPPLIED
    assert Counter(annotation.text for annotation in figure.layout.annotations)["G"] == 4


def test_diagram_reflects_load_solar_injection_and_voltage_of_active_scenario():
    pytest.importorskip("plotly")
    from gridscope.diagram import SOLAR, network_diagram

    original = load_case14()
    intact = network_diagram(original, run_power_flow(original))
    outage = ("trafo", 2)
    scenario = operating_case(original, 0.6, outage, (13, 40.0))
    result = run_power_flow(scenario)
    diagram = network_diagram(scenario, result, outage=outage, show_voltage=True)
    symbol = next(trace for trace in diagram.data if trace.name == "inverter" and trace.mode == "markers")
    assert tuple(symbol.customdata[0]) == ("bus", 13)
    assert any(trace.name == "inverter" and trace.line.color == SOLAR for trace in diagram.data)
    assert {"S", "40 MW", "B14", f'↑ {result.tables["bus"].at[13, "vm_pu"]:.3f} p.u.'} <= {
        annotation.text for annotation in diagram.layout.annotations
    }
    assert sum(label.text.endswith(" p.u.") for label in diagram.layout.annotations) == len(scenario.bus)

    def branch(figure):
        return next(trace for trace in figure.data if trace.mode == "lines+markers" and tuple(trace.customdata[0]) == ("line", 0))

    assert branch(diagram).line.width != branch(intact).line.width
    assert any("8.94 MW programados" in (trace.hovertemplate or "") for trace in diagram.data)
    assert original.sgen.empty and original.trafo.in_service.all()


def test_limit_badges_remain_visible_with_voltage_and_flow_labels_off():
    pytest.importorskip("plotly")
    from gridscope.constraints import IllustrativeLimits
    from gridscope.diagram import VIOLATION, network_diagram

    net = load_case14()
    limits = IllustrativeLimits(line_ka={0: 0.5}, bus_voltage_pu={0: (0.95, 1.05), 7: (1.095, 1.12)})
    result = run_power_flow(net, limits)
    figure = network_diagram(net, result, show_flow=False, show_voltage=False)
    badges = [label.text for label in figure.layout.annotations if label.name == "limit-violation"]
    wires = {tuple(trace.customdata[0]): trace for trace in figure.data
             if trace.mode == "lines+markers" and trace.name != "transformer"}

    assert {("bus", 0), ("bus", 7), ("line", 0)} <= {
        (issue.element, issue.index) for issue in result.violations
    }
    assert "↑ 1.060 p.u." in badges and "↓ 1.090 p.u." in badges
    for issue in result.violations:
        trace = wires[issue.element, issue.index]
        assert trace.line.color == VIOLATION
        assert f"Limite: {issue.limit:g}" in trace.hovertemplate
        if issue.element == "line":
            assert f"{issue.value:.1f}%" in badges

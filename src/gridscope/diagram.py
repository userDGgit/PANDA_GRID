"""Interactive single-line diagrams for the packaged networks."""

from collections import defaultdict
from math import atan2, ceil, cos, degrees, hypot, pi, sin, tau

import plotly.graph_objects as go
from pandapower.auxiliary import pandapowerNet

from .network import PORTUGAL_DEMO_CASE, PORTUGAL_TRANSMISSION_CASE
from .power_flow import PowerFlowResult
from .studies import BRANCH_TERMINALS, SOLAR_GENERATOR_TYPE, Branch, branch_connection

BACKGROUND = "#101C2D"
LINE = "#9FB8CB"
TRANSFORMER = "#F1BB86"
GENERATOR = "#8FDFC9"
LOAD = "#CDDCEB"
SHUNT = "#BEADF7"
SELECTED = "#F2F7FF"
VIOLATION = "#FF9D81"
OUTAGE = "#F887A8"
UNSUPPLIED = "#C2B2D6"
SOLAR = "#FBDC76"
BAR_HALF = 0.42
ENGLISH_LABELS = {
    "Linha": "Line", "Transformador": "Transformer", "Barramento": "Bus",
    "Fora de serviço na contingência": "Open in this contingency",
    "Sem alimentação": "Without a reference",
    "P nos terminais": "Terminal active power", "I máxima": "Peak current",
    "Sobrecarga": "Overload", "Referência": "Reference", "Gerador PV": "PV generator",
    "Ajuste de tensão": "Voltage setpoint", "Geração fixa (PQ)": "Fixed PQ generation",
    "programados": "scheduled", "Carga": "Load", "Condensador shunt": "Shunt capacitor",
    "Reator shunt": "Shunt reactor", "Impedância shunt": "Shunt impedance",
    "Potência reativa nominal": "Rated reactive power", "nominais": "nominal",
    "Tensão": "Voltage", "Carga programada": "Scheduled load",
    "Sobretensão": "Overvoltage", "Subtensão": "Undervoltage",
}

# Visual positions keyed by IEEE bus number. The electrical connections come from net.
BUS_POSITIONS = {
    1: (2, 10), 2: (8, 10), 3: (14, 10), 4: (14, 7), 5: (2, 7),
    6: (2, 2.8), 7: (11, 4.9), 8: (7.4, 4.9), 9: (14, 2.8),
    10: (10, 2.8), 11: (6, 2.8), 12: (2, 0.5), 13: (7, 0.5), 14: (14, 0.5),
}
PORTUGAL_DEMO_POSITIONS = {
    11: (2, 9), 9: (6, 9), 81: (10, 9), 79: (14, 9), 14: (18, 9),
    70: (6, 5.5), 13: (10, 5.5), 71: (14, 5.5), 98: (18, 5.5), 12: (14, 3.65),
    68: (6, 2), 97: (10, 2), 44: (14, 2), 7: (18, 2),
}
TRANSMISSION_POSITIONS = {
    239: (2, 8.2), 240: (2, 5.7), 100: (9.8, 7), 89: (9.8, 4.15),
    83: (17.5, 9.1), 82: (17.5, 5.25), 95: (26.6, 9.1), 99: (21.7, 7.2),
    85: (26.6, 5.25), 122: (17.5, 12.1), 43: (19.9, 2.2), 50: (11, 1),
    204: (15, 1), 119: (28.2, 2.9), 131: (2.2, 1.8),
}
PORTS = {
    (1, 2): (BAR_HALF, -BAR_HALF), (1, 5): (-0.16, -0.16),
    (2, 3): (BAR_HALF, -BAR_HALF), (2, 4): (0.19, -0.27), (2, 5): (-0.19, 0.28),
    (3, 4): (0.16, 0.16), (4, 5): (-BAR_HALF, BAR_HALF),
    (4, 7): (-0.13, 0.12), (4, 9): (0.17, 0.17), (5, 6): (0.16, 0.16),
    (6, 11): (BAR_HALF, -BAR_HALF), (6, 12): (-0.12, -0.12), (6, 13): (0.19, -0.18),
    (7, 8): (-BAR_HALF, BAR_HALF), (7, 9): (0.26, -0.22),
    (9, 10): (-BAR_HALF, BAR_HALF), (9, 14): (0, 0), (10, 11): (-BAR_HALF, BAR_HALF),
    (12, 13): (BAR_HALF, -BAR_HALF), (13, 14): (BAR_HALF, -BAR_HALF),
}
LABEL_OFFSETS = {4: 0.75, 9: 0.76, 13: 0.65, 14: 0.65}
HIGH_VOLTAGE = "#65E1C6"
MEDIUM_VOLTAGE = "#A9B4FF"
LOW_VOLTAGE = "#81B8FF"
TRANSMISSION_VOLTAGE_COLORS = {400: HIGH_VOLTAGE, 220: MEDIUM_VOLTAGE, 63: LOW_VOLTAGE}
PARALLEL_BUS_HALF = {83: 1.12, 122: 1.12}

SHUNT_TERMINAL = (
    ((0, 0.30), (0, 0.43)), ((-0.23, 0.43), (0.23, 0.43)),
    ((-0.14, 0.52), (0.14, 0.52)), ((-0.06, 0.61), (0.06, 0.61)),
)
DEVICE_PATHS = {
    "capacitor": (
        ((0, -0.31), (0, -0.12)), ((-0.30, -0.12), (0.30, -0.12)),
        ((-0.30, 0.12), (0.30, 0.12)), ((0, 0.12), (0, 0.30)), *SHUNT_TERMINAL,
    ),
    "reactor": (
        tuple((0.20 * sin(pi * step / 8), -0.30 + 0.20 * (turn + (1 - cos(pi * step / 8)) / 2))
              for turn in range(3) for step in range(9)), *SHUNT_TERMINAL,
    ),
    "impedance": (
        ((-0.20, -0.31), (0.20, -0.31), (0.20, 0.30), (-0.20, 0.30), (-0.20, -0.31)), *SHUNT_TERMINAL,
    ),
    "inverter": (
        ((-0.52, -0.38), (0.52, -0.38), (0.52, 0.38), (-0.52, 0.38), (-0.52, -0.38), (0.52, 0.38)),
        ((-0.35, 0.05), (-0.13, 0.05)), ((-0.35, 0.16), (-0.13, 0.16)),
        tuple((0.10 + 0.30 * step / 12, -0.18 + 0.068 * sin(tau * step / 12)) for step in range(13)),
    ),
}


def nominal_voltage_color(kv: float) -> str:
    if kv in TRANSMISSION_VOLTAGE_COLORS:
        return TRANSMISSION_VOLTAGE_COLORS[kv]
    return HIGH_VOLTAGE if kv >= 60 else MEDIUM_VOLTAGE if kv >= 12 else LOW_VOLTAGE


def shunt_reactive_power(net):
    active = net.shunt.loc[net.shunt.in_service]
    return (active.q_mvar * active.step).groupby(active.bus).sum()


def _radial_positions(net):
    neighbors = defaultdict(list)
    for kind, terminals in BRANCH_TERMINALS.items():
        for first, second in net[kind][list(terminals)].itertuples(index=False, name=None):
            neighbors[first].append(second)
            neighbors[second].append(first)

    visited = set()

    def place(bus):
        visited.add(bus)
        descendants = {}
        bottom = {}
        child_rows = []
        for child in sorted(neighbors[bus]):
            if child in visited:
                continue
            subtree = place(child)
            top = {}
            for depth, row in subtree.values():
                top[depth] = min(top.get(depth, row), row)
            # Pack siblings using the rows they occupy at each depth.
            offset = max((bottom[depth] + 1 - row for depth, row in top.items() if depth in bottom), default=0)
            for node, (depth, row) in subtree.items():
                row += offset
                descendants[node] = (depth + 1, row)
                bottom[depth] = max(bottom.get(depth, row), row)
            child_rows.append(offset)
        center = (child_rows[0] + child_rows[-1]) / 2 if child_rows else 0
        positions = {node: (depth, row - center) for node, (depth, row) in descendants.items()}
        positions[bus] = (0, 0)
        return positions

    positions = {}
    next_row = 0.0
    for bus in (*net.ext_grid.bus, *net.bus.index):
        if bus not in visited:
            component = place(bus)
            shift = next_row - min(row for _, row in component.values())
            for node, (depth, row) in component.items():
                positions[int(net.bus.at[node, "name"])] = (depth * 2.3, -(row + shift))
            next_row = max(row for _, row in component.values()) + shift + 2
    return positions


def _draw_branch(figure, first, second, key, hover, powers, show_flow, opened, state_color, flow_scale, arrow_size,
                 offset=0):
    kind, _ = key
    transformer = kind == "trafo"
    color = state_color or (TRANSFORMER if transformer else LINE)
    dash, width = "solid", 1.65
    if powers:
        width += min(max(abs(power) for power in powers) / flow_scale, 2.25)
    if opened:
        color, dash, width = OUTAGE, "dash", 2.5
    x0, y0 = first
    dx, dy = second[0] - x0, second[1] - y0
    length = hypot(dx, dy)
    normal_x, normal_y = -dy * offset / length, dx * offset / length

    bend = 0.23

    def point(t):
        separation = min(t / bend, 1, (1 - t) / bend)
        return x0 + dx * t + normal_x * separation, y0 + dy * t + normal_y * separation

    # Transparent hit targets along the wire make the full branch easy to select.
    samples = ceil(length / 0.22)
    fractions = sorted({step / samples for step in range(samples + 1)} | {bend, 1 - bend})
    points = [point(t) for t in fractions]
    if transformer:
        half_symbol = min(0.55, 0.25 * length)
        half_gap = half_symbol / length
        left, right = 0.5 - half_gap, 0.5 + half_gap
        points = [point(t) for t in fractions if t < left]
        points += [point(left), (None, None), point(right)]
        points += [point(t) for t in fractions if t > right]
    xs, ys = zip(*points, strict=True)
    figure.add_scatter(
        x=xs, y=ys, mode="lines+markers", customdata=[key] * len(xs),
        line=dict(color=color, width=width, dash=dash),
        marker=dict(size=14, color="rgba(0,0,0,0)"), hovertemplate=hover, showlegend=False,
    )
    if transformer:
        radius = 0.61 * half_symbol
        separation = 0.39 * half_gap
        rings = []
        for center in (0.5 - separation, 0.5 + separation):
            x, y = point(center)
            rings.extend((x + radius * cos(tau * step / 32), y + radius * sin(tau * step / 32))
                         for step in range(33))
            rings.append((None, None))
        xs, ys = zip(*rings, strict=True)
        figure.add_scatter(x=xs, y=ys, mode="lines+markers", name="transformer", customdata=[key] * len(xs),
                           line=dict(color=color, width=1.65), marker=dict(size=9, color="rgba(0,0,0,0)"),
                           hovertemplate=hover, showlegend=False)
    minimum_flow = flow_scale / 7000
    if show_flow and powers and min(powers) < -minimum_flow and max(powers) > minimum_flow:
        forward = powers[0] > 0
        fraction = 0.81 if transformer else 0.70
        fraction = fraction if forward else 1 - fraction
        x, y = point(fraction)
        before, after = point(fraction - 0.005), point(fraction + 0.005)
        angle = degrees(atan2(after[0] - before[0], after[1] - before[1])) + (0 if forward else 180)
        figure.add_scatter(
            x=[x], y=[y], mode="markers", customdata=[key],
            marker=dict(size=arrow_size, symbol="triangle-up", angle=angle, color=SELECTED),
            hovertemplate=hover, showlegend=False,
        )


def _draw_device(figure, start, end, key, label, symbol, color, hover):
    x, y = end
    paths = DEVICE_PATHS.get(symbol)
    lead = 0.38 if symbol == "inverter" else 0.30 if paths else 0
    direction = 1 if y > start[1] else -1
    figure.add_scatter(
        x=[start[0], x, x], y=[start[1], start[1], y - direction * lead], mode="lines",
        line=dict(color=color, width=1.5), hoverinfo="skip", showlegend=False,
    )
    if paths:
        xs, ys = [], []
        for path in paths:
            xs.extend([x + dx for dx, _ in path] + [None])
            ys.extend([y + direction * dy for _, dy in path] + [None])
        figure.add_scatter(x=xs, y=ys, mode="lines", name=symbol, line=dict(color=color, width=1.6),
                           hoverinfo="skip", showlegend=False)
    marker = dict(size=19, color="rgba(0,0,0,0)")
    if symbol == "circle":
        marker = dict(size=18, symbol=symbol, color=BACKGROUND, line=dict(color=color, width=1.65))
    elif symbol == "triangle-down":
        marker = dict(size=12, symbol=symbol, color=color)
    figure.add_scatter(
        x=[x], y=[y], mode="markers", name=symbol, customdata=[key], marker=marker,
        selected=dict(marker=dict(size=marker["size"], opacity=1)), unselected=dict(marker=dict(opacity=1)),
        hovertemplate=hover, showlegend=False,
    )
    if label:
        # The symbol stays clickable while its letter is drawn on the annotation layer.
        figure.add_annotation(
            x=x + (0.62 if symbol == "inverter" else 0.33 if paths else 0), y=y,
            xref="x", yref="y", text=label, xanchor="left" if paths else "center",
            font=dict(size=10, color=color, weight=600), showarrow=False, captureevents=False,
        )


def network_diagram(
    net: pandapowerNet, result: PowerFlowResult | None, show_flow: bool = True, outage: Branch | None = None,
    *, show_voltage: bool = False, english: bool = False,
) -> go.Figure:
    labels = ENGLISH_LABELS if english else {}

    def text(label):
        return labels.get(label, label)

    figure = go.Figure()
    tables = result.tables if result and result.summary is not None else {}
    names = net.bus.name.astype(int)
    ieee = net.name == "case14"
    portugal_demo = net.name == PORTUGAL_DEMO_CASE
    transmission = net.name == PORTUGAL_TRANSMISSION_CASE
    compact = ieee or portugal_demo or transmission
    if ieee:
        positions = BUS_POSITIONS
    elif portugal_demo:
        positions = PORTUGAL_DEMO_POSITIONS
    elif transmission:
        positions = TRANSMISSION_POSITIONS
    else:
        positions = _radial_positions(net)
    flow_scale = 90 if transmission else 35 if ieee else 0.3
    arrow_size = 10 if compact else 7
    violations = {issue.index: issue.constraint for issue in result.violations if issue.element == "bus"} if tables else {}
    overloads = {(issue.element, issue.index) for issue in result.violations if issue.constraint == "overload"} if tables else set()
    unsupplied = set(result.topology.unsupplied_buses) if result else set()

    parallel = defaultdict(list)
    for kind, terminals in BRANCH_TERMINALS.items():
        for index, a, b in net[kind][list(terminals)].itertuples():
            if net[kind].at[index, "in_service"] or (kind, index) == outage:
                parallel[tuple(sorted((a, b)))].append((kind, index))
    # Route each parallel circuit separately so one opening leaves the others visible.
    offsets = {key: (position - (len(group) - 1) / 2) * 0.9
               for group in parallel.values() for position, key in enumerate(group)}

    for kind, label, p_columns, i_columns in (
        ("line", "Linha", ("p_from_mw", "p_to_mw"), ("i_from_ka", "i_to_ka")),
        ("trafo", "Transformador", ("p_hv_mw", "p_lv_mw"), ("i_hv_ka", "i_lv_ka")),
    ):
        for index, row in net[kind].iterrows():
            key = (kind, index)
            opened = key == outage
            if not row.in_service and not opened:
                continue
            first, second = (row[terminal] for terminal in BRANCH_TERMINALS[kind])
            isolated = first in unsupplied and second in unsupplied
            a, b = names.at[first], names.at[second]
            x0, y0 = positions[a]
            x1, y1 = positions[b]
            ports = (PORTS[(a, b)] if (a, b) in PORTS else PORTS[(b, a)][::-1]) if ieee else (0, 0)
            hover = f"<b>{text(label)} {branch_connection(net, key)}</b>"
            powers = None
            if opened:
                hover += f"<br>{text('Fora de serviço na contingência')}"
            elif isolated:
                hover += f"<br>{text('Sem alimentação')}"
            elif kind in tables and index in tables[kind].index:
                solved = tables[kind].loc[index]
                powers = tuple(float(solved[column]) for column in p_columns)
                current = max(solved[column] for column in i_columns)
                hover += (f"<br>{text('P nos terminais')}: {powers[0]:z.4f} / {powers[1]:z.4f} MW"
                          f"<br>{text('I máxima')}: {current:.4f} kA")
                if key in overloads:
                    hover += f"<br>{text('Sobrecarga')}: {solved.loading_percent:.1f}%"
            offset = offsets[key] if a < b else -offsets[key]
            if transmission and a in PARALLEL_BUS_HALF and b in PARALLEL_BUS_HALF:
                port = -offset if y1 > y0 else offset
                ports, offset = (port, port), 0
            state_color = UNSUPPLIED if isolated else VIOLATION if key in overloads else None
            _draw_branch(figure, (x0 + ports[0], y0), (x1 + ports[1], y1), key,
                         hover + "<extra></extra>", powers, show_flow, opened, state_color, flow_scale, arrow_size,
                         offset)

    active_load = net.load.loc[net.load.in_service]
    demand = (active_load.p_mw * active_load.scaling).groupby(active_load.bus).sum()
    slack = net.ext_grid.loc[net.ext_grid.in_service].groupby("bus").vm_pu.first()
    generators = net.gen.loc[net.gen.in_service].groupby("bus").vm_pu.first()
    shunts = shunt_reactive_power(net)
    fixed_generation = net.sgen.loc[net.sgen.in_service]
    solar = fixed_generation.loc[fixed_generation.type.eq(SOLAR_GENERATOR_TYPE)]
    injection = (solar.p_mw * solar.scaling).groupby(solar.bus).sum()
    scheduled = fixed_generation.loc[~fixed_generation.type.eq(SOLAR_GENERATOR_TYPE)]
    fixed_mw = (scheduled.p_mw * scheduled.scaling).groupby(scheduled.bus).sum()
    for index, number in names.items():
        x, y = positions[number]
        key = ("bus", index)
        bar_half = PARALLEL_BUS_HALF.get(number, BAR_HALF) if transmission else BAR_HALF
        if index in slack or index in generators:
            label = "R" if index in slack else "G"
            description = "Referência" if index in slack else "Gerador PV"
            setpoint = slack[index] if index in slack else generators[index]
            port = x - 0.24 if ieee and number == 6 else x
            generator_offset = -0.95
            if transmission:
                generator_offset = 1.95 if number == 119 else -1.95
            end = (port, y + 0.82) if ieee else (x + generator_offset, y + 0.62)
            _draw_device(figure, (port, y), end, key, label, "circle", GENERATOR,
                         f"{text(description)} · B{number}<br>{text('Ajuste de tensão')}: {setpoint:.3f} p.u.<extra></extra>")
        elif index in fixed_mw:
            _draw_device(figure, (x - bar_half, y), (x - 0.92, y + 0.47), key, "G", "circle", GENERATOR,
                         f"{text('Geração fixa (PQ)')} · B{number}<br>{fixed_mw[index]:g} MW {text('programados')}<extra></extra>")
        if index in demand:
            port = x - 0.29 if ieee and number == 3 else x + 0.23
            end = (port, y - 0.76) if ieee else (x + 0.90, y - 0.50)
            if ieee and number in (4, 5, 6, 9):
                side = -1 if number in (5, 6) else 1
                port, end = x + side * BAR_HALF, (x + side * 0.97, y - 0.73)
            magnitude = f"{demand[index]:.2f} MW" if ieee or transmission else f"{1000 * demand[index]:.2f} kW"
            _draw_device(figure, (port, y), end, key, "", "triangle-down", LOAD,
                         f"{text('Carga')} · {text('Barramento')} {number}<br>{magnitude} {text('programados')}<extra></extra>")
        if index in shunts:
            end = (x + 1.52, y - 0.71) if ieee else (x + 1.18, y - 0.68)
            if transmission and number == 89:
                end = (x + 1.85, y - 0.57)
            port = x + bar_half if end[0] > x else x - bar_half
            q = shunts.at[index]
            if q < 0:
                label, symbol, description = "C", "capacitor", "Condensador shunt"
            elif q > 0:
                label, symbol, description = "L", "reactor", "Reator shunt"
            else:
                label, symbol, description = "Z", "impedance", "Impedância shunt"
            _draw_device(figure, (port, y), end, key, label, symbol, SHUNT,
                         f"{text(description)} · B{number}<br>{text('Potência reativa nominal')}: {abs(q):g} MVAr<extra></extra>")
        if index in injection:
            mw = injection[index]
            rise = 1.43 if number == 9 else 0.80 if y == 10 else 1.02
            if transmission and number == 119:
                rise = 1.95
            end = (x + (1.68 if transmission else 1.30), y + rise)
            _draw_device(figure, (x + bar_half, y), end, key, "S", "inverter", SOLAR,
                         f"Solar · B{number}<br>{mw:g} MW {text('programados')}<extra></extra>")
            figure.add_annotation(x=end[0], y=end[1], yshift=15, text=f"{mw:g} MW", showarrow=False,
                                  font=dict(size=11, color=SOLAR), captureevents=False)

        nominal = net.bus.at[index, "vn_kv"]
        color = nominal_voltage_color(nominal)
        condition = violations.get(index)
        label_color = "#E7F0FA"
        if condition:
            color = label_color = VIOLATION
        if index in unsupplied:
            color = label_color = UNSUPPLIED
        hover = f"<b>{text('Barramento')} {number}</b><br>{nominal:g} kV {text('nominais')}"
        if "bus" in tables:
            hover += f"<br>{text('Tensão')}: {tables['bus'].at[index, 'vm_pu']:.5f} p.u."
        if index in demand:
            hover += f"<br>{text('Carga programada')}: {demand[index]:.4f} MW"
        if condition:
            hover += f"<br>{text('Sobretensão' if condition == 'overvoltage' else 'Subtensão')}"
        if index in unsupplied:
            hover += f"<br>{text('Sem alimentação')}"

        figure.add_scatter(
            x=[x - bar_half, x, x + bar_half], y=[y, y, y], mode="lines+markers", customdata=[key] * 3,
            line=dict(color=color, width=6 if compact else 4), marker=dict(size=19, color="rgba(0,0,0,0)"),
            hovertemplate=hover + "<extra></extra>", showlegend=False,
        )
        # Keep bus labels outside Plotly's selectable traces.
        label_x = x + LABEL_OFFSETS.get(number, -0.61) if ieee else x
        label_y = y + 0.30 if ieee else y
        label_size = 14 if compact else 9
        label_direction = -1 if transmission and number in (43, 50, 83, 85) else 1
        label_shift = 17 if transmission and number == 89 else 0
        figure.add_annotation(
            x=label_x, y=label_y, xref="x", yref="y", text=f"B{number}",
            xshift=label_shift, yshift=label_direction * (0 if ieee else 12 if compact else 7),
            font=dict(size=label_size, color=label_color, weight=650), showarrow=False, captureevents=False,
        )
        if show_voltage and "bus" in tables:
            figure.add_annotation(
                x=label_x, y=label_y, yshift=label_direction * (25 if compact and not ieee else 16),
                xshift=-13 if ieee and number == 6 else label_shift,
                text=f"{tables['bus'].at[index, 'vm_pu']:.3f}", showarrow=False, captureevents=False,
                font=dict(size=10, color=label_color),
            )

    xs, ys = zip(*positions.values(), strict=True)
    side_padding = 2.7 if transmission else 2.0
    x_range = [0.55, 16.25] if ieee else [min(xs) - side_padding, max(xs) + side_padding]
    y_range = [-0.63, 11.28] if ieee else [min(ys) - 1.5, max(ys) + (2.0 if transmission else 1.65)]
    figure.update_layout(
        height=540, margin=dict(l=12, r=12, t=14, b=14),
        paper_bgcolor=BACKGROUND, plot_bgcolor=BACKGROUND, font=dict(color="#E7F0FA", size=13),
        xaxis=dict(visible=False, range=x_range, constrain="domain"),
        yaxis=dict(visible=False, range=y_range, scaleanchor="x", constrain="domain"),
        hoverlabel=dict(bgcolor="#192A3E", font_color="#E7F0FA", bordercolor="#48627D"),
        clickmode="event+select", dragmode="pan", hovermode="closest", uirevision=f"{net.name}-single-line",
    )
    figure.update_traces(
        selected=dict(marker=dict(color=SELECTED, size=8, opacity=1)),
        unselected=dict(marker=dict(opacity=1)),
        selector=lambda trace: trace.customdata is not None and trace.selected.marker.size is None,
    )
    return figure


def highlight_equipment(figure: go.Figure, selected: tuple[str, int]) -> None:
    """Mark an equipment selected outside the chart on its busbar or wire."""
    for trace in figure.select_traces(selector={"mode": "lines+markers"}):
        if trace.name == "transformer":
            continue
        center = len(trace.x) // 2
        if trace.x[center] is None:
            center -= 1
        trace.selectedpoints = [center] if tuple(trace.customdata[0]) == selected else None

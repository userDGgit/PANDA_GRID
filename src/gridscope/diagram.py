"""Interactive single-line diagrams for the packaged networks."""

from collections import defaultdict
from math import atan2, ceil, cos, degrees, hypot, isfinite, pi, sin, tau

import plotly.graph_objects as go
from pandapower.auxiliary import pandapowerNet

from .network import PORTUGAL_DEMO_CASE, PORTUGAL_TRANSMISSION_CASE
from .power_flow import POWER_COLUMNS, PowerFlowResult
from .studies import BRANCH_TERMINALS, SOLAR_GENERATOR_TYPE, Branch, branch_connection

BACKGROUND = "#0B1423"
LINE = "#9FB8CB"
LINE_LOADING = "#69C4F7"
TRANSFORMER = "#F1BB86"
GENERATOR = "#8FDFC9"
LOAD = "#CDDCEB"
SHUNT = "#BEADF7"
SELECTED = "#F2F7FF"
VIOLATION = "#FF7B72"
OUTAGE = "#F887A8"
UNSUPPLIED = "#C2B2D6"
SOLAR = "#FBDC76"
BAR_HALF = 0.42
ENGLISH_LABELS = {
    "Linha": "Line", "Transformador": "Transformer", "Barramento": "Bus",
    "Fora de serviço na contingência": "Open in this contingency",
    "Sem referência": "Without a reference",
    "P nos terminais": "Terminal active power", "I máxima": "Peak current",
    "Carregamento": "Loading", "Sobrecarga": "Overload", "Referência": "Reference", "Gerador PV": "PV generator",
    "Ajuste de tensão": "Voltage setpoint", "Geração fixa (PQ)": "Fixed PQ generation",
    "programados": "scheduled", "Carga": "Load", "Condensador shunt": "Shunt capacitor",
    "Reator shunt": "Shunt reactor", "Impedância shunt": "Shunt impedance",
    "Potência reativa nominal": "Rated reactive power", "nominais": "nominal",
    "Tensão": "Voltage", "Carga programada": "Scheduled load",
    "Sobretensão": "Overvoltage", "Subtensão": "Undervoltage", "Limite": "Limit",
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
    122: (16.5, 14),
    239: (1.4, 10.2), 100: (8.2, 10.2), 83: (16.5, 10.2), 95: (24.5, 10.2),
    99: (20.5, 7.75),
    240: (1.4, 5.3), 89: (8.2, 5.3), 82: (16.5, 5.3), 85: (24.5, 5.3),
    131: (2.4, 0.7), 50: (9.45, 0.7), 204: (12.8, 0.7), 43: (16, 0.7), 119: (22.2, 0.7),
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
TRANSMISSION_BAR_HALF = {
    43: 1.65, 50: 1.8, 82: 2.5, 83: 1.95, 85: 1.35, 89: 2.55, 95: 1.45, 99: 0.7,
    100: 1.8, 119: 1.85, 122: 1.95, 131: 1.95, 204: BAR_HALF, 239: 1.5, 240: 1.5,
}
# Offsets from each bus center, in the order of the bus numbers in the key.
TRANSMISSION_PORTS = {
    (43, 82): (0, -1.5), (50, 89): (0, 1.25), (82, 100): (-1.10, 0.85),
    (82, 119): (1.3, 0), (83, 99): (1.15, -0.55), (83, 122): (0, 0),
    (85, 95): (-0.15, -0.15), (85, 99): (-0.9, 0.55), (89, 100): (0, 0),
    (89, 131): (-1.35, 0.45), (100, 240): (-1.10, 1.05),
}
# Leave a free connection for the optional inverter at every bus.
TRANSMISSION_SOLAR_PORTS = {
    43: (-1.6, -1.3), 50: (1.7, -1.3), 82: (2.35, 1.35), 83: (-1.85, -1.35),
    85: (-1.15, -1.3), 89: (2.45, 1.4), 95: (-1.35, 1.2), 99: (-0.65, -1.0),
    100: (1.75, 1.2), 119: (-1.75, -1.3), 122: (1.85, 1.2), 131: (-1.85, -1.3),
    204: (0, -1.3), 239: (0, -1.2), 240: (0, -1.2),
}
TRANSMISSION_LABEL_OFFSETS = {85: 1.1, 89: 0.85, 95: 0.45, 99: 0.35, 239: 0.25, 240: 0.25}
TRANSMISSION_LABELS_BELOW = {43, 50, 83, 119, 131}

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


def _transmission_layout(viewport, margin):
    xs, ys = zip(*TRANSMISSION_POSITIONS.values(), strict=True)
    left, bottom = min(xs), min(ys)
    width, height = max(xs) - left, max(ys) - bottom
    x_padding, bottom_padding, top_padding = 2, 3.35, 2.3
    spread_x = spread_y = 1
    if viewport:
        plot_width = viewport[0] - margin["l"] - margin["r"]
        plot_height = viewport[1] - margin["t"] - margin["b"]
        if plot_width > 0 and plot_height > 0:
            ratio = plot_width / plot_height
            spread_x = min(2.6, max(1, (ratio * (height + bottom_padding + top_padding) - 2 * x_padding) / width))
            spread_y = min(1.8, max(1, ((width + 2 * x_padding) / ratio - bottom_padding - top_padding) / height))
    # Spread the buses while keeping the local geometry of each symbol unchanged.
    positions = {bus: (left + (x - left) * spread_x, bottom + (y - bottom) * spread_y)
                 for bus, (x, y) in TRANSMISSION_POSITIONS.items()}
    return (positions, [left - x_padding, left + width * spread_x + x_padding],
            [bottom - bottom_padding, bottom + height * spread_y + top_padding])


def _draw_violation_badge(annotations, x, y, label, *, xshift=0, yshift=0):
    annotations.append(dict(
        name="limit-violation", x=x, y=y, text=label, xshift=xshift, yshift=yshift, showarrow=False, captureevents=False,
        bgcolor="#38232D", bordercolor=VIOLATION, borderwidth=1, borderpad=1,
        font=dict(size=10, color=VIOLATION, weight=700),
    ))


def _draw_line_loading(shapes, x, y, loading, color):
    radius = 8
    anchor = dict(xref="x", yref="y", xsizemode="pixel", ysizemode="pixel", xanchor=x, yanchor=y)
    shapes.append(dict(type="circle", x0=-radius, y0=-radius, x1=radius, y1=radius, **anchor,
                       fillcolor=color if loading >= 100 else BACKGROUND, line=dict(color=color, width=1)))
    if 0 < loading < 100:
        sweep = tau * loading / 100
        steps = ceil(32 * loading / 100)
        arc = " ".join(f"L {radius * sin(sweep * i / steps):.3f},{radius * cos(sweep * i / steps):.3f}"
                       for i in range(steps + 1))
        shapes.append(dict(type="path", path=f"M 0,0 {arc} Z", **anchor, fillcolor=color, line=dict(width=0)))


def _draw_branch(traces, annotations, shapes, first, second, key, hover, powers, show_flow, opened,
                 state_color, flow_scale, arrow_size, offset=0, *, loading=None, overload=None, badge_position=0.5):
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

    if overload:
        label = f"{overload.value:.1f}%" if round(overload.value, 1) > overload.limit else f"&gt;{overload.limit:g}%"
        horizontal = abs(dx) > abs(dy)
        _draw_violation_badge(annotations, *point(badge_position), label,
                              xshift=29 if loading is not None and not horizontal else 0,
                              yshift=(17 if loading is not None else 13) if horizontal else 0)

    # Transparent hit targets along the wire make the full branch easy to select.
    samples = ceil(length / 0.22)
    fractions = {step / samples for step in range(samples + 1)} | {bend, 1 - bend}
    if loading is not None:
        fractions.add(0.5)
        _draw_line_loading(shapes, *point(0.5), loading, VIOLATION if overload else LINE_LOADING)
    fractions = sorted(fractions)
    points = [point(t) for t in fractions]
    if transformer:
        half_symbol = min(0.55, 0.25 * length)
        half_gap = half_symbol / length
        left, right = 0.5 - half_gap, 0.5 + half_gap
        points = [point(t) for t in fractions if t < left]
        points += [point(left), (None, None), point(right)]
        points += [point(t) for t in fractions if t > right]
    xs, ys = zip(*points, strict=True)
    traces.append(dict(
        x=xs, y=ys, mode="lines+markers", customdata=[key] * len(xs),
        line=dict(color=color, width=width, dash=dash),
        marker=dict(size=18 if loading is not None else 14, color="rgba(0,0,0,0)"),
        hovertemplate=hover, showlegend=False,
    ))
    if loading is not None:
        traces[-1].update(selected=dict(marker=dict(color=SELECTED, size=21, opacity=1)),
                          unselected=dict(marker=dict(opacity=1)))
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
        traces.append(dict(x=xs, y=ys, mode="lines+markers", name="transformer", customdata=[key] * len(xs),
                           line=dict(color=color, width=1.65), marker=dict(size=9, color="rgba(0,0,0,0)"),
                           hovertemplate=hover, showlegend=False))
    minimum_flow = flow_scale / 7000
    if show_flow and powers and min(powers) < -minimum_flow and max(powers) > minimum_flow:
        forward = powers[0] > 0
        fraction = 0.81 if transformer else 0.70
        fraction = fraction if forward else 1 - fraction
        if overload and abs(fraction - badge_position) < 0.15:
            fraction = 1 - fraction
        x, y = point(fraction)
        before, after = point(fraction - 0.005), point(fraction + 0.005)
        angle = degrees(atan2(after[0] - before[0], after[1] - before[1])) + (0 if forward else 180)
        traces.append(dict(
            x=[x], y=[y], mode="markers", customdata=[key],
            marker=dict(size=arrow_size, symbol="triangle-up", angle=angle, color=SELECTED),
            hovertemplate=hover, showlegend=False,
        ))


def _draw_device(traces, annotations, start, end, key, label, symbol, color, hover, *, label_side=1, power=None,
                 power_shift=0):
    x, y = end
    paths = DEVICE_PATHS.get(symbol)
    lead = 0.38 if symbol == "inverter" else 0.30 if paths else 0
    direction = 1 if y > start[1] else -1
    traces.append(dict(
        x=[start[0], x, x], y=[start[1], start[1], y - direction * lead], mode="lines",
        line=dict(color=color, width=1.5), hoverinfo="skip", showlegend=False,
    ))
    if paths:
        xs, ys = [], []
        for path in paths:
            xs.extend([x + dx for dx, _ in path] + [None])
            ys.extend([y + direction * dy for _, dy in path] + [None])
        traces.append(dict(x=xs, y=ys, mode="lines", name=symbol, line=dict(color=color, width=1.6),
                           hoverinfo="skip", showlegend=False))
    marker = dict(size=19, color="rgba(0,0,0,0)")
    if symbol == "circle":
        marker = dict(size=18, symbol=symbol, color=BACKGROUND, line=dict(color=color, width=1.65))
    elif symbol == "triangle-down":
        marker = dict(size=12, symbol=symbol, color=color)
    traces.append(dict(
        x=[x], y=[y], mode="markers", name=symbol, customdata=[key], marker=marker,
        selected=dict(marker=dict(size=marker["size"], opacity=1)), unselected=dict(marker=dict(opacity=1)),
        hovertemplate=hover + (f"<br>{power}" if power else "") + "<extra></extra>", showlegend=False,
    ))
    if label:
        # The symbol stays clickable while its letter is drawn on the annotation layer.
        label_offset = 0.62 if symbol == "inverter" else 0.33 if paths else 0
        annotations.append(dict(
            x=x + label_side * label_offset, y=y, xref="x", yref="y", text=label,
            xanchor=("left" if label_side > 0 else "right") if paths else "center",
            font=dict(size=10, color=color, weight=600), showarrow=False, captureevents=False,
        ))
    if power:
        inverter = symbol == "inverter"
        side = "left" if label_side > 0 else "right"
        annotations.append(dict(
            name="device-power", x=x, y=y, text=power,
            xshift=0 if inverter else (-7 if power_shift else 12) * label_side, yshift=power_shift,
            xanchor="center" if inverter else side, align=side,
            font=dict(size=10, color=color), showarrow=False, captureevents=False,
        ))


def _bus_powers(solved, devices):
    return solved[POWER_COLUMNS].groupby(devices.bus).sum()


def network_diagram(
    net: pandapowerNet, result: PowerFlowResult | None, show_flow: bool = True, outage: Branch | None = None,
    *, show_voltage: bool = False, english: bool = False, viewport: tuple[int, int] | None = None,
) -> go.Figure:
    labels = ENGLISH_LABELS if english else {}

    def text(label):
        return labels.get(label, label)

    traces, annotations, shapes = [], [], []
    tables = result.tables if result and result.summary is not None else {}
    names = net.bus.name.astype(int)
    ieee = net.name == "case14"
    portugal_demo = net.name == PORTUGAL_DEMO_CASE
    transmission = net.name == PORTUGAL_TRANSMISSION_CASE
    compact = ieee or portugal_demo or transmission
    margin = dict(l=12, r=12, t=22 if transmission else 14, b=14)
    if ieee:
        positions = BUS_POSITIONS
    elif portugal_demo:
        positions = PORTUGAL_DEMO_POSITIONS
    elif transmission:
        positions, x_range, y_range = _transmission_layout(viewport, margin)
    else:
        positions = _radial_positions(net)
    bar_halves = TRANSMISSION_BAR_HALF if transmission else dict.fromkeys(positions, BAR_HALF)
    flow_scale = 90 if transmission else 35 if ieee else 0.3
    arrow_size = 10 if compact else 7
    violations = {(issue.element, issue.index): issue for issue in result.violations} if tables else {}
    unsupplied = set(result.topology.unsupplied_buses) if result else set()

    parallel = defaultdict(list)
    for kind, terminals in BRANCH_TERMINALS.items():
        for index, a, b in net[kind][list(terminals)].itertuples():
            if net[kind].at[index, "in_service"] or (kind, index) == outage:
                parallel[tuple(sorted((a, b)))].append((kind, index))
    # Route each parallel circuit separately so one opening leaves the others visible.
    lane_spacing = 1.05 if transmission else 0.9
    offsets = {key: (position - (len(group) - 1) / 2) * lane_spacing
               for group in parallel.values() for position, key in enumerate(group)}
    # Stagger badges on parallel circuits and keep them clear of transformer symbols.
    badge_positions = {
        key: (0.18 if position % 2 == 0 else 0.82) if key[0] == "trafo" else 0.5
        for group in parallel.values() for position, key in enumerate(group) if key in violations
    }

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
            overload = violations.get(key) if not (opened or isolated) else None
            a, b = names.at[first], names.at[second]
            x0, y0 = positions[a]
            x1, y1 = positions[b]
            ports = (PORTS[(a, b)] if (a, b) in PORTS else PORTS[(b, a)][::-1]) if ieee else (0, 0)
            offset = offsets[key] if a < b else -offsets[key]
            if transmission:
                pair = tuple(sorted((a, b)))
                if pair in TRANSMISSION_PORTS:
                    ports = TRANSMISSION_PORTS[pair]
                    if a > b:
                        ports = ports[::-1]
                else:
                    side = 1 if x0 < x1 else -1
                    ports = side * bar_halves[a], -side * bar_halves[b]
                ports = ports[0] + offsets[key], ports[1] + offsets[key]
                offset = 0
            hover = f"<b>{text(label)} {branch_connection(net, key)}</b>"
            powers = None
            loading = None
            if opened:
                hover += f"<br>{text('Fora de serviço na contingência')}"
            elif isolated:
                hover += f"<br>{text('Sem referência')}"
            elif kind in tables and index in tables[kind].index:
                solved = tables[kind].loc[index]
                powers = tuple(float(solved[column]) for column in p_columns)
                current = max(solved[column] for column in i_columns)
                percent = solved.loading_percent
                if kind == "line" and isfinite(percent):
                    loading = percent
                hover += (f"<br>{text('P nos terminais')}: {powers[0]:z.4f} / {powers[1]:z.4f} MW"
                          f"<br>{text('I máxima')}: {current:.4f} kA")
                if overload:
                    hover += (f"<br><b>{text('Sobrecarga')}</b>: {overload.value:.5f}%"
                              f" ({text('Limite')}: {overload.limit:g}%)")
                elif loading is not None:
                    hover += f"<br>{text('Carregamento')}: {loading:.2f}%"
            state_color = UNSUPPLIED if isolated else VIOLATION if overload else None
            _draw_branch(traces, annotations, shapes, (x0 + ports[0], y0), (x1 + ports[1], y1), key,
                         hover + "<extra></extra>", powers, show_flow, opened, state_color, flow_scale, arrow_size,
                         offset, loading=loading, overload=overload, badge_position=badge_positions.get(key, 0.5))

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
    if tables:
        generation_power = (_bus_powers(tables["ext_grid"], net.ext_grid)
                            .add(_bus_powers(tables["gen"], net.gen), fill_value=0)
                            .add(_bus_powers(tables["sgen"], scheduled), fill_value=0))
        load_power = _bus_powers(tables["load"], active_load)
        solar_power = _bus_powers(tables["sgen"], solar)
    else:
        generation_power = load_power = solar_power = None

    def power_label(powers, bus):
        if powers is not None and bus in powers.index:
            scale, prefix = (1, "M") if ieee or transmission else (1000, "k")
            p, q = powers.loc[bus]
            return f"{scale * p:z.2f} {prefix}W<br>{scale * q:z.2f} {prefix}VAr"

    for index, number in names.items():
        x, y = positions[number]
        key = ("bus", index)
        bar_half = bar_halves[number]
        if index in slack or index in generators:
            label = "R" if index in slack else "G"
            description = "Referência" if index in slack else "Gerador PV"
            setpoint = slack[index] if index in slack else generators[index]
            port = x - 0.24 if ieee and number == 6 else x
            end = (port, y + 0.82) if ieee else (x - 0.95, y + 0.62)
            if transmission:
                port = x + {119: 1.65, 122: -1.8, 131: -1.8}.get(number, -min(1.45, bar_half))
                end = (port, y + 1.05)
            edge = transmission and number in (119, 131, 239, 240)
            generator_left = number == 119 if edge else end[0] < x
            _draw_device(traces, annotations, (port, y), end, key, label, "circle", GENERATOR,
                         f"{text(description)} · B{number}<br>{text('Ajuste de tensão')}: {setpoint:.3f} p.u.",
                         label_side=-1 if generator_left else 1,
                         power=power_label(generation_power, index),
                         power_shift=28 if edge else 20 if ieee and number == 6 else 0)
        elif index in fixed_mw:
            _draw_device(traces, annotations, (x - bar_half, y), (x - 0.92, y + 0.47), key, "G", "circle", GENERATOR,
                         f"{text('Geração fixa (PQ)')} · B{number}<br>{fixed_mw[index]:g} MW {text('programados')}",
                         label_side=-1, power=power_label(generation_power, index))
        if index in demand:
            port = x - 0.29 if ieee and number == 3 else x + 0.23
            end = (port, y - 0.76) if ieee else (x + 0.90, y - 0.50)
            if ieee and number in (4, 5, 6, 9):
                side = -1 if number in (5, 6) else 1
                port, end = x + side * BAR_HALF, (x + side * 0.97, y - 0.73)
            if transmission:
                port = x + {119: 1.4, 122: 1.85, 131: 1.55}.get(number, 0.25)
                end = (port, y - 1.0)
            magnitude = f"{demand[index]:.2f} MW" if ieee or transmission else f"{1000 * demand[index]:.2f} kW"
            edge = transmission and number in (119, 131)
            load_left = end[0] < x or transmission and number == 119 or ieee and number == 9
            _draw_device(traces, annotations, (port, y), end, key, "", "triangle-down", LOAD,
                         f"{text('Carga')} · {text('Barramento')} {number}<br>{magnitude} {text('programados')}",
                         label_side=-1 if load_left else 1, power=power_label(load_power, index),
                         power_shift=-28 if edge else -20 if ieee and number == 9 else 0)
        if index in shunts:
            end = (x + 1.52, y - 0.71) if ieee else (x + 1.18, y - 0.68)
            port = x + bar_half if end[0] > x else x - bar_half
            if transmission:
                dx, dy = {50: (-1.55, -0.95), 85: (1.1, -0.95), 89: (-1.65, 0.95)}.get(number, (bar_half, -0.95))
                port, end = x + dx, (x + dx, y + dy)
            q = shunts.at[index]
            if q < 0:
                label, symbol, description = "C", "capacitor", "Condensador shunt"
            elif q > 0:
                label, symbol, description = "L", "reactor", "Reator shunt"
            else:
                label, symbol, description = "Z", "impedance", "Impedância shunt"
            _draw_device(traces, annotations, (port, y), end, key, label, symbol, SHUNT,
                         f"{text(description)} · B{number}<br>{text('Potência reativa nominal')}: {abs(q):g} MVAr",
                         label_side=-1 if transmission and port < x else 1)
        if index in injection:
            mw = injection[index]
            rise = 1.43 if number == 9 else 0.80 if y == 10 else 1.02
            port, end = x + bar_half, (x + 1.30, y + rise)
            if transmission:
                dx, dy = TRANSMISSION_SOLAR_PORTS[number]
                port, end = x + dx, (x + dx, y + dy)
            _draw_device(traces, annotations, (port, y), end, key, "S", "inverter", SOLAR,
                         f"Solar · B{number}<br>{mw:g} MW {text('programados')}",
                         label_side=-1 if transmission and port < x else 1,
                         power=power_label(solar_power, index),
                         power_shift=(30 if ieee else 22) * (1 if end[1] > y else -1))
            if not tables:
                annotations.append(dict(x=end[0], y=end[1], yshift=15 if end[1] > y else -15,
                                        text=f"{mw:g} MW", showarrow=False,
                                        font=dict(size=11, color=SOLAR), captureevents=False))

        nominal = net.bus.at[index, "vn_kv"]
        color = nominal_voltage_color(nominal)
        issue = violations.get(key) if index not in unsupplied else None
        label_color = "#E7F0FA"
        if issue:
            color = label_color = VIOLATION
        if index in unsupplied:
            color = label_color = UNSUPPLIED
        hover = f"<b>{text('Barramento')} {number}</b><br>{nominal:g} kV {text('nominais')}"
        if issue:
            above = issue.constraint == "overvoltage"
            condition = text("Sobretensão" if above else "Subtensão")
            hover += (f"<br><b>{condition}</b>: {issue.value:.6f} p.u."
                      f" ({text('Limite')}: {issue.limit:g} p.u.)")
        elif "bus" in tables:
            hover += f"<br>{text('Tensão')}: {tables['bus'].at[index, 'vm_pu']:.5f} p.u."
        if index in demand:
            hover += f"<br>{text('Carga programada')}: {demand[index]:.4f} MW"
        if index in unsupplied:
            hover += f"<br>{text('Sem referência')}"

        bus_points = (-1, -0.5, 0, 0.5, 1) if transmission else (-1, 0, 1)
        traces.append(dict(
            x=[x + bar_half * point for point in bus_points], y=[y] * len(bus_points),
            mode="lines+markers", customdata=[key] * len(bus_points),
            line=dict(color=color, width=6 if compact else 4), marker=dict(size=19, color="rgba(0,0,0,0)"),
            hovertemplate=hover + "<extra></extra>", showlegend=False,
        ))
        # Keep bus labels outside Plotly's selectable traces.
        label_x = x + LABEL_OFFSETS.get(number, -0.61) if ieee else x
        label_y = y + 0.30 if ieee else y
        label_size = 14 if compact else 9
        if transmission:
            label_x += TRANSMISSION_LABEL_OFFSETS.get(number, 0)
        label_direction = -1 if transmission and number in TRANSMISSION_LABELS_BELOW else 1
        annotations.append(dict(
            x=label_x, y=label_y, xref="x", yref="y", text=f"B{number}",
            yshift=label_direction * (0 if ieee else 12 if compact else 7),
            font=dict(size=label_size, color=label_color, weight=650), showarrow=False, captureevents=False,
        ))
        voltage_shift = label_direction * (25 if compact and not ieee else 16)
        if issue:
            direction = "↑" if above else "↓"
            _draw_violation_badge(annotations, label_x, label_y, f"{direction} {issue.value:.3f} p.u.",
                                  yshift=voltage_shift + 3 * label_direction)
        elif show_voltage and "bus" in tables:
            annotations.append(dict(
                x=label_x, y=label_y, yshift=voltage_shift,
                xshift=-13 if ieee and number == 6 else 0,
                text=f"{tables['bus'].at[index, 'vm_pu']:.3f} p.u.", showarrow=False, captureevents=False,
                font=dict(size=10, color=label_color),
            ))

    if not transmission:
        xs, ys = zip(*positions.values(), strict=True)
        x_range = [0.55, 16.25] if ieee else [min(xs) - 2.0, max(xs) + 2.0]
        y_range = [-0.63, 11.28] if ieee else [min(ys) - 1.5, max(ys) + 1.65]
    for trace in traces:
        if "customdata" in trace and "selected" not in trace:
            trace.update(selected=dict(marker=dict(color=SELECTED, size=8, opacity=1)),
                         unselected=dict(marker=dict(opacity=1)))
    # Validate the traces and annotations together to avoid rebuilding the layout for each label.
    return go.Figure(data=traces, layout=dict(
        height=540, margin=margin,
        annotations=annotations, shapes=shapes,
        paper_bgcolor=BACKGROUND, plot_bgcolor=BACKGROUND, font=dict(color="#E7F0FA", size=13),
        xaxis=dict(visible=False, range=x_range, constrain="domain"),
        yaxis=dict(visible=False, range=y_range, scaleanchor="x", constrain="domain"),
        hoverlabel=dict(bgcolor="#192A3E", font_color="#E7F0FA", bordercolor="#48627D"),
        clickmode="event+select", dragmode="pan", hovermode="closest",
        uirevision=f"{net.name}-single-line-{viewport if transmission else None}",
    ))


def highlight_equipment(figure: go.Figure, selected: tuple[str, int]) -> None:
    """Mark an equipment selected outside the chart on its busbar or wire."""
    for trace in figure.select_traces(selector={"mode": "lines+markers"}):
        if trace.name == "transformer":
            continue
        center = len(trace.x) // 2
        if trace.x[center] is None:
            center -= 1
        trace.selectedpoints = [center] if tuple(trace.customdata[0]) == selected else None

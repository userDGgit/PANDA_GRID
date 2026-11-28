# GridScope

GridScope runs AC power flow, N‑1 contingency analysis and solar connection screening on a **15-bus meshed section of PT_Tx_2020**. The B122 connection study checks generation dispatch and selected contingencies on the **full 304-bus network**, using the published snapshot and 24 hourly operating points. Both models come from the Portuguese transmission test system published by INESC TEC through ATTEST. [Technical demo brief](docs/DEMO_BRIEF.md) · [ATTEST transmission dataset](https://doi.org/10.25747/gna2-mw65)

## Install and run

Use Python 3.11 or newer. The tested numerical stack is pandapower 3.5.6, NumPy 2.4.6, pandas 2.3.3 and SciPy 1.17.1. The `ui` extra installs Streamlit 1.67.0 and Plotly 6.8.0. The `test` extra installs pytest 8.4.2. Installation uses PyPI and studies run locally.

**Windows (PowerShell)**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e '.[ui,test]'
.\.venv\Scripts\python.exe -m streamlit run app.py
```

**Linux**

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[ui,test]'
.venv/bin/python -m streamlit run app.py
```

Open `http://127.0.0.1:8501`. The dashboard opens with 600 MW of solar at B122, base demand and transformer #538 open in the diagram. Use **Carga da rede (MW)**, **Rede no unifilar** and **Injeção solar** to configure the AC operating point. Open line 83–100 (#233) to see flow reroute through the mesh, or open line 100–240 (#283) to see B240 lose its reference connection. [Three-minute walkthrough](docs/DEMO_BRIEF.md#three-minute-walkthrough)

**Avaliar N‑1** runs the intact network and all 28 single branch outages at the selected demand and solar setting. Select a row to show its outage in the diagram. When solar is enabled, the N‑1 analysis also provides a downloadable CSV register.

With solar enabled, open **Varredura solar**, set the two comparison loads and branch, then click **Comparar 4 cenários**. Select a scenario in **Análise → Solar** and choose an injection point on the timeline above the diagram legend. You can also use the shortcuts for the last passing and first critical samples. Click a bus, branch or device to inspect it across points. The diagram shows flow arrows and bus voltages in p.u. by default.

Click **Estudo de ligação** in the header to load the published B122 case into the dashboard. Adjust **Carga da rede (MW)** or select **24 horas ATTEST** and an hour to use its published demand. **Rede no unifilar** and **Cenário em B122** update the main diagram with the 304-bus solution for the displayed 15 buses. Click **Avaliar ligação** or **Avaliar 24 horas** to compare operating points and export the summary and contingency register from **Análise → Estudo de ligação**. The hourly run can take a few minutes.

Run `python -m gridscope` for the terminal summary or add `--details` for the equipment and electrical result tables. Use `--load-scale 1.10` to study a 10% increase in fixed active and reactive load. Run `python -m pytest -q` to run the tests. Use the virtual environment’s interpreter or activate the environment first.

```bash
python -m gridscope --n-1 --load-scale 1.0
python -m gridscope --solar-bus 122 --solar-outage trafo 538 --solar-demand-scales 0.6 1.0
python -m gridscope --connection-study snapshot
python -m gridscope --connection-study hourly --csv attest-hourly.csv
python -m gridscope --case portugal-14
python -m gridscope --case portugal
python -m gridscope --case ieee14 --details
```

`--solar-bus` uses the displayed bus number. `--solar-outage` uses the branch type (`line` or `trafo`) and its displayed ID. In the demo, `trafo 538` is one of the three transformers between B83 and B122. The default is `--case portugal-tx`. The earlier cases are available as `--case portugal-14` for the 14-bus rural section, `--case portugal` for the full rural snapshot and `--case ieee14` for the IEEE benchmark.

Use `--details` with `--connection-study` to print or export one row per scenario and contingency. The study compares 0, 600 and 475 MW at B122 across the intact network and five selected outages.

## Python API

```python
from gridscope.constraints import IllustrativeLimits
from gridscope.network import inventory, load_portugal_transmission
from gridscope.power_flow import FlowStatus, run_power_flow

net = load_portugal_transmission()
print(inventory(net)["line"][["from_bus", "to_bus", "r_ohm_per_km"]])

base = run_power_flow(net)
if base.status is FlowStatus.CONVERGED:
    print(base.tables["bus"][["vm_pu", "vm_kv", "va_degree"]])
    print(base.summary)

# Sensitivity example with an assumed total current rating of 0.50 kA on line ID 233.
illustrative = run_power_flow(net, IllustrativeLimits(line_ka={233: 0.50}))
print(illustrative.tables["line"][["limit_ka", "loading_percent", "source"]])
```

The transmission demo retains the ATTEST bus numbers and uses the one-based MATPOWER branch row numbers as equipment IDs. The example rating is recorded as `illustrative`.

## Architecture

| Module | Responsibility |
| --- | --- |
| `app.py` | Run AC studies in Streamlit and inspect network equipment and results |
| `diagram.py` | Build the interactive Plotly schematic from the case data |
| `network.py` | Load the Portuguese snapshot and IEEE benchmark, inventory equipment and validate connectivity |
| `constraints.py` | Resolve limit provenance and assess voltage and thermal violations |
| `power_flow.py` | Solve AC flow on a private network copy and verify power balance |
| `studies.py` | Run contingencies and solar screens and build result tables |
| `connection.py` | Apply the 24 ATTEST profiles and check the B122 request, dispatch and mitigation |
| `__main__.py` | Display study results from the terminal |
| `tests/` | Published IEEE benchmark, analytical cases, contingency and diagram checks |

## Engineering review

The transmission section uses the published voltage bounds of 0.95–1.05 p.u. and summer thermal ratings. The AC operating points describe the retained circuits and injections with B239 as the balancing source. The solar sweep evaluates sampled voltage and thermal constraints. [Engineering methodology](docs/ENGINEERING_METHODOLOGY.md)

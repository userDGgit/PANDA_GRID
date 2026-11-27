# GridScope engineering demo

The dashboard studies a 15-bus meshed section of the Portuguese ATTEST transmission model, with 13 lines and 15 transformers at 63, 220 and 400 kV. The retained equipment uses the model's published fixed taps, voltage bounds and summer thermal ratings. [ATTEST dataset](https://doi.org/10.25747/gna2-mw65)

## Three-minute walkthrough

1. Open the dashboard and ask *“Can B122 host 600 MW of solar?”* At 663.1 MW of demand, the intact network passes the voltage and thermal checks. The initial diagram shows transformer #538 open. Its two parallel circuits reach 106.14% and 105.42% of their ratings.
2. Set **Carga da rede (MW)** to 397.8 and **Rede no unifilar** to **Rede intacta**. The binding equipment changes to line B100–B239 (#282). The model exports about 491.5 MW across the line and its loading reaches about 108.75%.
3. Return to base demand, set **Potência solar (MW)** to 550 and click **Avaliar N‑1**. The 26 contingencies with an AC solution pass the checks. Two outages still create islands without a reference, just as at 0 MW of solar. Select #282 in the register to show how the sole reference at B239 affects the result.

**Avaliar N‑1** runs all 28 branch outages, one at a time, at the selected solar connection and demand. Download the CSV to see the limit coverage, violations, buses without a reference and study assumptions. Before recommending a connection, compare the B239 boundary with the full ATTEST model and verify generator P/Q capability. [Engineering methodology](ENGINEERING_METHODOLOGY.md)

## Solar injection sweep

Under **Varredura solar**, **Comparar 4 cenários** sweeps the solar injection at two demand levels with the network intact and with transformer #538 open. The **Solar** tab in the **Análise** panel shows the highest passing sample and first critical sample for each scenario. Choose a scenario and select any tested point on the timeline above the diagram legend.

| Demand (MW) | Network | Last passing sample | First critical sample |
| --- | --- | --- | --- |
| 397.8 | Intact | 550 MW | 600 MW |
| 397.8 | Transformer #538 open | 450 MW | 500 MW |
| 663.1 | Intact | 750 MW | 800 MW |
| 663.1 | Transformer #538 open | 550 MW | 600 MW |

The solar study uses a unity-power-factor injection at B122 and 50 MW sample spacing. These values describe the retained section at the tested operating points. The model uses B239 to balance the section and holds the scheduled generator voltage targets subject to the solar study's 1.04 p.u. setpoint cap. An operator connection study would require the surrounding network, verified generator capability and applicable connection criteria. [Engineering methodology](ENGINEERING_METHODOLOGY.md)

```bash
python -m gridscope --n-1
python -m gridscope --solar-bus 122
```

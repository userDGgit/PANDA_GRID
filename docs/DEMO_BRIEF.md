# GridScope engineering demo

The dashboard studies a 15-bus meshed section of the Portuguese ATTEST transmission model, with 13 lines and 15 transformers at 63, 220 and 400 kV. The retained equipment uses the model's published fixed taps, voltage bounds and summer thermal ratings. [ATTEST dataset](https://doi.org/10.25747/gna2-mw65)

## Three-minute walkthrough

1. Open the dashboard and ask *“Can B122 host 600 MW of solar?”* At 663.1 MW of demand, the intact network passes the voltage and thermal checks. The initial diagram shows transformer #538 open. Its two parallel circuits reach 106.14% and 105.42% of their ratings.
2. Set **Carga da rede (MW)** to 397.8 and **Rede no unifilar** to **Rede intacta**. The binding equipment changes to line B100–B239 (#282). The model exports about 491.5 MW across the line and its loading reaches about 108.75%.
3. Click **Estudo de ligação** in the header to jump to the study below the main diagram and choose **Avaliar caso publicado**. In the intact full network, the 600 MW injection with fixed dispatch drives the B239 reference to about −352.7 MW against its 235.2 MW minimum. Reducing coal and gas generation restores B239 to about 236.9 MW. The three transformer outages still overload the remaining circuits. Reducing the injection to 475 MW clears the overloads at this operating point. The two outages without a reference remain unresolved.

**Avaliar N‑1** runs all 28 branch outages in the 15-bus section at the selected injection and demand. **Estudo de ligação** uses the full network and runs five selected outages. Its unifilar shows the section's buses and equipment with the full-network solution. With **24 horas ATTEST**, select 00:00, 475 MW and the #538 outage to see transformer #539 reach about 103.08%. Expand **Resultados por contingência** to inspect the other outages and download the detailed register for limits and dispatch changes. [Engineering methodology](ENGINEERING_METHODOLOGY.md)

## Solar injection sweep

Under **Varredura solar**, **Comparar 4 cenários** sweeps the solar injection at two demand levels with the network intact and with transformer #538 open. The **Solar** tab in the **Análise** panel shows the highest passing sample and first critical sample for each scenario. Choose a scenario and select any tested point on the timeline above the diagram legend.

| Demand (MW) | Network | Last passing sample | First critical sample |
| --- | --- | --- | --- |
| 397.8 | Intact | 550 MW | 600 MW |
| 397.8 | Transformer #538 open | 450 MW | 500 MW |
| 663.1 | Intact | 750 MW | 800 MW |
| 663.1 | Transformer #538 open | 550 MW | 600 MW |

The solar study uses a unity-power-factor injection at B122 and 50 MW sample spacing. These values describe the retained section at the tested operating points. The model uses B239 to balance the section and retains the scheduled generator voltage targets. [Engineering methodology](ENGINEERING_METHODOLOGY.md)

```bash
python -m gridscope --n-1
python -m gridscope --solar-bus 122
python -m gridscope --connection-study hourly --csv attest-hourly.csv
```

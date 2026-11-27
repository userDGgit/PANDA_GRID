# GridScope engineering demo

The dashboard studies a 15-bus meshed section of the Portuguese ATTEST transmission model, with 13 lines and 15 transformers at 63, 220 and 400 kV. The retained equipment uses the model's published fixed taps, voltage bounds and summer thermal ratings. [ATTEST dataset](https://doi.org/10.25747/gna2-mw65)

## Three-minute walkthrough

1. Start in **Fluxo AC** at 100% load. The section serves 663.1 MW and the branches lose 1.71 MW with zero violations. Change the load and use **Tensões (p.u.)** to inspect the effect on the same single-line diagram.
2. In **Contingências N‑1**, click **Comparar as 28 saídas**. Open **Linha 83–100 · #233** and follow the arrows through the alternate paths. The section stays connected and branch losses rise to 3.09 MW. Then open **Linha 100–240 · #283** and identify the isolated generator bus.
3. In **Ligação solar**, click **Comparar 4 cenários**. Compare intact and contingency rows at 663.1 MW of demand. Click **Ver primeiro ponto crítico** on each row to see which transformer circuits exceed their ratings. B122 remains connected through the other two transformers during the outage of #538.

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

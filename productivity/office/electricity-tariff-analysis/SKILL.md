---
name: electricity-tariff-analysis
description: "Use for tariff comparison: Spanish offers on real data."
version: 1.0.0
author: Hermes Agent
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [electricity, tariffs, spain, energy, simulation, household]
    category: productivity
    related_skills: [invoice-data-extraction]
---

# Electricity tariff analysis (Spain)

## When to Use

When the user asks which compañía/tarifa conviene ("qué compañía me conviene",
"compara tarifas", "me cambio de comercializadora?"), or wants a re-check after
a life change (EV, mudanza, novos electrodomésticos).

## Data source — always the user's real curve

The consumption profile lives in the invoice project
(`~/workspace/proyectos/facturas-electricidad/`, see the
invoice-data-extraction skill): `facturas_data.json` (kWh/€ per invoice) and
`td_data.json` (P1/P2/P3 desglose + potencias). Simulate with the user's own
punta/llano/valle distribution — never a generic "perfil de consumo".
Take the distribution from the most recent 1-3 invoices: life changes (EV)
shift it, and multi-year averages go stale.

Known profile — re-verify against the latest invoices before answering:
- Paterna / Lloma Llarga: CUPS ES0021000012374055BY; EV, night charging;
  5.7 kW punta + 7.5 kW valle since 09/2026; valle share ~38% (2022-25) →
  ~53% (10/2026); retailer Octopus Relax (12/2026).
- Pina de Montalgrao (segunda residencia): CUPS ES0021000002797693QQ;
  3.45+3.45 kW, ~600 kWh/año,
  55-66% valle; invoice data ends 12/2025 (Curenergía) — check whether the
  supply is still active before analyzing it.

## Procedure

1. Profile: read `td_data.json` (or rerun `scripts/extract_td.py`); monthly
   kWh + P1/P2/P3 distribution from the latest invoices.
2. Market scan: web_search for current offers, then fetch the official sites
   of the candidates. Aggregators (Rastreator, Selectra, Kelisto, Rankia) are
   leads only — their prices go stale within weeks; always verify on the
   company's own page and note the "precios vigentes desde" date.
3. Per candidate: energy €/kWh por tramo (sin impuestos) + potencia €/kW·día
   por tramo + tramos de consumo/potencia (≤4-5 MWh/año, ≤5 kW…) + permanencia.
4. Simulate (the simulation block lives in `scripts/extract_td.py` and
   `scripts/sim_tarifas_v2.py`: TARIFAS table + `simular()`; refresh the price
   table from the official sites before each run — stored prices are a snapshot):
   monthly = Σ kWh_i × precio_i + (pot_punta × p_punta + pot_valle × p_valle)
   × 30.4, sin impuestos. Run at least: latest-month distribution, full-year
   distribution, and +10 pp valle sensitivity (EV households).
5. Deliver: ranking in €/mes + ahorro anual vs el contrato actual, with
   honest caveats (single-month noise, prices/fechas de verificación).

## Pitfalls

- The user's "sin impuestos, peajes ni término de potencia" rule governs
  INVOICE statistics, not tariff shopping: the potencia term (35-48 €/mes a
  5.7+7.5 kW) can flip the ranking — include it in simulations and say so.
- Headline prices ("0,09 €/kWh") usually apply only to ≤5 MWh/año or ≤5 kW;
  compute the tier the user's SIPS history actually falls in.
- Aggregators mix tax bases in one table (Roams quoted Visalia's con-impuestos
  prices next to other companies' sin-impuestos): convert everything to one
  basis first — electricity con impuestos = sin impuestos × 1,2719
  (IVA 21% + IE 5,113%, confirmed on Pepeenergy's site 12/2026).
- Companies' OWN sites also toggle sin/con impuestos, and the extractor can
  capture the sin-impuestos values next to the "Precios con impuestos" toggle
  LABEL (Visalia 12/2026: extracted 0,144757 was sin impuestos; con-impuestos
  state showed 0,184112 = ×1,2719 exact). Before converting anything, verify
  with exact-ratio pairs (con/sin = 1,2719); dividing an already-sin figure
  underestimates ~21% and can flip the whole ranking.
- Don't assume 3-period beats flat for valle-heavy households: Visalia's flat
  0,144757 €/kWh (sin imp., 12/2026) beat every DH tariff on the market for a
  53% valle EV home — simulate flat tariffs too.
- Big-2 retailers raise prices mid-month via avisos (Iberdrola: +26 €/MWh
  acumulados nov-dic 2026); aggregators lag weeks behind — check the avisos
  and their fecha before ranking anyone.
- High-consumption tiers are sometimes hidden behind JS toggles that extraction
  cannot see; check the page's FAQ/JSON-LD blocks (they often repeat the full
  tables). If a price is genuinely unavailable, say so — never extrapolate.
- Indexed tariffs (PVPC, mercado + margen) need the current wholesale level
  for the month; check it before ruling them in or out (they flipped from
  bargain to worst-option within a year).
- Cambiar de comercializadora en España es gratis e inmediato; la permanencia
  es el único riesgo de contrato — señálala siempre junto al precio.
- The user's answer style: ranking with concrete €/mes and ahorro anual, no
  marketing copy; flag what the data cannot support (e.g., unpublished tiers).

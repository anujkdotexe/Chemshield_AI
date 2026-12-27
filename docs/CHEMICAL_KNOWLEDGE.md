# Chemistry notes

## ppm and % are different

| Unit | Means | Example |
|---|---|---|
| ppm | How much vapour is in the air a worker breathes | 200 ppm toluene in air |
| % | How much of a liquid mix is one ingredient | 6% benzene in water |

One cannot be turned into the other without knowing how the mix is used. When the only limit is in ppm and the note gives %, ChemShield asks for expert review. It does the same for a ppm figure that the note does not describe as an air or vapour level.

Benzene also has a built in limit of 0.1% for liquid mixes, so 6% benzene is rejected.

## Limit types

| Name | Means |
|---|---|
| PEL | OSHA's legal average over an 8 hour day |
| STEL | Limit for any 15 minutes |
| Ceiling | Never to be exceeded |
| Action level | Where monitoring has to start |

## Signal words

A sheet says **Danger** when PubChem reports a danger signal word or a serious hazard code (for example H225, H314 or H350), and **Warning** otherwise. With no PubChem data it says "not determined".

## Values

The limits and temperature ratings the app uses are in `src/core/constants.py`. That file is the only copy, so this page does not repeat the numbers.

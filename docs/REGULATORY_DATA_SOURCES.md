# Where the data comes from

## Exposure limits

Looked up in this order. The first answer with a limit wins.

1. The built in list in `src/core/constants.py`, with the OSHA rule for each entry. Saved answers never override it.
2. A saved earlier answer (kept up to 30 days).
3. Gemini's own knowledge. It is told to answer "unknown" when unsure. The result is labelled "not verified".
4. Tavily web search, with the page it came from.

If none has a limit, the chemical is marked for expert review. It is never approved by default.

## Other data

| Data | Source | Where |
|---|---|---|
| Hazard statements, pictograms, CAS numbers | PubChem (saved for 7 days) | `pubchem_client.py` |
| Rules text the agent can search | `data/regulatory_framework.txt` | `rag.py` |
| Boiling points and other properties | Built in | `constants.py` |
| Container temperature ratings | Built in | `constants.py` |
| Transport class and cancer ratings | Built in | `ghs_rules.py` |

## Official references

* [OSHA Table Z-1](https://www.osha.gov/laws-regs/regulations/standardnumber/1910/1910.1000TABLEZ1)
* [OSHA Table Z-2](https://www.osha.gov/laws-regs/regulations/standardnumber/1910/1910.1000TABLEZ2)
* [IARC Monographs](https://monographs.iarc.who.int/)
* [NTP Report on Carcinogens](https://ntp.niehs.nih.gov/whatwestudy/assessments/cancer/roc)
* [PubChem](https://pubchem.ncbi.nlm.nih.gov/)

The built in values were typed in by hand. Check them against the official source before relying on any of them.

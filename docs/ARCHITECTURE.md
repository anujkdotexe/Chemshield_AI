# How ChemShield works

```
browser -> FastAPI (src/api/server.py) -> coordinator (src/agents/supervisor.py)
             1. read the note
             2. agent investigates, using the check tools
             3. code decides the verdict
             4. write the data sheet and proofread it (only when asked)
```

## 1. Reading the note

The language model returns the chemicals, amounts, containers and temperatures as JSON. CAS numbers are turned into names and common misspellings are corrected, and the result says so.

## 2. Investigating

The agent (`src/agents/agentic.py`) picks one tool at a time, reads the result and decides what to do next, for up to 8 steps. It can check a chemical or container, look up hazards, search the rules text and try a safer amount or temperature. Anything it did not check is checked afterwards anyway.

| Check | File | Source |
|---|---|---|
| Exposure limits | `chemical_agent.py` | Built in list, saved answers, Gemini, then Tavily web search |
| Container temperature | `hardware_agent.py` | An MCP tool (`mcp_server.py`), then web search for unknown equipment |
| Hazard data | `intelligence_agent.py` | PubChem |

## 3. The verdict

Code decides it:

* **Rejected**: something is over its limit, a container is too hot or a liquid would boil.
* **Needs expert review**: something could not be checked, or no container was named.
* **Approved**: everything was checked and passed.

The agent can make a verdict stricter but never looser.

A percentage in a liquid and a ppm limit in air are different measures. ChemShield does not compare them and asks for review.

## 4. The data sheet

`sds_author_agent.py` asks the model for 16 sections. If that fails, it builds a plainer sheet from the built in data, which says "not determined" where it has nothing. `reflection_agent.py` then checks for missing sections, wrong CAS numbers and similar gaps, and sends the sheet back at most twice. The sheet is shown as HTML and can be downloaded as a PDF.

## Saved answers and limits

Results, chat replies and lookups are saved in SQLite (`src/infrastructure/cache.py`). Requests are limited per visitor and per day (`src/api/limits.py`).

## Text from outside

Web search results are marked as untrusted data in the prompts. Chat history from the browser can never add a system message. Model output is shown as plain text.

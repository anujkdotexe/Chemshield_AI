# ChemShield AI

**Live demo:** https://chemshield.anujkdotexe.in (usage is limited, and a check takes about 45 seconds)

Describe a chemical mix in plain words. ChemShield checks it against exposure limits and container temperature ratings, explains the problems and drafts a 16 section safety data sheet.

> [!IMPORTANT]
> Results and data sheets are drafts written by software. A qualified safety professional must review them. They are not certified filings.

## How it works

1. A language model picks out the chemicals, amounts, containers and temperatures.
2. An agent chooses which checks to run, reads the results and can test a safer option.
3. Fixed rules in code decide the verdict, so the model cannot approve something unsafe on its own.

More detail: [how it works](docs/ARCHITECTURE.md).

## What you get

* A verdict (approved, rejected or needs expert review) with the limit behind each finding
* A draft safety data sheet with PDF download, for US, EU, Japan, Canada and UK rules
* Chat that knows the mix you just checked
* A list of the steps each agent took
* A small [API](https://chemshield.anujkdotexe.in/api)
* A way for other agents to ask for a check, and a simple rule-based score for data sheets

## Built with

Python, FastAPI, Google Gemini with OpenRouter as backup, ChromaDB, Tavily, PubChem, the Model Context Protocol and plain HTML, CSS and JavaScript. Hosted on Vercel.

## Run it

```bash
pip install -r requirements.txt
cp .env.example .env        # add your keys
python -m src.scripts.ingest
python run.py
```

Then open http://127.0.0.1:7860. See [SETUP.md](SETUP.md) and [DEPLOY.md](DEPLOY.md).

## Tests

```bash
python -m unittest discover tests
```

To check verdicts against `benchmark_dataset.jsonl` with the real models (needs API keys and spends quota):

```bash
python -m src.evals.runner
```

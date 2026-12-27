# ChemShield AI

**Live demo:** https://chemshield.anujkdotexe.in (usage is limited, and an audit takes about 45 seconds)

Describe a chemical formulation in plain words. ChemShield checks it against exposure limits and container temperature ratings, explains the problems and drafts a 16 section safety data sheet.

> [!IMPORTANT]
> Reports and data sheets are drafts for a qualified safety professional to review. They are not certified regulatory filings.

## How it works

1. A language model picks out chemicals, amounts, containers and temperatures.
2. An agent chooses which checks to run, reads the results and can test a safer option.
3. Fixed rules decide the verdict, so the model cannot approve something unsafe on its own.

```
                        +---------------------------------------+
                        |        Supervisor Agent               |
                        +---------------------------------------+
                                           |
           +-------------------------------+-------------------------------+
           |                               |                               |
           v                               v                               v
+-----------------------+       +-----------------------+       +-----------------------+
|  Intelligence Agent   |       |    Chemical Agent     |       |    Hardware Agent     |
| (PubChem REST API)    |       |  (OSHA RAG + Tavily)  |       |   (FastMCP Tool)      |
+-----------------------+       +-----------------------+       +-----------------------+
           |                               |                               |
           +-------------------------------+-------------------------------+
                                           |
                                           v
                        +---------------------------------------+
                        |    Safety Verdict & Summary Engine    |
                        +---------------------------------------+
                                           |
                                           v
                        +---------------------------------------+
                        |  SDS Authoring & Reflection Loop     |
                        |     (16-Section GHS Generator)       |
                        +---------------------------------------+
```

## Features

* Verdict of approved, rejected or needs review, with the limit behind each finding
* Draft safety data sheet with PDF download, for US, EU, Japan, Canada and UK rules
* Chat that knows the formulation you just checked
* Live log of what each agent is doing
* Usage limits for public hosting

## Built with

Python, FastAPI, Google Gemini with OpenRouter as backup, ChromaDB, Tavily, PubChem, the Model Context Protocol and plain HTML, CSS and JavaScript. Hosted on Vercel.

## Run it

```bash
pip install -r requirements.txt
cp .env.example .env
python -m src.scripts.ingest
python run.py
```

Then open http://127.0.0.1:7860. See [SETUP.md](SETUP.md) and [DEPLOY.md](DEPLOY.md).

## Tests

```bash
python -m unittest discover tests
```

More detail: [system prompts](docs/SYSTEM_PROMPTS.md) and [model comparison](docs/OPEN_SOURCE_LLM_EVALUATION.md).

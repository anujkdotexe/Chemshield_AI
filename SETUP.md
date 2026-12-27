# Setup

You need Python 3.11 or newer.

## Keys

| Key | Needed for |
|---|---|
| `GEMINI_API_KEY` | Reading your note, the agent, summaries, data sheets and chat |
| `TAVILY_API_KEY` | Web search for chemicals and equipment that are not built in |
| `OPENROUTER_API_KEY` | Optional backup when Gemini is unavailable |

## Install

```bash
git clone https://github.com/anujkdotexe/Chemshield_AI.git
cd Chemshield_AI
python -m venv .venv
```

Activate it with `.\.venv\Scripts\Activate.ps1` on Windows or `source .venv/bin/activate` on Linux and macOS. Then:

```bash
pip install -r requirements.txt
cp .env.example .env
python -m src.scripts.ingest
python run.py
```

Put your keys in `.env`. Open http://127.0.0.1:7860.

`ingest` builds the search index from `data/regulatory_framework.txt`. Add `--reset` to rebuild it.

## Tests

```bash
python -m unittest discover tests
```

## Benchmark

```bash
pip install -r requirements-dev.txt
python -m src.scripts.run_benchmark
```

It runs the cases in `benchmark_dataset.jsonl` with your keys and writes `benchmark_results.json`.

## API

When the server is running, `/api` describes the endpoints. Outside production, Swagger is also at `/docs`.

# Why Gemini, with open models as backup

These are notes from building the project. The test runs and scores are not kept in this repository, so treat them as impressions, not measured results.

## Tried

Llama 3 (8B and 70B), Mistral and Mixtral, Qwen 2.5 and DeepSeek.

## Problems seen with the smaller open models

* Long data sheets stopped part way or skipped sections.
* Some made up CAS numbers or mixed up similar chemicals.
* JSON replies often did not parse.
* ppm and % were treated as the same thing.
* Sheets for one region sometimes quoted another region's rules.

## What the app does about it

Gemini is the main model and OpenRouter's free models are the backup. No model is trusted with the decision: code gives the verdict, and the data sheet is proofread by rules.

To compare models yourself, set `LLM_PROVIDER` and `OPENROUTER_MODEL` and run the benchmark in [SETUP.md](../SETUP.md).

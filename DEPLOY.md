# Deploying ChemShield AI

1. Push this branch and merge it.
2. In Render, choose **New > Blueprint** and select this repository.
3. Enter `GEMINI_API_KEY` and `TAVILY_API_KEY` (`OPENROUTER_API_KEY` is optional).
   Use keys made only for this demo, with a spending limit set at the provider.
4. Open `/healthz`, then run one of the example formulations.

## Limits

| Setting | Default | Meaning |
|---|---|---|
| `RATE_LIMIT_PER_MINUTE` | 6 | Requests per visitor per minute |
| `DAILY_REQUEST_LIMIT` | 150 | Requests per day across all visitors |
| `ALLOWED_ORIGINS` | localhost | Only needed if another site calls the API |

Counts are held in memory, so keep a single instance. They reset on restart.
The cache and search index live on the container's disk and are rebuilt on each deploy.
Benchmarking needs `pip install -r requirements-dev.txt`.

# Deploying

The live site runs on Vercel as a container built from the `Dockerfile` (`vercel.json` sets `"framework": "container"`).

Every push to `main` deploys to https://chemshield.anujkdotexe.in.

## Settings

Set these in the Vercel project under **Settings > Environment Variables**. Use keys made only for this demo, with a spending limit set at the provider.

| Variable | Meaning |
|---|---|
| `GEMINI_API_KEY`, `TAVILY_API_KEY` | Required |
| `OPENROUTER_API_KEY`, `OPENROUTER_MODEL` | Optional backup model |
| `LLM_PROVIDER`, `GEMINI_MODEL` | Which model to use |
| `RATE_LIMIT_PER_MINUTE` | Requests per visitor per minute (default 6) |
| `DAILY_REQUEST_LIMIT` | Requests per day across all visitors (default 150) |
| `CACHE_DB_PATH` | Where saved answers go. Must be a writable path |
| `PORT` | The port the container listens on |
| `KV_REST_API_URL`, `KV_REST_API_TOKEN` | Optional Upstash Redis to share usage counts |

Without Redis, usage counts are kept in memory, so each instance counts separately and a restart resets them. The provider spending limit is the hard cap. Adding Redis also changes what the privacy page should say.

The `Dockerfile` sets `ENV=production`, which turns off Swagger and ReDoc.

## Check a deploy

1. Open `/healthz`.
2. Run one of the examples on the site.

```bash
npx vercel ls chemshield-ai
npx vercel logs chemshield.anujkdotexe.in
```

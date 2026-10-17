# Models API

Which model does each kind of work, and how a UI can let the person pick ([roadmap](../superpowers/plans/2026-10-17-chatty-memory-roadmap.md), Phase G).

## Model names

A model is named `provider:model`, or by its bare name for Claude:

| Provider | Example | Key | Cost |
| --- | --- | --- | --- |
| Anthropic | `claude-haiku-5-5` | `ANTHROPIC_API_KEY` | list prices |
| Ollama (local) | `ollama:qwen3:8b` | none (`CHATTY_OLLAMA_BASE_URL` to move it) | free |
| OpenRouter | `openrouter:meta-llama/llama-3.3-70b-instruct:free` | `OPENROUTER_API_KEY` | `:free` models are free; others unpriced |
| Groq | `groq:llama-3.3-70b-versatile` | `GROQ_API_KEY` | unpriced, or free with `CHATTY_FREE_TIER=groq` |
| Gemini | `gemini:gemini-2.5-flash` | `GEMINI_API_KEY` | unpriced, or free with `CHATTY_FREE_TIER=gemini` |
| OpenAI or compatible | `openai:gpt-5-mini` | `OPENAI_API_KEY` (`CHATTY_OPENAI_BASE_URL` for LM Studio, vLLM…) | unpriced |

Roles: `speaker` writes replies, `memory` does consolidation and summaries, `judge` grades evals, `careful` answers crisis messages. Memory, judge and careful follow the speaker unless configured (`CHATTY_MEMORY_MODEL`, …).

## `GET /api/models`

```jsonc
{
  "demo": false,                         // CHATTY_PROVIDER=fake: picks are stored, replies stay canned
  "roles": {
    "speaker": { "model": "ollama:qwen3:8b", "picked": true, "pickable": true },
    "memory":  { "model": "ollama:qwen3:8b", "picked": false, "pickable": true },
    "judge":   { "model": "ollama:qwen3:8b", "picked": false, "pickable": false },
    "careful": { "model": "ollama:qwen3:8b", "picked": false, "pickable": false }
  },
  "memory_batch": false,
  "prices_as_of": "2026-10-16",
  "providers": [
    { "id": "groq", "name": "Groq", "configured": false, "free": false, "base_url": "https://api.groq.com/openai/v1" }
    // configured: true | false | null (Anthropic without a key in .env: a login profile may still work)
  ],
  "models": [{
    "id": "ollama:qwen3:8b", "provider": "ollama", "name": "qwen3:8b",
    "free": true,
    "priced": true,                      // free, or a list price is known; false means costs show as unpriced
    "available": true,                   // its provider is configured
    "in_use": ["speaker", "memory", "judge", "careful"],
    "capabilities": {
      "streaming": true,
      "json": "schema",                  // how JSON is first requested: schema | object | prompt
      "batch": false,                    // has a batch API (used for memory with CHATTY_MEMORY_BATCH)
      "caching": false                   // prompt caching (explicit for Claude, automatic elsewhere)
    }
  }]
}
```

The list holds the models in use, the current Claude models, and anything in `CHATTY_MODELS`. Any other valid name can still be picked.

## Picking: `PATCH /api/settings`

```jsonc
{ "speaker_model": "groq:llama-3.3-70b-versatile" }   // from the next reply
{ "memory_model": "ollama:qwen3:8b" }                  // from the next background job
{ "speaker_model": null }                              // back to CHATTY_MODEL
```

Picks are saved and survive restarts. An unparseable name is 422 `bad_setting`; a provider whose key isn't set is 422 `provider_not_configured`. The response is the usual `/api/state`; refetch `/api/models` for the roles.

## How other providers behave

- The volatile per-turn context goes at the end of the current message, so providers that cache prompts automatically keep reusing the prefix.
- `<think>…</think>` reasoning from local models is removed from replies.
- Structured output tries JSON-schema mode, then JSON mode, then the schema in the prompt, and remembers what worked. The app validates every result either way.
- Errors: `provider_auth`, `model_not_found`, `rate_limited`, `provider_unreachable` (e.g. Ollama isn't running), `provider_error`. Messages never include the provider's raw error text.

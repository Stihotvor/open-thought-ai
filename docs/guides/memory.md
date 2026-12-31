# Long-term memory

The assistant can remember facts from earlier talks, for example names, preferences and dates. The memory is off by default.

## Turn it on
You need:
- Qdrant 1.10 or newer that the server can reach.
- An embeddings model behind an OpenAI-compatible endpoint. It must know your language. The profile `local` has none: use Ollama, LM Studio or a cloud provider.

Add these lines to `.env`, then run `docker compose up -d server`:

```bash
OTA_QDRANT_URL=http://192.168.1.10:6333
OTA_QDRANT_KEY=your-qdrant-key
OTA_EMBEDDINGS_MODEL=your-embeddings-model
OTA_EMBEDDINGS_BASE_URL=http://192.168.1.10:11434/v1
OTA_EMBEDDINGS_KEY=local
```

- Leave `OTA_QDRANT_KEY` out when Qdrant has no key.
- Plain `http` works only for loopback, or for a private IP with `OTA_ALLOW_INSECURE_MODEL_ENDPOINT=1`. A host name needs `https`.
- When embeddings and chat share one endpoint and key, they share one rate limit. Raise `OTA_<ROLE>_RATE` and `OTA_<ROLE>_BURST` for these roles if your provider allows it. Otherwise each turn can wait up to 1 s longer.

The Status page shows `memory: ok`.

## How it works
- After 60 s without a turn (`OTA_MEMORY_IDLE_S`), the chat model reads what you said and keeps the lasting facts. It never reads replies or tool results. A restart before that loses these words.
- Before each answer, the server looks up the 5 facts that fit the question best. This takes at most 2 s, and the turn goes on without them when it fails.
- After learning, a local chat model must read the whole conversation again, so the first answer after a quiet time can be slower.
- Facts older than the setting `memory_retention_days` are deleted once a day.
- "Forget everything" on the History page deletes all facts too. It needs the memory to be on.

## Status words
| Word | Meaning |
|---|---|
| `off` | `OTA_QDRANT_URL` is not set. |
| `ok` | The memory works. |
| `unavailable` | Qdrant or the embeddings model did not answer. The next turn tries again. |
| `off: the embedding model changed` | The stored facts belong to another model. See below. |

## Change the embedding model
1. Make a Qdrant snapshot ([backup guide](backup.md)).
2. Set the new `OTA_EMBEDDINGS_MODEL` in `.env`.
3. Run `docker compose stop server`, then `docker compose run --rm server ota-memory-reindex`.
4. Run `docker compose up -d server`.

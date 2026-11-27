# Outside models: a session on a model that isn't Claude

A session can run on another company's model while staying inside the Claude
Code harness. The harness (tools, hooks, cards, skills) doesn't change; only
where it sends its thinking does.

## The path a message takes

```
Observatory ──starts──► claude (the harness)
                            │
            ┌───────────────┴───────────────┐
     Claude session                  outside-model session
            │                               │
        Anthropic              gateway on this machine (LiteLLM)
                                            │
                                   the other company's model
```

## The pieces

| Piece | Where | What it does |
|---|---|---|
| The list | `outside_models.json` in the data folder | One entry per outside model. The only thing an install edits. |
| The session switch | `outside_models.py`, called from `_build_cmd` and `_spawn` in `routes/observatory.py` | For a session pinned to a listed model: sends its turn to the gateway and replaces Claude Code's built-in instructions with `PROMPT`. |
| The gateway | `scripts/model_gateway.py` | Reads the list, writes LiteLLM's settings from it, starts LiteLLM on 127.0.0.1. |
| The instructions | `PROMPT` in `outside_models.py` | What an outside model is told in place of "You are Claude Code". |

## Add a model

1. Add an entry to `outside_models.json`:

   ```json
   {
     "neon": {
       "label": "Gemini 4 Neon (Google)",
       "upstream": "gemini/<the provider's model id>",
       "key_env": "GEMINI_API_KEY",
       "key_file": "gemini_api_key"
     }
   }
   ```

   - The entry's name is what the model picker shows and what the gateway
     calls the model. It can't be one of Claude's own names.
   - `upstream` is LiteLLM's `provider/model-id` name for it.
   - `key_env` is the variable that provider's key is read from.
   - `key_file` is a file in the data folder holding the key, one line. Keep
     it out of version control, like every other pasted secret.

2. Put the key in that file.
3. Restart the gateway. `scripts/model_gateway.py --check` prints what it
   would serve and which models it skipped for want of a key.

The picker reads the list fresh, so the new name appears without a reload.

## Install the gateway

LiteLLM is not one of this app's dependencies; it gets its own environment:

```
python3 -m venv ~/.local/share/exo-model-gateway
~/.local/share/exo-model-gateway/bin/pip install 'litellm[proxy]'
EXOCORTEX_LITELLM_BIN=~/.local/share/exo-model-gateway/bin/litellm scripts/model_gateway.py
```

`EXOCORTEX_MODEL_GATEWAY_URL` moves it off the default `http://127.0.0.1:4000`.
The gateway's own password is made on first start and kept in
`model_gateway_key` in the data folder.

## What is known not to carry over

- **Anthropic does not support this.** Its gateway docs say it "doesn't
  support routing Claude Code to non-Claude models through any gateway". It
  works by the gateway speaking Anthropic's format; breakage is ours to fix.
- **A subscription login can't power it.** The gateway needs a provider API
  key, billed by use.
- **Walled (Fairy room) sessions** only take Claude's own models.
- **Helper jobs** (recaps, sorting, the swarm helper) call Claude by name and
  are not rerouted.
- **Switching a session between Claude and an outside model mid-life** is
  untested; start a fresh session on the outside model.
- **Web search** runs on Anthropic's side and likely doesn't work through the
  gateway.
- **Context caps** (`config.CONTEXT_CAPS`) have no entry for outside models,
  so such a session never hands itself off.

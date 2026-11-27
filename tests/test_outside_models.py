"""Outside models (outside_models.py): a session running on a model that isn't
Claude, inside the same harness.

Contracts pinned here:
- a model on the install's list is offered in the picker and accepted by the
  settings route, and a turn pinned to it is sent to the gateway with its own
  instructions IN PLACE OF Claude Code's — while a Claude session started
  beside it is untouched;
- a model taken off the list degrades to the default instead of failing;
- the gateway serves only models that have a key, and no provider key is
  written into its settings.

`claude` is the stub from test_observatory_routes.py; nothing here talks to a
real gateway or a real model.
"""
import json
import subprocess

import outside_models
import store
from routes import observatory
from test_observatory_routes import (  # noqa: F401 — bot_client is a fixture
    bot_client, _index_entry, _last_argv, _sse_events)

NEON = {"label": "Test Model (Maker)", "upstream": "maker/test-model",
        "key_env": "EXO_TEST_MAKER_KEY", "key_file": "maker_api_key"}


def _spy_on_turn_environments(monkeypatch):
    """Record the environment each spawned turn is given."""
    seen = []
    real_popen = subprocess.Popen

    def spy(command, *args, **kwargs):
        seen.append(kwargs.get("env") or {})
        return real_popen(command, *args, **kwargs)

    monkeypatch.setattr(observatory.subprocess, "Popen", spy)
    return seen


def test_a_session_pinned_to_an_outside_model_runs_through_the_gateway_as_itself(
        bot_client, monkeypatch):
    store.write("outside_models", {"neon": NEON})
    outside_models.gateway_key_path().write_text("sk-gateway-password\n")
    environments = _spy_on_turn_environments(monkeypatch)

    # Offered in the picker, accepted by the settings route.
    assert "neon" in bot_client.get("/api/observatory").get_json()["model_choices"]
    conv_id = bot_client.post("/api/observatory/conversations",
                              json={"title": "outside"}).get_json()["id"]
    assert bot_client.post(f"/api/observatory/conversation/{conv_id}/settings",
                           json={"model": "neon"}).status_code == 200

    _sse_events(bot_client.post(f"/api/observatory/conversation/{conv_id}/send",
                                json={"text": "go"}))
    argv = _last_argv(bot_client)
    assert argv[argv.index("--model") + 1] == "neon"
    # Its instructions REPLACE the harness's own, and name the model, not Claude.
    instructions = open(argv[argv.index("--system-prompt-file") + 1]).read()
    assert instructions.startswith("You are Test Model (Maker)")
    assert "You are not Claude" in instructions
    assert environments[-1]["ANTHROPIC_BASE_URL"] == outside_models.gateway_url()
    assert environments[-1]["ANTHROPIC_AUTH_TOKEN"] == "sk-gateway-password"
    assert environments[-1]["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "neon"

    # A Claude session beside it is untouched: no gateway, no replaced prompt.
    with store.mutate("bot_chats/index", {}) as index:
        index["claude-side"] = _index_entry(model="sonnet")
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    _sse_events(bot_client.post("/api/observatory/conversation/claude-side/send",
                                json={"text": "go"}))
    assert "--system-prompt-file" not in _last_argv(bot_client)
    assert "ANTHROPIC_BASE_URL" not in environments[-1]

    # Taken off the list, the pinned session falls back to the default model
    # rather than asking Anthropic for a model it has never heard of.
    store.write("outside_models", {})
    _sse_events(bot_client.post(f"/api/observatory/conversation/{conv_id}/send",
                                json={"text": "again"}))
    assert "--model" not in _last_argv(bot_client)
    assert "ANTHROPIC_BASE_URL" not in environments[-1]


def test_the_gateway_serves_only_models_with_a_key_and_keeps_keys_out_of_its_settings(
        data_dir, monkeypatch):
    monkeypatch.delenv("EXO_TEST_MAKER_KEY", raising=False)
    store.write("outside_models", {
        "neon": NEON,
        "keyless": {**NEON, "key_env": "EXO_TEST_OTHER_KEY", "key_file": "other_api_key"},
        "broken": {"label": "No upstream"},
        "sonnet": NEON,  # may not shadow one of Claude's own names
    })
    (store.DATA_DIR / "maker_api_key").write_text("provider-secret\n")

    settings, environment, skipped = outside_models.gateway_config()

    assert [route["model_name"] for route in settings["model_list"]] == ["neon"]
    assert skipped == ["keyless"]
    assert environment["EXO_TEST_MAKER_KEY"] == "provider-secret"
    assert "provider-secret" not in json.dumps(settings)
    # The password is made on first start and is the one sessions then show.
    assert environment["LITELLM_MASTER_KEY"] == outside_models.gateway_key()
    # "sonnet" keeps meaning Claude's Sonnet: offered once, never rerouted.
    assert observatory._model_choices().count("sonnet") == 1
    assert not outside_models.is_outside("sonnet")

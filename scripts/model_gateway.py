#!/usr/bin/env python3
"""Start the model gateway: the translator that lets a session run on a model
that isn't Claude.

What this file does, in plain English
-------------------------------------
`outside_models.py` holds the list of outside models and explains the idea.
This script is the other half: it reads that list, writes the gateway's
settings from it, and starts the gateway (LiteLLM's proxy) listening on this
machine only. It then BECOMES the gateway — the script is replaced by it, so
whatever keeps this script running (a service, a terminal) is keeping the
gateway running.

    scripts/model_gateway.py            start it
    scripts/model_gateway.py --check    say what it would serve, and stop

LiteLLM is not one of this app's own dependencies. It is installed on its own
(see docs/outside-models.md) and found through EXOCORTEX_LITELLM_BIN, or as
`litellm` on the PATH.
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import outside_models  # noqa: E402


def main(argv):
    settings, gateway_environment, skipped = outside_models.gateway_config()
    served = [route["model_name"] for route in settings["model_list"]]
    host, port = outside_models.gateway_host_port()
    print(f"model gateway on {host}:{port} — serving: {', '.join(served) or 'nothing'}")
    for name in skipped:
        print(f"  skipped {name}: no API key found for it")
    if "--check" in argv:
        return 0
    if not served:
        print("nothing to serve; add a model and its key first (docs/outside-models.md)")
        return 1

    # Find the gateway program. Refuse with the fix in the message rather
    # than a bare "file not found".
    binary = os.environ.get("EXOCORTEX_LITELLM_BIN") or shutil.which("litellm")
    if not (binary and os.path.exists(binary)):
        print("LiteLLM isn't installed where I can find it; "
              "set EXOCORTEX_LITELLM_BIN (docs/outside-models.md)")
        return 1

    # Write the settings where only this user can read them. LiteLLM reads
    # YAML, and JSON is YAML, so no YAML library is needed to write it.
    settings_dir = Path(tempfile.gettempdir()) / f"exo-model-gateway-{os.getuid()}"
    settings_dir.mkdir(mode=0o700, exist_ok=True)
    settings_path = settings_dir / "config.yaml"
    settings_path.write_text(json.dumps(settings, indent=2))

    # Write this run onto the runtime map before handing the process over.
    # execve replaces the process, so the exit hook `attach()` set up never
    # fires; `stop()` flushes the sensor now instead. (A no-op when the
    # sensor isn't running, e.g. when main() is called from a test.)
    import runtime_sensor
    runtime_sensor.stop()
    os.execve(binary,
              [binary, "--config", str(settings_path), "--host", host, "--port", str(port)],
              {**os.environ, **gateway_environment})


if __name__ == "__main__":
    # Put this run on the runtime map (runtime_sensor.py), same as the other
    # standalone scripts.
    import runtime_sensor
    runtime_sensor.attach()
    sys.exit(main(sys.argv[1:]))

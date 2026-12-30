#!/bin/sh
# Set up the Keeper's voice: its own Python (3.12) and the voice library, in
# tools/ear/voice/venv, apart from the ear's own venv. Run from tools/ear:
#   sh voice/setup.sh
# It needs uv (a fast Python installer). Without it, this prints the one line
# that installs uv and stops; run that, open a new Terminal, and run this again.
cd "$(dirname "$0")/.." || exit 1
if ! command -v uv >/dev/null 2>&1; then
  echo "uv isn't installed. Install it with this one line, then open a new Terminal and run this again:"
  echo "  curl -LsSf https://astral.sh/uv/install.sh | sh"
  exit 1
fi
echo "making voice/venv (Python 3.12)…"
uv venv --python 3.12 voice/venv || exit 1
echo "installing the voice library (mlx-audio)…"
uv pip install --python voice/venv/bin/python -r voice/requirements.txt || exit 1
echo "done. next: voice/venv/bin/python3 voice/check.py"

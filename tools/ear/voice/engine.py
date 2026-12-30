"""The voice model, as thin as it can be — the only file in the ear that
imports mlx-audio. check.py, design.py and serve.py go through here, so
every call into the model library is in one place, and the rest of those
scripts stays plain Python that the server's tests can run without it.

It runs only in the voice's own venv (tools/ear/voice/venv, Python 3.11+, on
an Apple-silicon Mac). The engine is Qwen3-TTS through mlx-audio:

  design   the VoiceDesign model makes speech in a voice described in words
           (model.generate_voice_design(text, instruct, language))
  clone    a Base model speaks new text in the voice of a reference clip,
           given the clip and exactly what it says
           (model.generate(text, ref_audio, ref_text))

Both give a list of results whose .audio is an mlx array at the model's
sample rate; they are joined and handed back as one numpy array of samples,
-1..1, with that rate. Argument names were read from mlx-audio 0.6.13's
source (mlx_audio/tts/models/qwen3_tts); if a newer version renames them,
this is the one file to change.

Prompt that produced this (technical part): "Design from scratch as your
voice"; local only, nothing leaves the Mac.
"""
from __future__ import annotations

import time


def load(model_name: str):
    """Load a model by its Hugging Face name (downloads it the first time)."""
    from mlx_audio.tts.utils import load_model
    print(f"voice: loading {model_name} (the first time downloads it)…", flush=True)
    started = time.monotonic()
    model = load_model(model_name)
    print(f"voice: loaded in {time.monotonic() - started:.1f}s", flush=True)
    return model


def _joined(results, model):
    """The results' audio as one numpy array of float samples, and the rate."""
    import mlx.core as mx
    import numpy as np
    pieces = [np.array(result.audio.astype(mx.float32)) for result in results if result.audio.size]
    if not pieces:
        raise RuntimeError("the model made no sound")
    return np.concatenate(pieces), int(model.sample_rate)


def design(model, text: str, description: str, language: str = "English"):
    """Speech in a voice made from `description` (the VoiceDesign model)."""
    return _joined(model.generate_voice_design(text=text, instruct=description, language=language), model)


def clone(model, text: str, reference_wav: str, reference_text: str):
    """Speech in the voice of `reference_wav` (a Base model)."""
    return _joined(model.generate(text=text, ref_audio=reference_wav, ref_text=reference_text), model)


def clone_pieces(model, text: str, reference_wav: str, reference_text: str, every_seconds: float = 0.8):
    """The same speech as clone(), handed over in pieces while it is still
    being made: one numpy array for about every `every_seconds` of sound."""
    import mlx.core as mx
    import numpy as np
    for result in model.generate(text=text, ref_audio=reference_wav, ref_text=reference_text,
                                 stream=True, streaming_interval=every_seconds):
        if result.audio.size:
            yield np.array(result.audio.astype(mx.float32))


def forget_memory():
    """Let go of a model that is no longer used and start the peak-memory
    count again, so the next model's number is its own."""
    try:
        import gc
        import mlx.core as mx
        gc.collect()
        (getattr(mx, "clear_cache", None) or mx.metal.clear_cache)()
        (getattr(mx, "reset_peak_memory", None) or mx.metal.reset_peak_memory)()
    except Exception:
        pass


def peak_memory_gb():
    """The most memory the model has used so far, in GB, if mlx can say."""
    try:
        import mlx.core as mx
        reader = getattr(mx, "get_peak_memory", None) or mx.metal.get_peak_memory
        return reader() / 1e9
    except Exception:
        return None

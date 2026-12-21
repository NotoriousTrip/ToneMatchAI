"""Demucs bass separation; the only file that imports torch.

Used two ways:

* imported by :mod:`core.stem_separator` when torch + demucs are installed in
  the same Python (development);
* run as a script by the add-on's own Python (packaged app). It must
  therefore import nothing from ToneMatch AI::

      python separation_worker.py download  <models_dir>
      python separation_worker.py separate  <models_dir> <in.npy> <out.npy>

Protocol on stdout: ``PROGRESS <0..1> <message>`` lines, then ``DONE``.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

MODEL_NAME = "htdemucs"
MODEL_SIG = "955717e8"


def use_model_dir(models: Path) -> None:
    """Keep the model in the app's data folder, not in the user's profile cache."""
    models.mkdir(parents=True, exist_ok=True)
    os.environ["TORCH_HOME"] = str(models)
    os.environ["HF_HOME"] = str(models)
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")


def find_model(models: Path) -> Path | None:
    hub = models / "hub"
    return next(hub.rglob(f"{MODEL_SIG}.*"), None) if hub.is_dir() else None


def download(models: Path) -> Path:
    use_model_dir(models)
    from demucs.pretrained import get_model

    get_model(MODEL_NAME)
    found = find_model(models)
    if found is None:
        raise RuntimeError("The model download finished but its file was not found in the models folder.")
    return found


def separate(samples, models: Path, progress):
    """``samples``: float32 (2, n) at 44.1 kHz. Returns the mono bass stem."""
    use_model_dir(models)
    if find_model(models):
        os.environ["HF_HUB_OFFLINE"] = "1"  # use the local copy; works without internet
    import numpy as np
    import torch
    from demucs.apply import apply_model
    from demucs.pretrained import get_model

    progress(0.05, "Loading separation model…")
    model = get_model(MODEL_NAME)
    model.eval()
    mix = torch.from_numpy(np.ascontiguousarray(samples, dtype=np.float32))
    ref = mix.mean(0)
    mean, std = ref.mean(), ref.std() + 1e-8
    mix = (mix - mean) / std
    length = mix.shape[-1]

    def cb(info: dict) -> None:
        try:
            frac = float(info.get("segment_offset", 0)) / max(1, int(info.get("audio_length", length)))
            n = max(1, int(info.get("models", 1)))
            frac = (int(info.get("model_idx_in_bag", 0)) + frac) / n
            progress(0.1 + 0.85 * min(1.0, frac), "Separating bass…")
        except Exception:  # noqa: BLE001 - progress is cosmetic
            pass

    with torch.no_grad():
        out = apply_model(model, mix[None], device="cpu", split=True, overlap=0.25, progress=False, callback=cb)[0]
    out = out * std + mean
    return out[model.sources.index("bass")].mean(0).numpy().astype(np.float32)


def _print_progress(fraction: float, message: str) -> None:
    print(f"PROGRESS {fraction:.4f} {message}", flush=True)


def main(argv: list[str]) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    command, models = argv[0], Path(argv[1])
    if command == "download":
        download(models)
    elif command == "separate":
        import numpy as np

        np.save(argv[3], separate(np.load(argv[2], allow_pickle=False), models, _print_progress))
    else:
        raise SystemExit(f"Unknown command {command}")
    print("DONE", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

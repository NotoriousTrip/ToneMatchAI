"""Phase 3 audio tests with SYNTHETIC signals (no real recordings needed)."""
import json
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from core.app_paths import AppPaths
from core.audio_analyzer import AnalysisError, analyze
from core.audio_loader import AudioLoadError, ffmpeg_exe, load_audio
from core.analysis_pipeline import get_user_sample, run_analysis, set_user_sample
from core.standin_di import standin_di
from core.stem_separator import separate_bass
from core.tone_matcher import match_tone

SR = 44100
rng = np.random.default_rng(1)


def tilted_noise(seconds=6.0, boost_hz=None, boost_db=0.0, sr=SR):
    """White-ish noise shaped like a bass (-6 dB/oct above 100 Hz), optional octave boost."""
    n = int(seconds * sr)
    spec = np.fft.rfft(rng.normal(0, 1, n))
    f = np.fft.rfftfreq(n, 1 / sr)
    shape = 1 / np.maximum(1.0, f / 100.0)
    shape[f < 30] = 0
    if boost_hz:
        band = (f >= boost_hz / np.sqrt(2)) & (f < boost_hz * np.sqrt(2))
        shape[band] *= 10 ** (boost_db / 20)
    x = np.fft.irfft(spec * shape, n)
    return (0.2 * x / np.max(np.abs(x))).astype(np.float32)


def test_loader_wav_section_resample_mono(tmp_path):
    x = np.stack([np.sin(2 * np.pi * 110 * np.arange(48000 * 5) / 48000)] * 2, axis=1) * 0.5
    p = tmp_path / "s.wav"
    sf.write(p, x, 48000)
    clip = load_audio(p, 1.0, 3.0)
    assert clip.sr == SR and clip.samples.ndim == 1
    assert abs(clip.duration_s - 2.0) < 0.01
    st = load_audio(p, mono=False)
    assert st.channels == 2


@pytest.mark.skipif(ffmpeg_exe() is None, reason="FFmpeg not available")
def test_loader_mp3_via_bundled_ffmpeg(tmp_path):
    import subprocess

    wav = tmp_path / "a.wav"
    sf.write(wav, 0.3 * np.sin(2 * np.pi * 220 * np.arange(SR * 3) / SR), SR)
    mp3 = tmp_path / "a.mp3"
    subprocess.run([ffmpeg_exe(), "-loglevel", "error", "-i", str(wav), str(mp3)], check=True)
    clip = load_audio(mp3, 0.5, 2.5)
    assert abs(clip.duration_s - 2.0) < 0.1


@pytest.mark.parametrize("name,data,msg", [
    ("x.txt", b"hello", "not supported"),
    ("empty.wav", b"", "empty"),
    ("bad.mp3", b"\x00\x01garbage" * 50, "could not be decoded"),
])
def test_loader_errors(tmp_path, name, data, msg):
    p = tmp_path / name
    p.write_bytes(data)
    with pytest.raises(AudioLoadError, match=msg):
        load_audio(p)


def test_loader_section_errors(tmp_path):
    p = tmp_path / "s.wav"
    sf.write(p, np.zeros(SR * 3) + 0.1, SR)
    with pytest.raises(AudioLoadError, match="only"):
        load_audio(p, 10, 20)
    with pytest.raises(AudioLoadError, match="at least"):
        load_audio(p, 1, 1.5)


def test_silence_is_rejected_and_gate_ignores_gaps():
    with pytest.raises(AnalysisError, match="silent"):
        analyze(np.zeros(SR * 5, dtype=np.float32), SR)
    x = tilted_noise(4)
    gapped = np.concatenate([x, np.zeros(SR * 8, dtype=np.float32), x])
    a, b = analyze(x, SR), analyze(gapped, SR)
    assert abs(a.active_seconds * 2 - b.active_seconds) < 0.6
    for hz in a.band_db:  # silence does not change the spectrum shape
        assert abs(a.band_db[hz] - b.band_db[hz]) < 1.0


def test_level_independent():
    x = tilted_noise()
    a, b = analyze(x, SR), analyze(x * 0.05, SR)
    assert all(abs(a.band_db[h] - b.band_db[h]) < 0.1 for h in a.band_db)


@pytest.mark.parametrize("hz,db", [(125, 9.0), (2000, -9.0), (500, 6.0)])
def test_known_tilt_gives_expected_sign_and_size(hz, db):
    user = analyze(tilted_noise(), SR)
    song = analyze(tilted_noise(boost_hz=hz, boost_db=db), SR)
    m = match_tone(song, user, intensity=1.0, limit_db=12)
    g = m.profile.graphic_eq
    assert np.sign(g[hz]) == np.sign(db)
    peak = max(g, key=lambda k: abs(g[k]))
    assert peak == hz
    # smoothing (x0.5 centre) and boost softening (x0.75) shrink it; it must stay substantial
    expected = abs(db) * 0.5 * (0.75 if db > 0 else 1)
    assert expected * 0.6 <= abs(g[hz]) <= abs(db)
    # level compensation goes against the change
    assert np.sign(m.profile.level_db) in (0, -np.sign(db))


def test_identical_signals_give_flat_eq():
    x = analyze(tilted_noise(), SR)
    m = match_tone(x, x)
    assert all(v == 0.0 for v in m.profile.graphic_eq.values()) and m.profile.level_db == 0.0


def test_clamping_intensity_and_fallback_bands():
    user = analyze(tilted_noise(), SR)
    song = analyze(tilted_noise(boost_hz=250, boost_db=-30), SR)
    m = match_tone(song, user, intensity=1.0)
    assert m.profile.graphic_eq[250] == -6.0 and any("limited" in n for n in m.notes)
    assert match_tone(song, user, intensity=1.0, limit_db=50).profile.graphic_eq[250] >= -12
    half = match_tone(song, user, intensity=0.25, limit_db=12).profile.graphic_eq[250]
    assert -6 < half < 0
    assert match_tone(song, user, intensity=0).profile.graphic_eq[250] == 0
    song_hi = analyze(tilted_noise(boost_hz=4000, boost_db=9), SR)
    fb = match_tone(song_hi, user, intensity=1.0, max_reliable_hz=1000, reliable_source=False)
    assert all(fb.profile.graphic_eq[h] == 0 for h in (2000, 4000, 8000, 16000))
    assert "fallback" in fb.confidence
    with pytest.raises(ValueError):
        match_tone(song, user, intensity=1.5)


def test_standin_is_labelled_absolute_guess():
    a = analyze(standin_di(), SR)
    assert a.band_db[65] > a.band_db[8000]  # bass-like
    m = match_tone(a, a, user_is_standin=True)
    assert m.absolute_guess and "absolute guess" in m.confidence


def test_fallback_separation_and_pipeline(tmp_path, monkeypatch):
    import core.stem_separator as ss

    monkeypatch.setattr(ss, "separation_installed", lambda _p: False)
    paths = AppPaths(tmp_path / "data").ensure()
    song = tmp_path / "song.wav"
    sf.write(song, tilted_noise(8, boost_hz=125, boost_db=6), SR)
    stem = separate_bass(song, paths)
    assert stem.method == "lowpass_fallback" and not stem.reliable and "Less reliable" in stem.note
    user = tmp_path / "di.wav"
    sf.write(user, tilted_noise(8), SR)
    set_user_sample(paths, user)
    assert get_user_sample(paths) == user
    out = run_analysis(song, paths, start_s=1, end_s=7, user_sample=get_user_sample(paths))
    assert out.match.profile.graphic_eq[125] > 0 and "fallback" in out.match.confidence
    assert any("Bass source" in l for l in out.report_lines())
    out2 = run_analysis(song, paths)  # no user sample -> stand-in
    assert out2.match.absolute_guess and "stand-in" in out2.user_sample_label
    set_user_sample(paths, None)
    assert get_user_sample(paths) is None

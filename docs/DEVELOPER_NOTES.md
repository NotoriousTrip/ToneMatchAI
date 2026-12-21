# ToneMatch AI: Phase 1 (OpenStudio connection)

## What it is

ToneMatch AI is a Windows desktop app (Python 3.11 + PySide6) that will generate bass tones and apply them to
OpenStudio's NAM Rack. **Phase 1** proves the hardest part first: take an existing NAM Rack `.ospreset`, import it
into a running OpenStudio automatically, check it really loaded, and be able to restore the previous tone.
Tone generation (Phases 2 to 4) starts only after this works on your PC.

Read [`docs/OPENSTUDIO_FINDINGS.md`](OPENSTUDIO_FINDINGS.md) for the real preset format.

## How it works

1. **Preset reader** (`integrations/openstudio_preset.py`, `juce_valuetree.py`) understands both `.ospreset` forms:
   OpenStudio's binary library file and the JSON Import/Export bundle. It checks versions, the Bass/Guitar profile and
   whether the referenced `.nam` and IR files exist.
2. **Bridge** (`integrations/openstudio_bridge.py`) uses Windows UI Automation to click OpenStudio's own buttons:
   Open preset manager → Export Current (backup) → Import → file dialog → confirm name.
3. **Validator** (`integrations/openstudio_validator.py`) checks OpenStudio's preset folder on disk afterwards.
   The app says **Preset Applied** only when the rack shows the new preset name *and* the library file and its
   metadata point at ToneMatch AI's file. Otherwise it says **Verification Required** or **Error**.
4. **Selectors** (`integrations/openstudio_selectors.py`) list every control it looks for, with the OpenStudio source
   line it came from. The **Connection Wizard** confirms them on your OpenStudio version and saves them.

Safety rules built in: stops if OpenStudio is not running, if 0 or 2+ NAM Rack windows are open, if you have not
confirmed the rack is your bass rack, if it is playing/recording, or if an unknown dialog is open; never dismisses
unknown dialogs; never saves your project; never overwrites presets (names get `- 001`, `- 002` …); stops if the
backup fails (unless you tick the override); every step has a timeout; one apply at a time.

## Step by step: install (Windows 10/11)

1. Install **Python 3.11 (64-bit)** from python.org. Tick "Add python.exe to PATH".
2. Copy the `ToneMatchAI` folder to your PC, e.g. `C:\Users\<you>\ToneMatchAI`.
3. Open **PowerShell** in that folder and run:
   ```powershell
   py -3.11 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install --upgrade pip
   pip install -r requirements.txt
   ```
   (If activation is blocked: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.)
4. Start the app: `python main.py`

Data is stored in `%LOCALAPPDATA%\ToneMatchAI\` (`presets, captures, impulse_responses, analysis, backups, logs, config, staging`).

## Step by step: first connection

1. Open OpenStudio and your project. On the **bass track** click **FX** and open the **OpenStudio NAM Rack** window.
   Close any other NAM Rack windows. Stop playback.
2. In ToneMatch AI go to **OpenStudio Connection** → **Connection Wizard… → Run checks**.
   It opens the Preset Library and the Import dialog, then **cancels** it. Nothing changes.
3. Every line should say PASS. If not, run the inspector (below) and send me the output.

## Step by step: apply a preset (MVP acceptance test)

1. In OpenStudio, save a tone, then in the Preset Library use **⋯ → Export** on it (or use any `.ospreset` you exported).
2. In ToneMatch AI click **Choose .ospreset…**. Check the summary (form, version, profile, missing files).
3. Tick **"The single open NAM Rack window belongs to my bass track"**.
4. Click **Apply to OpenStudio**. Watch the Activity log. Expected: *Preset Applied*.
5. Click **Restore Previous Tone** to import the automatic backup.

## Tools

* `python scripts/inspect_openstudio.py --window "NAM Rack" --types Button,Edit,ComboBox,Text --check-selectors`
  lists what UI Automation can see (read-only, never clicks).
* `python scripts/inspect_preset.py "path\to\file.ospreset" --all` shows what is inside a preset (any OS).
* `python scripts/build_windows.py` builds a portable `dist\ToneMatchAI\ToneMatchAI.exe` with PyInstaller.

## Tests

```powershell
python -m pytest -q                     # mocked + unit tests, any OS
$env:TONEMATCH_RUN_INTEGRATION="1"
$env:TONEMATCH_TEST_PRESET="C:\path\to\real-export.ospreset"
python -m pytest -q tests\test_windows_integration.py   # REAL OpenStudio, imports a preset
```

* `test_juce_valuetree.py`, `test_preset_generator.py`, `test_validator.py`: unit tests on **synthetic** presets built
  from source property names (not real exports).
* `test_openstudio_bridge.py`: **mocked**. A fake OpenStudio simulates the behaviour read from source. It proves the
  workflow logic only, not that real OpenStudio behaves this way.
* `test_windows_integration.py`: **real** integration tests. Skipped unless you enable them on Windows. **Not run yet.**

## Verified vs unverified

| Item | Status |
|---|---|
| Binary library format, property ids, ranges, versions | Verified **in source** only |
| JSON Import/Export bundle shape | Verified **in source** only |
| Library folder `%APPDATA%\OpenStudio\Presets\OpenStudio_NAM_Rack` | Verified in source; MSIX path unverified |
| Import flow (button names, dialog titles, Enter to confirm, status text) | Verified in source; **not yet seen on Windows** |
| WebView2 exposes those names to UI Automation | **Unverified** (wizard/inspector will tell) |
| Setting the name prompt / reading the preset combobox via UIA | **Unverified** (has keyboard fallback) |
| Transport detection via the Play button's enabled state | **Unverified**; falls back to asking you |
| Install detection (Inno registry key, MSIX package) | From packaging files; unverified on a PC |
| Codec round-trip, bundle wrapping, EQ edits, workflow rules | Unit/mocked tests pass in a Linux container |
| Real import + verification + restore on Windows | **Not tested. No integration test has been run.** |

## Known limits

* OpenStudio's rack window does not show the track name, so ToneMatch AI relies on "exactly one rack open + your confirmation".
* Each apply adds the preset (and each Restore adds the backup) to your OpenStudio preset library under a unique name.
  ToneMatch AI never deletes OpenStudio presets.
* Portable-state bundles (from **Export Current**) can be imported but not edited yet.

## Phase 2 and 3: generate a tone from a song (Tone Generator + My Equipment)

1. **My Equipment**: record 20-30 s of your bass played *dry* (DI: tone controls flat, no amp sim/effects) with
   **Record**, or **Import recording…**. Until you do, a *synthetic stand-in* is used and every result says it is an
   absolute guess.
2. Optional, better results: install bass separation (~1 GB, CPU only) and press **Download separation model** on
   My Equipment (~84 MB, stored in `%LOCALAPPDATA%\ToneMatchAI\models`):
   ```powershell
   pip install -r requirements-separation.txt
   ```
   Without it the song's full mix is analysed with a low-pass focus and labelled *less reliable*.
3. **Tone Generator**: **Choose song…** (MP3/WAV/FLAC/M4A/OGG; FFmpeg is bundled), set the section (or *Entire song*)
   and the intensity (default 75 %), press **Analyze**. The EQ sliders are filled with a conservative suggestion
   (cuts to -6 dB, boosts to +4 dB, none at 4 kHz and above, level compensated and never above 0 dB). Tweak them if you like.
4. Pick a **template preset** (a tone you saved in the NAM Rack's Preset Library, with your amp capture loaded),
   tick the safety box, then **Apply to OpenStudio**. **Restore Previous Tone** undoes it.

Only the Graphic EQ is changed in the template; everything else (capture, cab, other controls) stays exactly as saved.
OpenStudio hides the Graphic EQ until an amp capture is loaded in the rack, so load one to hear the EQ.

## Phase 4: gear research, capture library, compression/drive, Hybrid mode

### What it is
* **Mode selector** on the Tone Generator: *Title + Artist* (no audio), *Audio* (Phase 3 analysis) and *Hybrid* (audio for EQ/compression/drive, gear info for the amp capture).
* **Gear database** `config/gear_db.json`: 11 bassists. Every fact is `verified`, `reported` or `estimate` and names its source(s); nothing was invented, and facts that could not be confirmed were left out. Unknown artists get a genre/style approximation labelled "Estimate: no verified gear information". Title + Artist mode never analyses audio and says so.
* **Research providers** (`core/gear_research.py`): `LocalDBProvider` (default) and a `WebResearchProvider` stub that is disabled unless `<data>\config\research.json` contains `{"web_research": {"enabled": true}}`. No paid API is used or needed.
* **Capture / IR library** (My Equipment page): `.nam` captures and cab IRs are copied into `<data>\captures` / `<data>\impulse_responses` and indexed in `<data>\captures.db` (SQLite) with amp type, instrument, gear, tone, architecture, license and source. ToneMatch AI recommends the best capture for a suggestion; you load it in the NAM Rack yourself. It never creates captures from songs. If nothing fits, it says which kind of capture to obtain and the tone falls back to EQ.
* **Compression/drive estimates** (`core/dynamics_estimator.py`): crest factor, transient punch and odd/even/upper harmonics of the separated bass, compared with your dry sample when you have a real one. Both stay off unless the evidence is clear (separated bass plus your own sample); drive also needs **Allow drive**. Capped (compression ≤ 0.35, mix 0.4, drive ≤ 0.25), output levels kept at 0 dB.
* **Signal chain** view: Compressor → Drive → NAM Amp → Cab IR → Graphic EQ → Output, with editable compressor/drive values before Apply.

### Compressor/drive parameter mapping
Ranges come from OpenStudio's own source (`AudioEngine.cpp`, `addContinuousParam`). A mapping is only used by default once it has been verified on a real apply (`VERIFIED_DYNAMICS_PARAMS` in `integrations/tone_translation.py`); until then the template's values are kept and the parameter is listed as unmapped. The *Allow compressor/drive mappings that are not verified yet* checkbox exists for that verification run only.

| Setting | OpenStudio id | Range |
|---|---|---|
| Compressor on/off | `compressorEnabled` | 0/1 |
| Amount | `compressorComp` | 0–1 |
| Attack | `compressorAttackMs` | 0.1–50 ms |
| Release | `compressorReleaseMs` | 50–1000 ms |
| Mix | `compressorMix` | 0–1 |
| Level | `compressorVolumeDb` | ±18 dB |
| Drive on/off | `precisionDriveEnabled` | 0/1 |
| Drive | `precisionDriveDrive` | 0–1 |
| Bright | `precisionDriveBright` | 0–1 |
| Level | `precisionDriveVolumeDb` | ±12 dB (OpenStudio default +9) |

All ten compressor/drive mappings above were verified on Windows with OpenStudio 0.1.09 on 2026-12-11 (library file and the rack's PEDALS page), so they are used by default. Drive on/off was only exercised with drive switched off.


### Noise safety (0.1.1)
* `core/tone_safety.py` holds the EQ limits, the level compensation and the clipping check used on My Equipment (warning above -3 dBFS). `integrations/noise_check.py` lowers a tone's levels to the template's average loudness and builds the **Noise check** shown before Apply.
* Title + Artist mode never switches the compressor or drive on. Gear and genre hints are shown as text only.
* Loudness is an average over typical bass energy, not a guarantee for every single note. Input, amp and output gains are never written; gain in the template itself is only reported.

## Phase 5: Preset Library, restore history, profiles, settings, previews

* **Preset Library** page (`core/preset_database.py`, SQLite `<data>\presets.db`, schema versioned with `PRAGMA user_version` and append-only migrations). Every preset the Tone Generator generates is recorded automatically: song, artist, instrument, created/modified, file, template, equipment profile, mode, analysis method, sources, confidence, rating, favorite, tags, notes and the full ToneProfile. Search by text (also tags), artist, tag and favorites; edit details; **Edit tone…** reopens it in the Tone Generator (Generate/Apply then updates that record); Apply; Duplicate; Delete.
* **Delete is safe**: it removes the record and ToneMatch AI's own generated file in `<data>\presets` only. Captures, IRs, templates, backups and OpenStudio's library are never touched. *Remove OpenStudio's copy…* is a separate button that asks first and sends only `<OpenStudio library>\<applied name>.ospreset` (+ metadata) to the Recycle Bin.
* **Restore with full history** (`core/restore_history.py`): every Apply makes exactly one backup and pushes it on a stack (`<data>\config\restore_history.json`). Each Restore re-imports the newest valid backup, says which tone you return to (the rack's preset name before that Apply), and then steps further back next time. A Restore never makes a backup. Missing or invalid backups are skipped and reported; with none left it says so.
* **Equipment profiles** (My Equipment): several rigs; the first comes from `config/default_equipment.json`. Each profile keeps its own dry bass sample.
* **Settings** page: default matching intensity, UI/import timeouts, data folder (open it, or move it for the next start), separation model status/download, log folder.
* **First run**: ToneMatch AI looks for OpenStudio, explains the steps and offers the Connection Wizard. When OpenStudio's version changes it says so and asks to re-run the wizard (selectors are kept per version).
* **Status bar** at the bottom shows the same 8 connection statuses on every page.
* **Previews**: *▶ Song section* plays the chosen part of the song (original audio). *▶ EQ-only preview* plays your dry sample through an approximation of the Graphic EQ and is labelled "EQ-only preview, not the full rack": the amp capture, cab, compressor and drive are not rendered.

## Phase 6: packaged app

* Build: `pip install pyinstaller==6.22.3`, then `python scripts/build_windows.py --out <folder>`. It makes the app folder, the portable zip and, when Inno Setup 6 is installed, the per-user installer (`packaging/ToneMatchAI.iss`). The build stops if a file contains this PC's user name, project path or test-data folder.
* `scripts/make_assets.py` redraws the icon and rebuilds `THIRD_PARTY_LICENSES.txt`. Run it when dependencies change.
* **Bass-separation add-on** (`core/separation_addon.py`): the packaged app does not include torch. On request it downloads the official embeddable Python and the wheels pinned by SHA-256 in `config/separation_addon.json` into `<data>\separation_addon`, then runs `core/separation_worker.py` there as a separate process. Update the pins with `scripts/make_addon_lock.py`.
* `ui/workers.py` keeps a finished task's signal object alive until the window has handled its result. Before this, a result could be lost when the window was busy.
* `HANDOFF.md` is the guide for the person who receives the app. No captures, IRs or music are bundled.

## 0.2.0: UI overhaul (visual only)

* Colourway: deep orange `#D94F00`, light orange `#FF9A3C`, dark green speckles, on warm near-black panels. All colours live in `ui/styles.qss` and the palette in `ui/theme.py`.
* `ui/theme.py`: `PatternBackground` paints the orange swirl (`assets/theme/pattern.png`) behind the window under a dark veil; `HeaderBanner` shows it at full colour with the app name; `Knob` is a rotary control bound to an existing spin box (drag up/down, mouse wheel, double-click resets, Shift for fine moves; the spin box still holds the value and stays usable by keyboard); `FaderSlider` adds a dB scale to the EQ sliders.
* Check boxes are drawn as on/off switches, sliders as mixer faders, the primary action buttons as orange pills.
* `scripts/make_theme_assets.py` re-draws the swirl and the switch/arrow images from maths (no source image). The files are committed; run it only when the theme colours change.
* No behaviour changed: same controls, same values, same order. `tests/test_theme.py` checks the assets, the stylesheet paths and that the knobs set exactly the values the spin boxes report.

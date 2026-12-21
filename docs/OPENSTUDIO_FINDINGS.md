# OpenStudio preset format and import workflow (findings)

## Observed on a real Windows 11 PC, 2026-12-11 (OpenStudio 0.1.09, Inno install at D:\OpenStudio)

Real Apply ("Preset Applied") and Restore both passed after the fixes below. Where this section and the
source-derived sections further down disagree, this section wins.

* `state.dataBase64` in a real per-preset **Export** is **JUCE `MemoryBlock::toBase64Encoding`** text
  (`"17800.OAWYtMEc…"`), not RFC base64. OpenStudio rejects standard base64 with "Preset data could not be imported".
  Implemented in `integrations/juce_base64.py`. Decoding the real export gives the library file byte for byte.
* **Export Current** produces a portable state: `state = {schemaVersion, chain, fxIndex, name, values, modelState,
  visualization, uiState, dspState}`, plus `appVersion` at the top level. Importing it works (that is how Restore runs).
* NAM Rack window title: `OpenStudio NAM Rack`, class `JUCE_1a2667d687d`. The main window is titled `OpenStudio`.
* There is no "Open preset manager" button and no preset ComboBox. The header has one Button, class `preset-title`,
  named `Open preset library. Current preset: <label>`. It supports only ExpandCollapse and LegacyIAccessible, not Invoke.
  Its label did **not** change after an import, so the loaded preset is read from the library's `CURRENT PRESET` text.
* Preset Library buttons: `Import`, `Export Current`, `Save As`, `Refresh`, `Cancel` (class `nam-preset-secondary`),
  `Load Preset`. The name prompts are Edits named `Import preset` / `Export current rack`, and their Cancel has class
  `nam-rack-prompt-cancel`. Status texts seen: `Imported <name>`, `Exported <name>`, `Import canceled`, `Export canceled`,
  `Preset data could not be imported`.
* The native file dialogs (`Import NAM Rack Preset`, `Export NAM Rack Preset`, class `#32770`) appear in UIA as
  **children of the rack window**, not as top-level windows. The Open dialog's file-name Edit is id 1148, the Save
  dialog's is id **1001**. Setting the path through ValuePattern is not committed (the file was saved under OpenStudio's
  prefilled name in its current folder). Typing the path works.
* Transport: two Play buttons (toolbar and transport bar). When stopped, Play is enabled and Stop/Pause are disabled.
  WebView2 exposes the disabled state through UIA.
* pywinauto 0.6.9 `descendants()` rejects `auto_id`/`title_re`, so those are filtered in Python.

Source inspected: `github.com/sdevil7th/OpenStudio`, commit `fbb1ed0` (8 Nov 2026), JUCE pinned at 9.0.1.
Docs: repository `docs/nam-rack.md`, `docs/USER_MANUAL.md`, and openstudio.org.in/docs/nam-rack-setup.
Everything below is read from source code. None of it has been observed on a running Windows install yet.

## 1. The big surprise: `.ospreset` is two different formats

| | Library file | Import/Export bundle |
|---|---|---|
| What it is | OpenStudio's own stored copy of a saved preset | The file you get from **Export** / give to **Import** |
| Where | `%APPDATA%\OpenStudio\Presets\OpenStudio_NAM_Rack\<name>.ospreset` | Anywhere you choose |
| Encoding | **Binary** JUCE `ValueTree` (not JSON) | UTF-8 **JSON** |
| Written by | `AudioEngine::saveBuiltInFXPreset` → `OpenStudioNAMRack::getTonePresetStateInformation` | `NAMRackPanel.tsx` `writePresetBundle` |
| Sidecar | `<name>.ospreset.metadata.json` (folder, tags, notes, `sourcePath`, `importedAt`) | none |

Both use the `.ospreset` extension. A Microsoft Store (MSIX) install may keep the library under
`%LOCALAPPDATA%\Packages\SouravDas.OpenStudio_*\LocalCache\Roaming\OpenStudio\...` instead (Windows redirect, unverified).

### 1a. Library file (binary ValueTree)

Root tree type `OpenStudioNAMRack`, flat list of properties, no children. Encoding per JUCE 9.0.1
`ValueTree::writeToStream` (type string, compressed-int property count, name + typed `var` per property, child count).
Implemented byte-for-byte in `integrations/juce_valuetree.py`.

Key properties (all numbers are doubles unless noted):

* Versioning: `namEffectsDspVersion` (int, current **20**), `tonePresetStateVersion` (int, **1**, added for tone presets),
  `cabEngineVersion` (3), `reverbEngineVersion` / `reverbDspVersion` (5), `namModelSizeStateVersion` (2), `calibrationStateVersion` (1).
* Profile: `instrumentProfile` 0 = Guitar, 1 = Bass.
* Asset references (plain absolute paths, files are **not embedded**): `ampModelPath`, `pedalModelPath` (`.nam`), `cabIRPath`;
  plus `ampDeclaredCaptureType`, `pedalDeclaredCaptureType`.
* Graphic EQ (post-cab): `eq65Db, eq125Db, eq250Db, eq500Db, eq1kDb, eq2kDb, eq4kDb, eq8kDb, eq16kDb` (−12…+12 dB),
  `eqHPFHz` (0 = Off, else 20…500 Hz), `eqLPFHz` (24000 = Off, else 3000…20000 Hz), `eqHPFLastActiveHz`, `eqLPFLastActiveHz`,
  `eqLevelDb` (−12…+12), `eqEnabled` (0/1). In Bass mode the 65 Hz band is a low shelf; 16 kHz is always a high shelf.
* Others with source ranges: `inputTrimDb`/`outputTrimDb` (−24…+24), `ampGainDb` (−24…+24), `ampOutputDb` (−24…+12),
  `bassDb/midDb/trebleDb/presenceDb` (−12…+12), compressor (`compressorEnabled`, `compressorComp` 0…1, `compressorAttackMs` 0.1…50,
  `compressorReleaseMs` 50…1000, `compressorMix` 0…1, `compressorVolumeDb` −18…+18), Precision Drive, Distortion (`chaos*`),
  Fuzz, Octaver, PRE EQ (`preEq120Db` … `preEq12kDb`), cab, room, doubler, chorus/flanger, delay, reverb, `uiStateJSON` (a JSON string).
* Removed on save: `calibrationReferenceDbu` (device calibration does not travel with a tone).

Ranges come from `AudioEngine.cpp` (`addContinuousParam` list for the rack) and the clamps in `OpenStudioNAMRack::setStateInformation`.

### 1b. Import/Export bundle (JSON)

```json
{
  "schemaVersion": 1,
  "kind": "openstudio.namRackPreset",
  "app": "OpenStudio",
  "appVersion": "…",
  "pluginName": "OpenStudio NAM Rack",
  "presetName": "My Tone",
  "exportedAt": "2026-12-11T18:00:00.000Z",
  "metadata": { "folder": "Studio", "tags": ["…"], "notes": "…", "exportedAt": 1765476000000 },
  "state": { "format": "openstudio.ospreset.base64", "dataBase64": "<library file bytes>" }
}
```

`state` has two shapes:
* **Stored payload** (per-preset **Export** in the library): `format` + base64 of the binary library file. ToneMatch AI can read and edit this.
* **Portable state** (**Export Current**): a JSON object from `getBuiltInPluginState`. Its internal layout is not documented,
  so ToneMatch AI imports it unchanged and does not edit it until a real one has been inspected.

## 2. Versioning and migration

On load OpenStudio runs `OpenStudioNAMRack::migratePresetStateToCurrent` / `canonicalizeNAMRackPresetTree`, fills missing
fields with defaults, prunes retired ones (e.g. `tapeEcho*`), and may rewrite the library file to the current form.
Non-finite numbers are dropped. ToneMatch AI therefore only *edits* presets whose `namEffectsDspVersion` is 20 and
`tonePresetStateVersion` is 1, and imports anything else untouched (OpenStudio migrates it).

## 3. Import workflow inside OpenStudio (what ToneMatch AI automates)

1. In the NAM Rack window, the button **Open preset manager** (top-right) opens the **Preset Library** dialog.
2. **Import** opens a *native Windows* file dialog titled **Import NAM Rack Preset** (filter `*.ospreset;*.json`).
3. OpenStudio parses the JSON, then shows a small prompt **Import preset** prefilled with `presetName`. **Enter** confirms.
4. Names must be unique (case-insensitive) or the import stops with "A preset named … already exists".
5. OpenStudio captures a rollback of the current rack, saves the library file, **loads it into the rack**, reads it back,
   writes the sidecar (`sourcePath` = imported file), then shows **Imported <name>**. Any failure rolls back and shows a message.
6. The rack's preset box (accessible name **Current Preset or Template for Current Capture**) then shows the preset name;
   an edited tone shows a trailing ` *`.

So Import **already applies** the preset; no separate Load step is needed.

Facts that shaped the design:
* There is **no command-line, IPC or keyboard shortcut** for presets. UI Automation is the only supported route.
* Built-in editor windows (the NAM Rack) are separate native windows **titled with the effect name only**, so the track
  cannot be read from the window. ToneMatch AI requires exactly one open NAM Rack window plus the user's confirmation.
* The file dialogs are standard Windows dialogs (reliable UIA: file-name box id 1148, OK id 1, Cancel id 2).
* The rest is React inside WebView2; UIA names come from `aria-label`/text. Chromium exposes these, but it still has to be confirmed.
* Missing NAM/IR files show a recovery card with **Locate / Replace / Bypass**.
* Backup uses OpenStudio's own **Export Current** (prompt "Export current rack", then save dialog "Export NAM Rack Preset").

## Phase 2, observed on Windows 2026-12-11 (OpenStudio 0.1.09)

* A generated preset (real "Bass preset" library file as template, eq125Db +6, eq2kDb -6, eqEnabled 1) imported as
  "Imported ToneMatch EQ Test - 001". OpenStudio's stored library file had all 13 EQ values as requested, and **no other
  property differed** from the generated tree (no canonicalisation on this file).
* Rack sliders expose UIA RangeValue (Input, Gate, Output, Doubler Mix/Delay/Spread were readable on the main page).
* The rack's page tabs are Buttons class `nav-item` (PEDALS, AMP, CAB, EQ, POST). With **no amp capture loaded**, the EQ
  page shows only a Button class `nam-amp-required-callout` named "Load an amp capture to use the graphic EQ" and no EQ
  sliders, so EQ values cannot be read from the UI in that state. EQ slider names with a capture loaded are still unknown.
* The Preset Library modal closes a moment after its Cancel; code must wait before reading the rack.
* Restore of an "Export Current" backup: "Imported ToneMatch Restore - 001", stored EQ back to 0 / eqEnabled 0.

## Phase 3, observed on Windows 2026-12-11

* With an amp capture loaded, the rack's EQ page exposes Sliders (RangeValue) named `65 Hz`, `125 Hz`, `250 Hz`,
  `500 Hz`, `1 kHz`, `2 kHz`, `4 kHz`, `8 kHz`, `16 kHz`, `High-pass filter` (0 = off), `Low-pass filter`
  (24000 = off) and `Output level` (= eqLevelDb). All read back exactly what was applied. eqEnabled is not a slider.
* Loading a local capture: amp card Button "Choose a local .nam capture. Current: …" opens a Capture Library modal;
  its Button "Choose Local .nam…" opens a native dialog titled "Select an amp NAM capture" (file box id 1148). The
  capture enters Preview until the Button "Use Capture" is pressed.
* "Save Preset" (class preset-save) opens a "Save NAM Preset" modal: Edit fields for preset name (prefilled with the
  capture name), song, artist, genre, tags, Source URL, License, Notes; ValuePattern SetValue works when followed by a
  keystroke. The License field did not appear in the saved sidecar.
* TONE3000 sign-in: OpenStudio had nothing listening on 127.0.0.1:18762 after the browser login, so the callback failed.

## Phase 4: observed on Windows (OpenStudio 0.1.09, 2026-12-11)

* Compressor and Precision Drive values written into a template's ValueTree are imported and stored exactly (library file re-read after Import): `compressorEnabled`, `compressorComp`, `compressorAttackMs`, `compressorReleaseMs`, `compressorMix`, `compressorVolumeDb`, `precisionDriveEnabled`, `precisionDriveDrive`, `precisionDriveBright`, `precisionDriveVolumeDb`. No other property changed.
* Rack PEDALS page (Button class `nav-item` "PEDALS") exposes them as Sliders with RangeValue: "Comp" 0..1, "Attack" 0.1..50, "Release" 50..1000, "Tone" -6..6, "Mix" 0..1, "Level" -18..18 (compressor), "PD Drive" 0..1, "PD Volume" -12..12, "PD Bright" 0..1, "PD Attack" 0..1, "Drive Gate" 0..1. On/off are Buttons "Compressor" and "Precision Drive" with TogglePattern (1 = on). Ranges match `AudioEngine.cpp`.
* The same page also shows Fuzz, Octave, EQ Boost and Dist pedals; ToneMatch AI does not map them.
* File dialog: typing a long path as keystrokes broke when another window took the focus mid-typing (the rest of the keystrokes went to that window). The bridge now sets the path with WM_SETTEXT and types only "{END} space backspace", and only while the dialog is the foreground window. Focusing the file-name box selects its text, so the {END} matters.
* "Restore Previous Tone" restores the tone from before the *last* Apply; after two Applies the original is in the older backup in `<data>\backups`.

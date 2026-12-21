# ToneMatch AI

![The Tone Generator page](docs/images/tone_generator.png)

## What it is

ToneMatch AI is a Windows desktop app that suggests a bass tone for a song or an artist and loads it into the **NAM Rack** in OpenStudio. You can always go back to the tone you had before.

It needs a 64-bit Windows 10 or 11 PC, OpenStudio (tested with version 0.1.09) and a bass connected to the PC. You also need your own bass amp capture (a `.nam` file); none is included.

## How it works

1. **Suggest.** *Title + Artist* mode uses a small built-in list of players and their gear. *Audio* mode compares a song with a dry recording of your bass. *Hybrid* uses both.
2. **Adjust.** The app fills in the EQ, and the compressor and drive when the evidence is clear. You can change any value.
3. **Apply.** The app backs up your current tone, then clicks through OpenStudio's own Import window to load the new one and checks that it loaded.
4. **Go back.** *Restore Previous Tone* steps back one tone at a time.

Suggestions are estimates, and the app labels how confident it is.

## Step by step: use it

- [Illustrated how-to (PDF)](docs/ToneMatch_AI_How_To.pdf): every step with pictures.
- [Getting started](HANDOFF.md): the short version, with troubleshooting.

## Step by step: run it from source

1. Install Python 3.11 (64-bit).
2. Open PowerShell in this folder and run:

   ```powershell
   py -3.11 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   .\.venv\Scripts\python.exe main.py
   ```

3. Run the tests with `.\.venv\Scripts\python.exe -m pytest -q`.
4. To build the portable app, install `pyinstaller==6.22.3` and run `python scripts/build_windows.py --out <folder>`.

## More detail

- [Developer notes](docs/DEVELOPER_NOTES.md): the build history, phase by phase. Some early status tables describe phase 1 only.
- [OpenStudio findings](docs/OPENSTUDIO_FINDINGS.md): the preset format and how the connection works.

## Licence

ToneMatch AI's own code is under the [MIT licence](LICENSE). The software bundled in the app download keeps its own licences, listed in [THIRD_PARTY_LICENSES.txt](THIRD_PARTY_LICENSES.txt).

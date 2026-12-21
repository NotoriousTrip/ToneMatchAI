# ToneMatch AI: getting started

ToneMatch AI suggests a bass tone for a song or an artist and loads it into the **NAM Rack** in OpenStudio. You can always go back to the tone you had before.

**For every step with pictures, open `ToneMatch_AI_How_To.pdf`** in this folder. This page is the short version.

You need a 64-bit Windows 10 or 11 PC, OpenStudio, and a bass connected to the PC. You don't need Python or an administrator password.

## 1. Install ToneMatch AI

1. Right-click **ToneMatchAI-0.2.0-portable.zip**, choose **Extract All**, then **Extract**. Don't run the app from inside the zip.
2. Open the extracted folder, then the **ToneMatchAI** folder, and double-click `ToneMatchAI.exe`.
3. Windows may show a blue window, **"Windows protected your PC"**. It appears because the app isn't code-signed (a paid certificate), so Windows doesn't know who made it. If you got the file directly from the person who gave you this app, click **More info**, then **Run anyway**. If you got it anywhere else, don't run it.

*If you were given a setup.exe instead:* double-click it, follow the steps, then start **ToneMatch AI** from the Start menu. The Windows warning is the same.

## 2. Prepare OpenStudio

1. Install and start OpenStudio. ToneMatch AI was tested with version 0.1.09.
2. Open your project and select your bass track.
3. On that track click **FX** and open **OpenStudio NAM Rack**. Keep only this one NAM Rack window open.

## 3. Get a bass amp capture

A *capture* (a `.nam` file) is a recording of how a real amp behaves. It makes most of the sound. ToneMatch AI doesn't include one and can't create one from a song.

1. In your web browser, go to **tone3000.com**, sign in, and look for a bass amp. Download the `.nam` file. Check its licence if you plan to publish music with it.
2. Put the file in a folder where it can stay, such as `Documents\Bass captures`. **Don't move or rename it later**: OpenStudio remembers where it is.
3. In the NAM Rack, open the **AMP** page, click **LOCAL** on the amp, then **Choose Local .nam…**, and pick your file. Click **Use Capture** to keep it.
4. Play a few notes. When you hear the amp, save the rack as a new preset in the NAM Rack's Preset Library, with a name such as `My bass amp`. This is your **template**.

*Signing in to TONE3000 inside OpenStudio may fail.* With OpenStudio 0.1.09, the browser login finished but OpenStudio never received it. Downloading from the website, as above, avoids the problem.

## 4. Connect ToneMatch AI to OpenStudio

1. Stop playback and recording.
2. In ToneMatch AI open **OpenStudio Connection** and click **Connection Wizard…**, then **Run checks**. On first start the app offers this by itself.
3. Don't touch the mouse or keyboard while it runs. It opens a file window in OpenStudio and cancels it again. Nothing is changed.
4. Every line should say **PASS**.

If OpenStudio is updated later, ToneMatch AI asks you to do this again.

## 5. Record your bass

ToneMatch AI needs to know how your bass sounds *without* an amp. Skip this and it still works, but the result is more of a guess.

1. Open **My Equipment**. Check that the instrument details are yours, edit them if not, and click **Save equipment**.
2. Set your interface's tone controls flat and turn its effects off.
3. Choose your **Input**, click **Record**, and play 20 to 30 seconds: the open strings, then notes along the neck, at your normal strength. Click the button again to stop.
4. Read the message underneath. If it says the recording is too quiet or too loud, change the level and record again. Aim for peaks between -12 and -6 dB.

## 6. Make a tone

On **Tone Generator**:

1. Choose a **Mode**:
   - **Title + Artist** uses a small built-in list of players and their gear. It needs no audio. If the artist isn't in the list, add a genre.
   - The modes that listen to audio need a song file. Choose one (MP3, WAV, M4A or FLAC) and a part where the bass is easy to hear.
2. Click **Analyze** (in Title + Artist mode the button is called **Suggest**). The app shows which facts have a source and which are estimates.
3. Choose your template (`My bass amp`) under **Template preset**.
4. Adjust the EQ faders, and the compressor and drive knobs, if you like. Give the tone a name.

Drive stays off unless you switch on **Allow drive** before **Analyze** and the song's bass is clearly distorted. You can also switch drive or compressor on yourself in the signal chain.

**EQ-only preview** plays your recording with just the EQ. It isn't the full rack sound, because the amp, compressor and drive aren't included.

## 7. Load it, and go back

1. Stop playback and recording in OpenStudio.
2. Switch on **The single open NAM Rack window belongs to my bass track**.
3. Click **Apply to OpenStudio**. A short **Noise check** shows whether drive and compressor are on and how much the EQ adds. Click **Yes**, then leave the mouse and keyboard alone for a few seconds.
4. To go back, click **Restore Previous Tone**. Each click goes back one tone. The app tells you which tone comes back before it does anything.

ToneMatch AI backs up your current tone before every Apply. It never saves your OpenStudio project; that is up to you.

Every tone you make is kept in **Preset Library**, where you can search, rate, edit, apply or delete it.

## 8. Optional: separate the bass from the song

Without this, ToneMatch AI listens to the whole song and concentrates on the low end, so other instruments get in the way. It labels those results as less reliable.

With the add-on, the bass is separated from the song first. On **My Equipment**, click **Download bass-separation add-on**. It downloads about 255 MB and uses about 1 GB on disk. It comes from python.org, PyPI, pytorch.org and Hugging Face, and then works without internet. Your songs stay on your PC.

## Static or crackling while you play

If you hear static **only while the bass is playing**, the sound is almost always too loud somewhere and distorts. Play the same note for every check, and stop when it's gone.

1. **Your original preset.** Load the preset you used before ToneMatch AI. If the static is there too, ToneMatch AI isn't the cause: go to step 3.
2. **One switch at a time.** Load the ToneMatch preset again. In the NAM Rack, turn off **Precision Drive**, then the **Compressor** (both on the PEDALS page), then the **EQ**. The one that stops the static is the cause. Leave it off and save the preset.
3. **Input level.** Play as hard as you ever do and watch the track's meter in OpenStudio. Peaks should be between **-12 and -6 dB** and never reach red. If they are higher, turn down your interface's USB/OTG volume (on a JOYO) or the rack's **Input** knob.
4. **JOYO Gain.** Keep the **Gain** knob on the JOYO low and its effects off.
5. **Amp capture.** Try a **clean** bass amp capture. High-gain captures distort any bass.
6. **Clicks and pops instead of fuzz?** Then the PC can't keep up. In OpenStudio's audio settings raise the buffer size to **256** or **512**.

Version 0.2.0 has a new look (orange theme, knobs and faders) but works exactly the same. From version 0.1.1, ToneMatch AI leaves drive and compressor off unless the song clearly needs them, doesn't boost the treble, and shows a **Noise check** before every Apply. Tones made with 0.1.0 keep their old settings, so make them again.

## If something goes wrong

| What you see | What to do |
|---|---|
| OpenStudio isn't found | Start OpenStudio first, then click **Refresh** on OpenStudio Connection. |
| More than one NAM Rack is open | Close the others, so only the rack on your bass track is open. |
| The transport is running | Stop playback and recording, then try again. |
| A wizard line says FAIL | Check that the NAM Rack window is open and not minimized, then run it again. |
| Apply stops with a message about the file dialog | Another window took the focus. Close any file window still open in OpenStudio and try again without touching the mouse or keyboard. |
| ToneMatch AI can't control OpenStudio at all | If OpenStudio runs as administrator, start it normally instead. |
| Static or fuzz while you play | See **Static or crackling while you play** above. |
| The tone loads but there is no amp sound | The capture file was moved or deleted. Choose it again in the NAM Rack and save your template again. |
| The template list is empty | Save a preset in the NAM Rack first (step 3), then click **Refresh list**. |
| The add-on download stops | Check the internet connection and click the button again. Finished files are kept. |
| Your antivirus complains | Unsigned apps are sometimes flagged by mistake. Check that the file came from the person who gave you the app before you allow it. |

If you need help, send the file `tonematch.log` from **Settings → Open log folder**. It lists what the app did and any errors. It contains file names and folder paths from your PC, but no audio.

## Your files, updates and removal

- Your presets, recordings and backups are in `%LOCALAPPDATA%\ToneMatchAI`. You can open that folder from **Settings**.
- To update, unzip the newer version and use that one. Your files stay.
- To remove the app, delete the extracted folder. Your files stay in the folder above; delete that folder too if you don't want them any more. If you used a setup.exe, remove the app in Windows **Settings → Apps** instead; it asks whether to delete your data too, and keeps it unless you say yes.
- Presets that OpenStudio imported stay in OpenStudio.

The licences of the software inside ToneMatch AI are in `THIRD_PARTY_LICENSES.txt`.

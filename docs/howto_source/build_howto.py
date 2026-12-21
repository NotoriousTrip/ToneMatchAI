"""Annotate the raw screenshots and build ToneMatch_AI_How_To.html + .pdf."""
import base64
import html
import json
import re
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QMarginsF, QPointF, QRectF, Qt, QUrl
from PySide6.QtGui import QColor, QFont, QImage, QImageReader, QPageLayout, QPageSize, QPainter, QPen
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWidgets import QApplication

RAW = Path(__file__).resolve().parent / "raw"
REL = Path(__file__).resolve().parents[3] / "ToneMatchAI_release"
IMG = REL / "howto_images"
IMG.mkdir(parents=True, exist_ok=True)
app = QApplication(sys.argv)
BRAND = "#D94F00"

# name: (raw file, crop (x, y, w, h) or None, markers, [mask rects])
# A marker is (number, x, y), or (number, control type, start of its text, place[, which one]): the position then comes
# from the raw .json that walk.py saved, so retaken pictures keep correct numbers. Places: "left" of the control,
# on its "corner" (top left), or just "right" of it.
MIC = (302, 658, 790, 24)
SHOTS = {
    "01_openstudio_track": ("os_main", (0, 0, 1000, 488), [(1, 8, 186), (2, 250, 467)], []),
    "02_nam_rack": ("os_amp", (0, 30, 1310, 710), [(1, 455, 238), (2, 790, 82), (3, 590, 517)], []),
    "02b_choose_capture": ("os_amp_menu", (6, 268, 1300, 572), [(4, "Button", "Choose Local .nam", "left")], []),
    "03_welcome": ("01_welcome_open", None, [(1, "Button", "Yes", "left")], []),
    "04_connection_page": ("02_connection_first", (0, 0, 1286, 512),
                           [(1, "ListItem", "OpenStudio Connection", "edge"), (2, "Button", "Connection Wizard", "corner")], []),
    "05_wizard": ("03_wizard_done", None, [(1, 255, 246), (2, 590, 300), (3, 285, 484)], []),
    "06_connected": ("06_connected", (0, 0, 1286, 512), [(1, "Text", "Connected", "right"), (2, "Button", "Refresh", "left")], []),
    "07_my_equipment": ("05_equipment_sample", (0, 0, 1286, 742),
                        [(1, "Text", "Profile:", "left"), (2, "Text", "Bass", "left"), (3, "Button", "Save equipment", "left"),
                         (4, "Text", "Input:", "left"), (5, "Button", "● Record", "corner"), (6, "Button", "Import recording", "left"),
                         (7, "Text", "24.0 s", "left")], [MIC]),
    "08_separation_addon": ("06_equipment_lower", (222, 397, 1046, 540),
                            [(1, "Button", "Download bass-separation", "left"), (2, "Button", "Import .nam", "left")], []),
    "09_title_artist": ("11_title_filled", (0, 0, 1286, 645),
                        [(1, "Text", "Mode", "left"), (2, "Text", "Artist", "left"), (3, "Button", "Suggest", "left"),
                         (4, "ComboBox", "Template preset", "left")], []),
    "10_title_result": ("12_title_chain", (222, 334, 1046, 142), [(1, 243, 394)], []),
    "11_audio": ("15_audio_done", (222, 112, 1046, 384),
                 [(1, "Text", "Mode", "left"), (2, "Button", "Choose song", "left"), (3, "Text", "Section from", "left"),
                  (4, "Text", "Intensity", "left"), (5, "Button", "Analyze", "left"), (6, 243, 394), (7, "Button", "▶ Song section", "left")], []),
    "12_hybrid": ("17_hybrid_ready", (222, 112, 1046, 384),
                  [(1, "Text", "Mode", "left"), (2, "Text", "Artist", "left"), (3, "Button", "Choose song", "left"),
                   (4, "Button", "Analyze", "left")], []),
    "13_signal_chain": ("13_signal_chain", (222, 313, 1046, 388),
                        [(1, "CheckBox", "On", "left", 0), (2, "CheckBox", "On", "left", 1), (3, "CheckBox", "Write compressor", "left"),
                         (4, 283, 440), (5, 264, 503)], []),
    "14_eq_and_apply": ("14_generated", (222, 112, 1046, 626),
                        [(1, 270, 275), (2, "CheckBox", "EQ enabled", "left"), (3, "Button", "Flat", "corner"), (4, "Edit", "Jamerson style", "corner"),
                         (5, "CheckBox", "The single open", "left"), (6, "Button", "Generate", "corner"), (7, "Button", "Apply to OpenStudio", "corner"),
                         (8, "Button", "Restore Previous Tone", "corner"), (9, "Text", "Generated", "left")], []),
    "14b_applied": ("31_applied", (222, 636, 1046, 300), [(1, "Text", "Preset Applied", "left")], []),
    "14c_rack_applied": ("32_rack_applied", (0, 30, 1310, 680), [(2, 316, 123)], []),
    "14d_go_back": ("33_go_back", None, [(1, "Button", "Yes", "left")], []),
    "14e_restored": ("34_restored", (222, 688, 1046, 248), [(2, "Text", "Preset Applied", "left")], []),
    "15_preset_library": ("20_library", None,
                          [(1, "Edit", "", "left", 0), (2, 220, 233), (3, "Text", "Name", "left"), (4, "Button", "Save details", "corner"),
                           (5, "Button", "Edit tone", "corner"), (6, "Button", "Apply to OpenStudio", "corner"), (7, "Button", "Duplicate", "corner"),
                           (8, "Button", "Delete", "corner"), (9, "Button", "Remove OpenStudio", "corner")], []),
    "16_settings": ("21_settings", (0, 0, 1286, 694),
                    [(1, "Text", "Default matching", "left"), (2, "Text", "UI step timeout", "left"), (3, "Button", "Open data folder", "left"),
                     (4, "Button", "Open log folder", "right")], []),
}


def place(raw, mark):
    if len(mark) == 3:
        return mark
    n, kind, text, where, *which = mark
    rects = json.loads((RAW / f"{raw}.json").read_text(encoding="utf-8"))
    hits = [r for r in rects if r[0] == kind and (r[1].startswith(text) if text else not r[1])]
    assert hits, (raw, mark)
    _, _, x, y, w, h = hits[which[0] if which else 0]
    return (n, *{"left": (x - 15, y + h / 2), "right": (x + w + 17, y + h / 2), "corner": (x + 3, y - 1), "edge": (x, y + h / 2)}[where])


def annotate(name):
    raw, crop, marks, masks = SHOTS[name]
    img = QImage(str(RAW / f"{raw}.png")).convertToFormat(QImage.Format_RGB32)
    assert not img.isNull(), raw
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    for x, y, w, h in masks:
        p.fillRect(QRectF(x, y, w, h), QColor("#0d0907"))
        p.setPen(QColor("#F2E6DC"))
        p.setFont(QFont("Segoe UI", 10))
        p.drawText(QRectF(x, y, w, h), Qt.AlignVCenter, "Your audio interface")
    for n, x, y in (place(raw, m) for m in marks):
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 150))
        p.drawEllipse(QPointF(x, y), 15.5, 15.5)  # dark edge: the app is orange too
        p.setPen(QPen(QColor("white"), 2))
        p.setBrush(QColor(BRAND))
        p.drawEllipse(QPointF(x, y), 13, 13)
        f = QFont("Segoe UI")
        f.setPixelSize(16)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(x - 13, y - 14, 26, 26), Qt.AlignCenter, str(n))
    p.end()
    if crop:
        img = img.copy(*crop)
    img.save(str(IMG / f"{name}.png"))


for old in IMG.glob("*.png"):
    old.unlink()
for s in SHOTS:
    annotate(s)


def fig(name, caption, big=False):
    alt = html.escape(re.sub(r"<[^>]+>| ?\(\d\)", "", caption))
    data = base64.b64encode((IMG / f"{name}.png").read_bytes()).decode()
    return f'<figure{" class=big" if big else ""}><img src="data:image/png;base64,{data}" alt="{alt}"><figcaption>{caption}</figcaption></figure>'


def icon():
    """The app's own icon, largest size in the .ico."""
    rd = QImageReader(str(RAW.parents[2] / "assets" / "tonematch.ico"))
    ims = []
    for i in range(rd.imageCount()):
        rd.jumpToImage(i)
        ims.append(rd.read())
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    max(ims, key=lambda im: im.width()).save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(bytes(buf.data())).decode()


def refs(text):
    """(3) in the text -> the same circle as in the pictures"""
    import re
    return re.sub(r"\((\d)\)", r'<span class="n">\1</span>', text)


def sec(num, title, what, how, steps, after=""):
    lis = "".join(f"<li>{s}</li>" for s in steps)
    cls = " class=brk" if num in BREAK else ""
    return refs(f'<section id="s{num}"{cls}><h2>{num}. {title}</h2><p><b class="k">What</b> {what}</p>'
            f'<p><b class="k">How</b> {how}</p><h3>Step by step</h3><ol>{lis}</ol>{after}</section>')


BREAK = set(range(2, 15))
S = []
S.append(sec(1, "Get the app and open it", "ToneMatch AI is a normal Windows program. You don't need Python or an administrator password.",
    "You get one zip file. You unzip it and open the program inside.", [
    "Copy <b>ToneMatchAI-0.2.0-portable.zip</b> to your PC, for example to your Desktop.",
    "Right-click it, choose <b>Extract All</b>, then <b>Extract</b>. Don't open the program from inside the zip.",
    "Open the extracted folder, then the <b>ToneMatchAI</b> folder, and double-click <b>ToneMatchAI.exe</b>.",
    "Windows may show <b>\"Windows protected your PC\"</b>. Click <b>More info</b>, then <b>Run anyway</b>.",
    "Wait a moment. The first start can take about 15 seconds.",
    ], '<div class="smart"><div class="cap">Drawing of the Windows warning (yours may look a little different)</div><b>Windows protected your PC</b>'
       '<p>Microsoft Defender SmartScreen prevented an unrecognized app from starting. <u>More info</u> <span class="n">1</span></p>'
       '<span class="btn">Run anyway</span> <span class="n">2</span></div>'
       '<p class="note"><b>Why the warning?</b> The app has no paid signing certificate, so Windows doesn\'t know who made it. Only continue if you got the file '
       'directly from the person who gave you this guide.</p><p>If you received a <b>setup.exe</b> file instead, double-click it and follow its steps. The warning is the same.</p>'))
S.append(sec(2, "Prepare OpenStudio", "ToneMatch AI changes the sound of one thing: the <b>NAM Rack</b> on your bass track in OpenStudio.",
    "You open your project, then open the NAM Rack from the bass track and leave it open.", [
    "Start OpenStudio and open your project.",
    "On your bass track, click <b>FX</b> (1) and open <b>OpenStudio NAM Rack</b>.",
    "Keep only this one NAM Rack window open. Close any others.",
    "Make sure nothing is playing or recording. OpenStudio should say <b>Stopped</b> (2).",
    ], fig("01_openstudio_track", "OpenStudio: the FX button on the bass track (1) and the Stopped text (2)")))
S.append(sec(3, "Get a bass amp capture", "A <b>capture</b> is a <code>.nam</code> file that behaves like a real amp. It makes most of your sound. ToneMatch AI doesn't include one, and it can't make one from a song.",
    "You download one from a website, load it in the NAM Rack, and save the rack as a preset. That preset is your <b>template</b>: every new tone starts from it.", [
    "In your web browser, go to <b>tone3000.com</b>, sign in, and look for a bass amp.",
    "Download its <code>.nam</code> file. Check its licence if you plan to publish music with it.",
    "Put the file in a folder where it can stay, such as <b>Documents\\Bass captures</b>. Don't move or rename it later, because OpenStudio remembers where it is.",
    "In the NAM Rack, click <b>AMP</b> (1), then <b>LOCAL</b> on the amp (3).",
    "Click <b>Choose Local .nam…</b> (4) and pick your file. OpenStudio only previews it until you click <b>Use Capture</b>.",
    "Play a few notes. You should now hear the amp.",
    "Click <b>SAVE PRESET</b> (2) and give it a name, such as <i>My bass amp</i>.",
    ], fig("02_nam_rack", "The NAM Rack: the AMP page (1), SAVE PRESET (2) and the LOCAL button (3)")
       + fig("02b_choose_capture", "The page that opens, with Choose Local .nam… (4)")
       + '<p class="note"><b>Signing in to TONE3000 inside OpenStudio may not work.</b> In OpenStudio 0.1.09 the browser says you are signed in, but OpenStudio never finds out. Downloading from the website avoids the problem.</p>'))
S.append(sec(4, "First start and the Connection Wizard", "The wizard checks that ToneMatch AI can find the NAM Rack's buttons. You do it once, and again if OpenStudio is updated.",
    "It opens a file window in OpenStudio and cancels it again. It doesn't import, save or change anything.", [
    "On the first start you see a welcome message. If OpenStudio and the NAM Rack are already open, it asks <b>Run the Connection Wizard now?</b> Click <b>Yes</b> (1), as in the first picture.",
    "If they aren't open, the message only shows the status. Click <b>OK</b>, then open OpenStudio and the NAM Rack.",
    "You can start the wizard at any time: open <b>OpenStudio Connection</b> (1) and click <b>Connection Wizard…</b> (2), as in the second picture.",
    "Stop playback and recording, then click <b>Run checks</b> (1), as in the third picture.",
    "Don't touch the mouse or keyboard until it finishes.",
    "Every line should start with <b>PASS</b> (2). Click <b>Close</b> (3).",
    "The status at the top and bottom now says <span class='pill ok'>Connected</span> (1). If it doesn't, click <b>Refresh</b> (2), as in the last picture.",
    ], fig("03_welcome", "The welcome message when OpenStudio and the NAM Rack are open: click Yes (1)")
       + fig("04_connection_page", "OpenStudio Connection page (1) before the wizard, with the Connection Wizard button (2)")
       + fig("05_wizard", "The wizard after Run checks (1): every line says PASS (2). Then click Close (3).")
       + fig("06_connected", "Connected (1), and the Refresh button (2)")))
S.append(sec(5, "Tell the app about your bass", "ToneMatch AI compares a song with <b>your own bass, without any amp or effects</b>. This is called a dry sample. Without one the app uses an artificial sound, and the result is only a rough guess.",
    "You record 20 to 30 seconds inside the app, or import a recording you already have.", [
    "Open <b>My Equipment</b>.",
    "Choose a profile (1). One is enough. If you have a second bass, click <b>New…</b>; each profile keeps its own sample.",
    "Check the bass, pickup and interface (2), change what's wrong, and click <b>Save equipment</b> (3).",
    "Set the tone controls on your interface flat and turn its effects off.",
    "Choose your <b>Input</b> (4) and click <b>Record</b> (5).",
    "Play the open strings, then notes along the neck, at your normal strength. Click the button again to stop.",
    "Already have a dry recording? Click <b>Import recording…</b> (6) instead.",
    "Read the check under the input (7). No ⚠ means the recording is fine.",
    "Click <b>Preview sample</b> to listen to it.",
    ], fig("07_my_equipment", "My Equipment, with a recording that passed the check (7)")
       + "<table><tr><th>The check says</th><th>What to do</th></tr>"
         "<tr><td>Clipped, or too hot (peaks above −3 dBFS)</td><td>Turn down your interface's USB/OTG volume (on a JOYO) or the rack's Input, and record again. Peaks between −12 and −6 are ideal.</td></tr>"
         "<tr><td>Very quiet</td><td>Turn the input up and record again.</td></tr>"
         "<tr><td>Less than 10 s of playing</td><td>Record 20 to 30 seconds with fewer pauses.</td></tr></table>"))
S.append(sec(6, "Optional: bass separation", "An extra download that pulls the bass out of a song before the app listens to it.",
    "Without it, the app listens to the whole song and concentrates on the low notes, so other instruments get in the way. Those results are marked as less reliable. <b>Title + Artist</b> doesn't need it.", [
    "On <b>My Equipment</b>, click <b>Download bass-separation add-on</b> (1).",
    "Wait a few minutes. It downloads about 255 MB and uses about 1 GB on your disk.",
    "When it says <b>Bass separation ready</b>, you can use it. It then works without internet, and your songs stay on your PC.",
    ], fig("08_separation_addon", "The add-on button (1), and the button for importing your own captures (2)")
       + "<p>The list <b>Amp captures (.nam) and cab IRs</b> is optional. Click <b>Import .nam / IR…</b> (2) to add captures there with details such as the amp type, so the app can suggest one of them. You still load the capture in the NAM Rack yourself.</p>"))
S.append(sec(7, "Make a tone from an artist", "<b>Title + Artist</b> uses a small built-in list of bass players and their gear. You don't need a song file.",
    "The list has 11 players: James Jamerson, Jaco Pastorius, Cliff Burton, Carol Kaye, Paul McCartney, John Paul Jones, Geddy Lee, Flea, Victor Wooten, Mike Dirnt and Bootsy Collins. For anyone else, add a genre and the app makes an estimate.", [
    "Open <b>Tone Generator</b> and set <b>Mode</b> to <b>Title + Artist</b> (1).",
    "Type the artist (2). Title and genre are optional.",
    "Choose your template, such as <i>My bass amp</i> (4). Click <b>Refresh list</b> if it isn't there.",
    "Click <b>Suggest</b> (3).",
    "Look at the confidence next to the progress bar.",
    "Scroll down to the text box at the bottom. A ✔ is a fact with a source, and ≈ is an estimate.",
    ], fig("09_title_artist", "Title + Artist, filled in") + fig("10_title_result", "The result, with its confidence (1)")))
S.append(sec(8, "Make a tone from a song", "<b>Audio</b> listens to a song and compares its bass with your dry sample.",
    "You choose a song you own and a part where the bass is easy to hear. MP3, WAV, FLAC, M4A, OGG, AAC and AIFF files work.", [
    "Set <b>Mode</b> to <b>Audio</b> (1).",
    "Click <b>Choose song…</b> (2) and pick the file.",
    "Set the section in seconds (3). About 30 seconds is enough. The start of a song is often a poor choice, because the bass may not be playing yet.",
    "Set the <b>Intensity</b> (4). This is how strongly the app moves your sound towards the song. Start at 75 %, and lower it if the result is too extreme.",
    "Click <b>Analyze</b> (5) and wait. With bass separation, 30 seconds of music took about half a minute on our test PC.",
    "Look at the confidence (6).",
    ], fig("11_audio", "Audio mode after an analysis")
       + "<h3>Listen before you apply</h3><ul><li><b>Song section</b> (7) plays the part of the song you chose.</li>"
         "<li><b>EQ-only preview</b> plays your dry sample with the new EQ. <b>It is not the full sound</b>: the amp, compressor and drive are missing. To hear everything, apply the tone to OpenStudio.</li></ul>"))
S.append(sec(9, "Use both: Hybrid", "<b>Hybrid</b> takes the EQ, compressor and drive from the song, and uses what is known about the artist to recommend a type of amp.",
    "Use it when you have the song and also know who plays on it.", [
    "Set <b>Mode</b> to <b>Hybrid</b> (1).", "Type the artist (2).", "Choose the song (3) and its section.", "Click <b>Analyze</b> (4).",
    ], fig("12_hybrid", "Hybrid mode, ready to analyse")))
S.append(sec(10, "Adjust the tone", "The app fills in the controls for you. You can change any of them.",
    "The signal goes from left to right: compressor, drive, amp, cab, EQ, output. The compressor and drive have knobs, like real pedals.", [
    "The <b>Compressor</b> (1) evens out the volume. It stays off unless the song's bass is clearly compressed. Switch <b>On</b> if you want it.",
    "The <b>Drive</b> (2) adds grit. It stays off, because it can sound like static. Switch <b>On</b> if you want it, or switch on <b>Allow drive</b> next to <b>Entire song</b> before you analyse.",
    "To turn a knob (4), drag it <b>up or down</b>, or point at it and use the mouse wheel. Hold <b>Shift</b> while dragging for small steps. <b>Double-click</b> a knob to reset it.",
    "You can also type the value in the box under the knob (5). Grey knobs belong to a pedal that is off.",
    "Keep <b>Write compressor / drive values</b> (3) switched on to use these values. Switch it off to keep your template's own compressor and drive.",
    ], fig("13_signal_chain", "The signal chain, with the compressor switched on and the drive off")
       + "<p>The amp and cab always come from your template. If the app recommends another amp, load that capture in the NAM Rack yourself and save a new template.</p>"))
S.append(sec(11, "EQ, name and Apply", "<b>Apply</b> puts the tone in your NAM Rack. It backs up your current sound first.",
    "ToneMatch AI clicks through OpenStudio's own Import window for you. It never saves your OpenStudio project; that is up to you.", [
    "Move the EQ faders up or down if you like (1). Left is low, right is high, and the box above each fader shows its value in dB. <b>EQ enabled</b> (2) must be on. <b>Flat</b> (3) sets all faders to zero.",
    "Type a name for the tone (4).",
    "In OpenStudio, stop playback and recording. Check that only the NAM Rack of your bass track is open.",
    "Switch on <b>The single open NAM Rack window belongs to my bass track</b> (5).",
    "Click <b>Apply to OpenStudio</b> (7). A short <b>Noise check</b> shows whether drive and compressor are on, how much the EQ adds, and anything risky in your template. Click <b>Yes</b> to continue.",
    "Don't touch the mouse or keyboard for about 20 seconds.",
    "Wait until the label at (9) says <span class='pill ok'>Preset Applied</span>, then play.",
    ], fig("14_eq_and_apply", "EQ faders, name, safety switches and the main buttons", big=True)
       + "<p><b>Generate</b> (6) makes the tone and keeps it in your Preset Library without touching OpenStudio. Leave <b>Allow applying even if the current tone cannot be backed up</b> switched off, or you may not be able to go back.</p>"
       + fig("14b_applied", "After Apply: ToneMatch AI says Preset Applied (1)")
       + fig("14c_rack_applied", "The same tone in the NAM Rack: its name (2), and the EQ you set")
       + "<h3>What the status means</h3><table><tr><th>Status</th><th>Meaning</th></tr>"
         "<tr><td><span class='pill off'>Disconnected</span></td><td>OpenStudio or the NAM Rack isn't open.</td></tr>"
         "<tr><td><span class='pill wait'>Connecting</span></td><td>The app is looking for OpenStudio. Wait a moment.</td></tr>"
         "<tr><td><span class='pill wait'>Calibration Required</span></td><td>Run the Connection Wizard (section 4).</td></tr>"
         "<tr><td><span class='pill ok'>Connected</span></td><td>Ready. One NAM Rack is open.</td></tr>"
         "<tr><td><span class='pill busy'>Applying Preset</span></td><td>Working. Don't touch the mouse or keyboard.</td></tr>"
         "<tr><td><span class='pill ok'>Preset Applied</span></td><td>Done. The app checked that the tone is loaded.</td></tr>"
         "<tr><td><span class='pill wait'>Verification Required</span></td><td>The tone was sent, but the app couldn't confirm it. Look at the preset name in the NAM Rack and listen.</td></tr>"
         "<tr><td><span class='pill err'>Error</span></td><td>It stopped. The message next to it says why.</td></tr></table>"))
S.append(sec(12, "Go back to your old tone", "<b>Restore Previous Tone</b> brings back the sound you had before the last Apply.",
    "Each restore goes back one Apply. After three Applies you can go back three times.", [
    "Stop playback and recording in OpenStudio.",
    "Click <b>Restore Previous Tone</b>: number (8) in the picture in section 11.",
    "The app tells you which tone comes back. Click <b>Yes</b> (1) if that's the one you want.",
    "Don't touch the mouse or keyboard until it says <b>Preset Applied</b> (2).",
    ], fig("14d_go_back", "The question before anything changes: Yes (1)")
       + fig("14e_restored", "After Yes: Preset Applied (2), and the log says which tone came back")
       + "<p>The tone comes back under a name such as <i>ToneMatch Restore - 001</i>. If there is nothing to go back to, the app says <b>No valid backup exists</b>.</p>"))
S.append(sec(13, "Find your tones again", "The <b>Preset Library</b> keeps every tone you made, with how it was made and where the facts came from.",
    "Click a row to see its details. The buttons at the bottom work on the selected tone.", [
    "Search by name, song, artist, notes or tags (1), or switch on <b>Favorites only</b>.",
    "Click a tone (2) and change its name, tags, rating or notes (3). Then click <b>Save details</b> (4).",
    "<b>Edit tone…</b> (5), or a double-click on the row, opens it in the Tone Generator again.",
    "<b>Apply to OpenStudio</b> (6) loads it. Switch on the safety switch on the Tone Generator page first.",
    "<b>Duplicate</b> (7) makes a copy to experiment with.",
    "<b>Delete…</b> (8) removes the tone from ToneMatch AI only. OpenStudio keeps its own copy.",
    "<b>Remove OpenStudio's copy…</b> (9) moves that copy to the Recycle Bin. It works only for tones you have applied.",
    ], fig("15_preset_library", "The Preset Library", big=True)))
S.append(sec(14, "Settings", "You can leave everything here as it is.", "Change a value, then click <b>Save settings</b>.", [
    "<b>Default matching intensity</b> (1) is where the Intensity slider starts.",
    "<b>Timeouts</b> (2) are how long the app waits for OpenStudio. Raise them on a slow PC.",
    "<b>Open data folder</b> (3) shows your tones, recordings and backups.",
    "<b>Open log folder</b> (4) has the file <b>tonematch.log</b>, which helps when you need support.",
    ], fig("16_settings", "Settings")))

TROUBLE = [
    ("Static or fuzz while you play", 'Follow the steps in <a href="#static">Static or crackling while you play</a>, below this table.'),
    ("OpenStudio isn't found", "Start OpenStudio, open the NAM Rack, then click <b>Refresh</b> on OpenStudio Connection."),
    ("\"NAM Rack windows are open; ToneMatch AI cannot tell which is the bass rack\"", "Close the other NAM Racks, so only the one on your bass track is open."),
    ("\"OpenStudio is playing or recording\"", "Press Stop in OpenStudio and try again."),
    ("A wizard line says FAIL", "Check that the NAM Rack window is open and not minimised. Run the checks again without touching anything."),
    ("\"Another window has the keyboard focus\", or a message about the file dialog", "Something covered OpenStudio's file window. Cancel that window in OpenStudio if it's still open, then try again."),
    ("\"OpenStudio is showing a dialog ToneMatch AI does not recognise\"", "Answer that message in OpenStudio yourself, then try again."),
    ("\"Missing files referenced by the preset\", or no amp sound", "The capture was moved or deleted. Load it again in the NAM Rack and save your template again."),
    ("The app can't control OpenStudio at all", "If OpenStudio runs as administrator, close it and start it normally."),
    ("The template list is empty", "Save a preset in the NAM Rack (section 3), then click <b>Refresh list</b>."),
    ("The add-on download stops", "Check your internet connection and click the button again. Finished files are kept."),
    ("The tone sounds too extreme", "Lower the Intensity, or click <b>Restore Previous Tone</b>."),
]
trouble = ('<section id="s15" class="brk"><h2>15. If something goes wrong</h2><table><tr><th>What you see</th><th>What to do</th></tr>'
           + "".join(f"<tr><td>{a}</td><td>{b}</td></tr>" for a, b in TROUBLE)
           + "</table><p>Still stuck? Send the file <b>tonematch.log</b> from <b>Settings → Open log folder</b> to the person who gave you the app. "
             "It contains file names and folder paths from your PC, but no audio.</p>"
    + '<h3 id="static">Static or crackling while you play</h3><p>If you hear static <b>only while the bass is playing</b>, the sound is almost always too loud somewhere and distorts. Play the same note for every check, and stop when it\'s gone.</p><ol>'
             "<li><b>Your original preset.</b> Load the preset you used before ToneMatch AI. If the static is there too, ToneMatch AI isn't the cause: go to step 3.</li>"
             "<li><b>One switch at a time.</b> Load the ToneMatch preset again. In the NAM Rack, turn off <b>Precision Drive</b>, then the <b>Compressor</b> (both on the PEDALS page), then the <b>EQ</b>. The one that stops the static is the cause. Leave it off and save the preset.</li>"
             "<li><b>Input level.</b> Play as hard as you ever do and watch the track's meter in OpenStudio. Peaks should be between <b>−12 and −6 dB</b> and never reach red. If they are higher, turn down your interface's USB/OTG volume (on a JOYO) or the rack's <b>Input</b> knob.</li>"
             "<li><b>JOYO Gain.</b> Keep the <b>Gain</b> knob on the JOYO low and its effects off.</li>"
             "<li><b>Amp capture.</b> Try a <b>clean</b> bass amp capture. High-gain captures distort any bass.</li>"
             "<li><b>Clicks and pops instead of fuzz?</b> Then the PC can't keep up. In OpenStudio's audio settings raise the buffer size to <b>256</b> or <b>512</b>.</li></ol>"
             "<p>Tones made with version 0.1.0 keep their old settings, so make them again with this version.</p>"
             + "<h3>Removing the app</h3><p>Delete the extracted folder. Your tones and recordings stay in <code>%LOCALAPPDATA%\\ToneMatchAI</code>; delete that folder too if you don't want them any more. "
             "Presets that OpenStudio imported stay in OpenStudio.</p></section>")

TITLES = ["Get the app and open it", "Prepare OpenStudio", "Get a bass amp capture", "First start and the Connection Wizard", "Tell the app about your bass",
          "Optional: bass separation", "Make a tone from an artist", "Make a tone from a song", "Use both: Hybrid", "Adjust the tone", "EQ, name and Apply",
          "Go back to your old tone", "Find your tones again", "Settings", "If something goes wrong"]
toc = "<ol class='toc'>" + "".join(f'<li><a href="#s{i}">{t}</a></li>' for i, t in enumerate(TITLES, 1)) + "</ol>"
CSS = """
body{font:16px/1.55 "Segoe UI",system-ui,sans-serif;color:#1f2328;background:#fff;max-width:860px;margin:0 auto;padding:32px 24px}
h1{font-size:34px;line-height:1.2;margin:0 0 8px}h2{font-size:24px;margin:44px 0 10px;padding-top:14px;border-top:2px solid #FFB46B;break-after:avoid}
h3{font-size:17px;margin:20px 0 6px;break-after:avoid}li{margin:5px 0}.k{color:#B84300;margin-right:6px}
.cover{display:flex;align-items:center;gap:16px;border-bottom:4px solid #D94F00;padding-bottom:12px;margin-bottom:14px}.cover img{width:64px;height:64px}.cover h1{margin:0}.cover p{margin:2px 0 0;color:#7a6252}
.pill{display:inline-block;border-radius:10px;padding:0 10px;font-weight:700;font-size:.88em;color:#140B05;white-space:nowrap}.ok{background:#3DBB5C}.off{background:#A8978A}.wait{background:#FFB46B}.busy{background:#FF9A3C}.err{background:#FF5A4A}
figure{margin:18px 0;break-inside:avoid}figure img{max-width:100%;display:block;margin:0 auto;border:1px solid #d0d7de;border-radius:6px}
figcaption{font-size:14px;color:#59636e;margin-top:6px;text-align:center}
table{border-collapse:collapse;width:100%;margin:12px 0}td,th{border:1px solid #d0d7de;padding:7px 10px;text-align:left;vertical-align:top}th{background:#FFE9D6}tr{break-inside:avoid}
td:first-child{width:36%}.note{background:#FFF3E6;border:1px solid #FF9A3C;border-radius:6px;padding:10px 14px;break-inside:avoid}
.smart{background:#0a5ea8;color:#fff;padding:20px 24px;margin:18px auto;max-width:480px;break-inside:avoid}.smart .cap{font-size:13px;opacity:.9;margin-bottom:10px}
.btn{display:inline-block;border:2px solid #fff;padding:5px 18px;margin-top:6px}.n{display:inline-block;background:#D94F00;border:2px solid #fff;color:#fff;border-radius:50%;width:22px;height:22px;line-height:22px;text-align:center;font-weight:700;font-size:14px}li .n,p .n,figcaption .n{width:18px;height:18px;line-height:18px;font-size:12px;border-color:#fff}
code{background:#FBEFE4;padding:1px 4px;border-radius:4px}a{color:#B84300}.toc{columns:2}
@media(max-width:600px){.toc{columns:1}}
@media print{.brk{break-before:page}.brk h2{border-top:0;margin-top:0;padding-top:0}table{width:99.5%}body{max-width:none;padding:0;font-size:11pt}h2{margin-top:26px}figure{margin:10px 0}figure img{max-height:88mm}.big img{max-height:125mm}li{margin:3px 0}table{font-size:10pt}td,th{padding:5px 8px}*{-webkit-print-color-adjust:exact}}
"""
doc = (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
       f"<title>ToneMatch AI: how to use it</title><style>{CSS}</style></head><body><div class='cover'><img src='{icon()}' alt=''><div><h1>ToneMatch AI: how to use it</h1><p>Version 0.2.0</p></div></div>"
       "<p>ToneMatch AI suggests a bass tone for a song or an artist and loads it into the NAM Rack in OpenStudio. You can always go back to the tone you had before.</p>"
       "<p><b>You need:</b> a 64-bit Windows 10 or 11 PC, OpenStudio (tested with version 0.1.09), and a bass connected to the PC.</p>"
       "<p><b>The short version:</b> do sections 1 to 5 once. After that, making a tone takes three steps: suggest it, apply it, and play.</p>"
       + toc + "<p>The orange numbers in the pictures match the numbers in the text. The pictures use example files and an example bass sample, so your names and folders will be different. They show version 0.2.0.</p>"
       + "".join(S) + trouble
       + '<p style="font-size:12px;color:#59636e;margin-top:12px">The example song is "Funky Boxstep" by Kevin MacLeod (incompetech.com), licensed under Creative Commons: By Attribution 4.0. '
         "The OpenStudio pictures show OpenStudio 0.1.09. ToneMatch AI is separate from OpenStudio and TONE3000.</p></body></html>")
out = REL / "ToneMatch_AI_How_To.html"
out.write_text(doc, encoding="utf-8")

page = QWebEnginePage()
pdf = REL / "ToneMatch_AI_How_To.pdf"
layout = QPageLayout(QPageSize(QPageSize.A4), QPageLayout.Portrait, QMarginsF(16, 15, 16, 15), QPageLayout.Millimeter)
page.loadFinished.connect(lambda ok: page.printToPdf(str(pdf), layout) if ok else app.exit(1))
page.pdfPrintingFinished.connect(lambda path, ok: app.exit(0 if ok else 2))
page.load(QUrl.fromLocalFile(str(out)))
code = app.exec()
from PySide6.QtPdf import QPdfDocument  # noqa: E402

d = QPdfDocument()
d.load(str(pdf))
prev = RAW.parent / "pdf_pages"
prev.mkdir(exist_ok=True)
for f in prev.glob("*.png"):
    f.unlink()
from PySide6.QtCore import QSize  # noqa: E402

# contact sheets, 3 pages per row x 2
n = d.pageCount()
for start in range(0, n, 6):
    sheet = QImage(3 * 620, 2 * 877, QImage.Format_RGB32)
    sheet.fill(QColor("#888"))
    p = QPainter(sheet)
    for k in range(start, min(start + 6, n)):
        im = d.render(k, QSize(610, 863))
        x, y = (k - start) % 3 * 620 + 5, (k - start) // 3 * 877 + 7
        p.fillRect(x, y, 610, 863, QColor("white"))
        p.drawImage(x, y, im)
    p.end()
    sheet.save(str(prev / f"sheet_{start // 6 + 1}.png"))
print("exit", code, "pages", n, "pdf", pdf.stat().st_size, "html", out.stat().st_size)

; Inno Setup 6 script, called by scripts\build_windows.py.
; Per-user install: no administrator rights needed.
[Setup]
AppId={{8E0C6A0B-5B0E-4B43-9B8D-3B7B7C1B5F21}
AppName=ToneMatch AI
AppVersion={#AppVersion}
AppPublisher=ToneMatch AI
DefaultDirName={autopf}\ToneMatch AI
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
SetupIconFile=..\assets\tonematch.ico
UninstallDisplayIcon={app}\ToneMatchAI.exe
UninstallDisplayName=ToneMatch AI
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"; Flags: unchecked

[InstallDelete]
; Remove the previous version's program files on upgrade; user data is elsewhere.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\ToneMatch AI"; Filename: "{app}\ToneMatchAI.exe"
Name: "{autodesktop}\ToneMatch AI"; Filename: "{app}\ToneMatchAI.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ToneMatchAI.exe"; Description: "Start ToneMatch AI"; Flags: nowait postinstall skipifsilent

[Code]
// User data (presets, recordings, backups, add-on) stays unless the user chooses otherwise.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Data: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    Data := ExpandConstant('{localappdata}\ToneMatchAI');
    if DirExists(Data) then
      if SuppressibleMsgBox('Also delete your ToneMatch AI data?' + #13#10#13#10 + Data + #13#10#13#10 +
        'It contains your generated presets, bass recordings, imported captures and tone backups. ' +
        'This cannot be undone. Choose No to keep it.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
        DelTree(Data, True, True, True);
  end;
end;

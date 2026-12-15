; Compiled by scripts\build_installer.py, which passes AppVersion and prepares StageDir.
#ifndef AppVersion
  #error Run build_installer.bat instead of compiling this file directly.
#endif
#define Root ".."

[Setup]
; Never change AppId: Windows uses it to recognise an upgrade.
AppId={{6B0C2B0E-3B5D-4E0B-9C59-7A1F0D6E4C21}
AppName=KecLoad
AppVersion={#AppVersion}
AppVerName=KecLoad {#AppVersion}
AppPublisher=KecLoad
VersionInfoVersion={#AppVersion}
; Per-user install: no administrator password is needed.
PrivilegesRequired=lowest
DefaultDirName={autopf}\KecLoad
DisableProgramGroupPage=yes
DisableDirPage=auto
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
; Held by the running window (main.py), so files are never replaced under it.
AppMutex=KecLoad.Desktop
SetupIconFile={#Root}\assets\kecload.ico
UninstallDisplayIcon={app}\KecLoad.exe
UninstallDisplayName=KecLoad
WizardStyle=modern
WizardImageFile={#StageDir}\wizard.bmp
WizardSmallImageFile={#StageDir}\wizard-small.bmp
Compression=lzma2/ultra64
SolidCompression=yes
; ffmpeg.exe and ffprobe.exe share most of their code; this window spans both.
LZMADictionarySize=262144
LZMAUseSeparateProcess=yes
OutputDir={#Root}\dist
OutputBaseFilename=KecLoad-Kurulum

[Languages]
Name: "tr"; MessagesFile: "compiler:Languages\Turkish.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; Drop libraries of the previous version that the new one no longer ships.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#Root}\dist\KecLoad\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#StageDir}\tools\*"; DestDir: "{app}\tools"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{autoprograms}\KecLoad"; Filename: "{app}\KecLoad.exe"
Name: "{autodesktop}\KecLoad"; Filename: "{app}\KecLoad.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\KecLoad.exe"; Description: "{cm:LaunchProgram,KecLoad}"; Flags: nowait postinstall skipifsilent

; Settings and history in %LOCALAPPDATA%\KecLoad and downloaded media are kept on uninstall.

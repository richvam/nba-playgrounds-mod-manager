; The Windows installer. tools/build_release.py runs this with:
;   /DVersion=1.1.0  /DSource=<the built folder>  /DOut=<folder>  /DIcon=<ico>
; It installs for one user, so it needs no administrator rights.

#define Name "NBA Playgrounds Mod Manager"

[Setup]
; Never change AppId: it is how an update finds the copy it replaces.
AppId={{6F0B7B0E-5D0C-4B53-9B57-2E8C1C1D7A41}
AppName={#Name}
AppVersion={#Version}
AppPublisher=richvam
AppPublisherURL=https://github.com/richvam/nba-playgrounds-mod-manager
VersionInfoVersion={#Version}
DefaultDirName={autopf}\{#Name}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile={#Source}\LICENSE.txt
SetupIconFile={#Icon}
UninstallDisplayIcon={app}\{#Name}.exe
UninstallDisplayName={#Name}
UninstallFilesDir={app}\app\uninstall
OutputDir={#Out}
OutputBaseFilename=NBA-Playgrounds-Mod-Manager-v{#Version}-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[InstallDelete]
; Files of an older version that this one no longer has. The user's mods and
; settings are not here but in %LOCALAPPDATA%\NBAPlaygroundsModManager.
Type: filesandordirs; Name: "{app}\app\plugins"
Type: filesandordirs; Name: "{app}\app\assets"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\{#Name}"; Filename: "{app}\{#Name}.exe"
Name: "{autodesktop}\{#Name}"; Filename: "{app}\{#Name}.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\{#Name}.exe"; Description: "{cm:LaunchProgram,{#Name}}"; Flags: nowait postinstall skipifsilent

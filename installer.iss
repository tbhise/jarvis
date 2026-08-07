; Inno Setup script for Friday.
;
;   1. python build.py                 -> dist\Friday\Friday.exe
;   2. iscc installer.iss              -> dist\FridaySetup.exe
;
; Install Inno Setup 6 from https://jrsoftware.org/isdl.php first; `iscc` is
; in its install directory (add it to PATH, or call it by full path).
;
; Version, publisher and AppId all come from core/branding.py via the
; #define block below - keep them in step when bumping a release.

#define AppName        "Friday"
#define AppVersion     "1.0.0"
#define AppPublisher   "Friday"
#define AppExeName     "Friday.exe"
#define AppDescription "Local voice controlled assistant for Windows development workflows."

[Setup]
; Must match core.branding.APP_ID: this is what makes an upgrade replace the
; previous version instead of installing a second copy beside it. Written as a
; literal (not a #define) because the leading `{{` is Inno's escape for a
; single `{`, which does not survive preprocessor substitution cleanly.
AppId={{B3F2A7E4-9C21-4D68-8E3A-1F5C7D904A62}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
VersionInfoVersion={#AppVersion}
VersionInfoDescription={#AppDescription}
VersionInfoProductName={#AppName}

DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; Per-machine when elevated, per-user otherwise - so the installer works
; without admin rights instead of simply failing.
PrivilegesRequiredOverridesAllowed=dialog

OutputDir=dist
OutputBaseFilename={#AppName}Setup
SetupIconFile=assets\friday.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName} {#AppVersion}

Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
; The bundle is 64-bit Python; refuse rather than install something unrunnable.
ArchitecturesAllowed=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; \
    GroupDescription: "Additional shortcuts:"
Name: "startupicon"; Description: "Start {#AppName} when I sign in"; \
    GroupDescription: "Startup:"; Flags: unchecked

[Files]
; The whole PyInstaller output tree, including _internal.
Source: "dist\{#AppName}\*"; DestDir: "{app}"; \
    Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon
; `auto`, not `user`: an elevated install resolves {userstartup} to the Startup
; folder of whoever elevated, which is often not the person who will use the
; app - the shortcut would silently never fire for them. {autostartup} follows
; the install mode like {autopf} and {autodesktop} above, so a per-machine
; install starts it for each user who signs in and a per-user install only for
; them. Sessions do not collide: the single-instance mutex is session-local
; (no `Global\` prefix - see desktop/single_instance.py).
Name: "{autostartup}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: startupicon

[Run]
Filename: "{app}\{#AppExeName}"; \
    Description: "{cm:LaunchProgram,{#AppName}}"; \
    Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Logs and the database live in %LOCALAPPDATA%\Friday (see
; utils.config.user_data_root) and are deliberately NOT removed: uninstalling
; the program should not silently discard someone's notes, history and
; learned commands. Only the empty install directory goes.
Type: dirifempty; Name: "{app}"

[Code]
// Refuse to install over a running copy: overwriting a locked exe leaves a
// half-updated install that fails at the next launch. The mutex name must
// match desktop/single_instance.py::MUTEX_NAME - a test asserts that it does.
function InitializeSetup(): Boolean;
begin
  Result := True;
  while CheckForMutexes('FridaySingleInstance') do
  begin
    if MsgBox('{#AppName} is currently running.'#13#10#13#10
              'Right-click its tray icon, choose Exit, then click Retry.',
              mbError, MB_RETRYCANCEL) = IDCANCEL then
    begin
      Result := False;
      Break;
    end;
  end;
end;

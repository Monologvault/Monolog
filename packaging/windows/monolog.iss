; MonoLog Windows installer (Inno Setup 6).
;
; Do not compile this by hand: packaging/build.py runs PyInstaller first and
; then calls ISCC with /DSourceDir (the PyInstaller folder), /DOutputDir,
; /DIconFile, /DAppVersion and /DAppTitle.
;
; What it does:
;   * installs for the current user only, no administrator prompt, into
;     %LOCALAPPDATA%\Programs\MonoLog (the same place VS Code, Discord, etc. use);
;   * adds a Start menu shortcut (and, if ticked, a desktop one);
;   * registers an uninstaller under Settings > Apps.
; It does not touch PATH: MonoLog is a window app, nothing runs it from a terminal.
; It never touches %USERPROFILE%\MonoLog (vaults, settings) or the device keys in
; Windows Credential Manager: uninstalling or upgrading leaves them in place.

#ifndef SourceDir
  #error "Run packaging/build.py: it passes /DSourceDir and the other settings."
#endif
#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#ifndef AppTitle
  #define AppTitle "MonoLog - Experimental Preview Build"
#endif
#define AppName "MonoLog"
#define AppExe "MonoLog.exe"
; Must match APP_ID in src/monolog/gui/main.py so a pinned taskbar icon and the
; running window are treated as the same app.
#define AppUserModelID "MonoLog.Vault.GUI"

[Setup]
; AppId identifies this app across versions: never change it, or upgrades
; would install side by side instead of replacing the old version.
AppId={{62E70633-B6DB-4BA8-9533-CE9C461C56A3}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppTitle} {#AppVersion}
AppPublisher=MonoLog Vault
AppPublisherURL=https://monologvault.org
AppSupportURL=https://monologvault.org
AppUpdatesURL=https://monologvault.org
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; Per-user install: {autopf} becomes %LOCALAPPDATA%\Programs, no UAC prompt.
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#OutputDir}
OutputBaseFilename={#AppName}-Setup-{#AppVersion}-preview
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppTitle}
; The "I accept" page shows the Experimental Preview Terms and Conditions
; followed by the PolyForm license (PolyForm grants its license only to those
; who agree to its terms). build.py joins PREVIEW_TERMS.md and LICENSE.md
; into one file and passes it as /DTermsFile.
#ifndef TermsFile
  #error "Run packaging/build.py: it passes /DTermsFile."
#endif
LicenseFile={#TermsFile}
InfoBeforeFile=preview_notice.txt
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
; Offer to close a running MonoLog before replacing its files.
CloseApplications=yes
RestartApplications=no
VersionInfoVersion={#AppVersion}.0
VersionInfoProductName={#AppTitle}
VersionInfoDescription={#AppTitle} Setup
#ifdef AppCopyright
VersionInfoCopyright={#AppCopyright}
AppCopyright={#AppCopyright}
#endif

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
WizardLicense=Terms and Conditions
LicenseLabel=Please read the Experimental Preview Terms and Conditions and the license before continuing.
LicenseLabel3=This is an experimental preview that has not been independently security-audited. You must accept these terms and the license to install it.
LicenseAccepted=I &accept the terms and conditions
LicenseNotAccepted=I &do not accept the terms and conditions

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; On an upgrade, clear the previous bundle first so files a newer build no
; longer ships (old DLLs, old assets) do not linger next to the new ones.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppTitle}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "{#AppUserModelID}"; Comment: "Encrypted vaults with peer-to-peer sync"
Name: "{autodesktop}\{#AppTitle}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "{#AppUserModelID}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppTitle}}"; Flags: nowait postinstall skipifsilent

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and not UninstallSilent then
    MsgBox('MonoLog has been removed.' + #13#10#13#10 +
           'Your vaults and settings were not deleted. They are in:' + #13#10 +
           ExpandConstant('{%USERPROFILE}') + '\MonoLog' + #13#10#13#10 +
           'Delete that folder yourself only if you no longer need those vaults.',
           mbInformation, MB_OK);
end;

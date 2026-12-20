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
;
; If MonoLog is already installed, Setup does not install over it. It offers:
; Close (quit Setup), Uninstall (run the installed uninstaller), or Report a
; problem (opens the Contact page on monologvault.org).
;
; Uninstalling removes everything MonoLog keeps on this device except vaults
; (.scaf) and their sync ledgers: it runs "MonoLog.exe --purge-local-data"
; (monolog/cleanup.py) first, then deletes the program folder.
#ifndef ReportUrl
  #define ReportUrl "https://monologvault.org/contact/#report"
#endif
#ifndef AppPublisher
  #define AppPublisher "Varun Panicker"
#endif

#ifndef SourceDir
  #error "Run packaging/build.py: it passes /DSourceDir and the other settings."
#endif
#ifndef AppVersion
  #define AppVersion "0.1.3"
#endif
; "0.1.1 (Alpha)": how the version is written everywhere people see it.
#ifndef VersionLabel
  #define VersionLabel AppVersion
#endif
; Added to the installer's file name: MonoLog-Setup-0.1.1-alpha.exe
#ifndef ChannelSuffix
  #define ChannelSuffix ""
#endif
#ifndef AppTitle
  #define AppTitle "MonoLog Vault (Alpha)"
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
AppVerName=MonoLog Vault {#VersionLabel}
AppPublisher={#AppPublisher}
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
OutputBaseFilename={#AppName}-Setup-{#AppVersion}{#ChannelSuffix}
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppTitle}
; The "I accept" page shows the Alpha Release Terms and Conditions, the
; copyright notice and the GNU AGPL. build.py joins RELEASE_TERMS.md,
; NOTICE.md and LICENSE into one file and passes it as /DTermsFile.
; (The AGPL itself needs no acceptance to run the program; the page is
; there so people read the warnings before installing.)
#ifndef TermsFile
  #error "Run packaging/build.py: it passes /DTermsFile."
#endif
LicenseFile={#TermsFile}
InfoBeforeFile=release_notice.txt
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
; Offer to close a running MonoLog before replacing its files.
CloseApplications=yes
RestartApplications=no
VersionInfoVersion={#AppVersion}.0
VersionInfoProductName={#AppTitle}
VersionInfoDescription={#AppTitle} Setup
; Code signing: build.py passes /DSignBuilds and /Smonolog=<signtool command>
; when MONOLOG_SIGN_ARGS is set. Inno then signs Setup and the uninstaller.
#ifdef SignBuilds
SignTool=monolog
SignedUninstaller=yes
#endif
VersionInfoCompany={#AppPublisher}
#ifdef AppCopyright
VersionInfoCopyright={#AppCopyright}
AppCopyright={#AppCopyright}
#endif

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
WizardLicense=Terms and Conditions
LicenseLabel=Please read the Alpha Release Terms and Conditions and the license before continuing.
LicenseLabel3=This is an alpha release that has not been independently security-audited. You must accept these terms and the license to install it.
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

[UninstallDelete]
; Anything left in the program folder (files created after installing).
Type: filesandordirs; Name: "{app}"

[Code]
const
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{62E70633-B6DB-4BA8-9533-CE9C461C56A3}_is1';

// The installed copy's uninstaller, or '' if MonoLog is not installed. An
// entry whose uninstaller no longer exists (its drive is gone) counts as not
// installed, so Setup can install a fresh copy over the stale record.
function InstalledUninstaller(): String;
var
  Cmd: String;
begin
  Result := '';
  if not RegQueryStringValue(HKCU, UninstallKey, 'UninstallString', Cmd) then
    if not RegQueryStringValue(HKLM, UninstallKey, 'UninstallString', Cmd) then
      exit;
  Cmd := RemoveQuotes(Cmd);
  if FileExists(Cmd) then
    Result := Cmd;
end;

// What the "already installed" window returns. Close uses mrCancel, which is
// also what Esc and the title-bar X produce, so every way of dismissing the
// window means Close. The other two use values no built-in action produces:
// with 1/2/3, closing the window (mrCancel = 2) would have started Uninstall.
const
  ChoiceClose = mrCancel;
  ChoiceUninstall = 101;
  ChoiceReport = 102;

function AskWhatToDo(): Integer;
var
  Form: TSetupForm;
  Msg: TNewStaticText;
  BtnClose, BtnUninstall, BtnReport: TNewButton;
  W: Integer;
begin
  Form := CreateCustomForm(ScaleX(440), ScaleY(130), False, True);
  try
    Form.Caption := '{#AppName} is already installed';
    Msg := TNewStaticText.Create(Form);
    Msg.Parent := Form;
    Msg.Left := ScaleX(16);
    Msg.Top := ScaleY(16);
    Msg.Width := Form.ClientWidth - ScaleX(32);
    Msg.AutoSize := False;
    Msg.WordWrap := True;
    Msg.Height := ScaleY(60);
    Msg.Caption := '{#AppTitle} is already installed on this computer.' + #13#10#13#10 +
      'Choose Uninstall to remove it (your vaults and their sync ledgers are kept), ' +
      'Report a problem to open the MonoLog Vault contact page, or Close to leave it as it is.';

    W := ScaleX(130);
    BtnClose := TNewButton.Create(Form);
    BtnClose.Parent := Form;
    BtnClose.Caption := 'Close';
    BtnClose.ModalResult := ChoiceClose;
    BtnClose.Cancel := True;
    BtnClose.Default := True;
    BtnClose.SetBounds(ScaleX(16), Form.ClientHeight - ScaleY(40), W, ScaleY(26));

    BtnUninstall := TNewButton.Create(Form);
    BtnUninstall.Parent := Form;
    BtnUninstall.Caption := 'Uninstall';
    BtnUninstall.ModalResult := ChoiceUninstall;
    BtnUninstall.SetBounds(BtnClose.Left + W + ScaleX(10), BtnClose.Top, W, ScaleY(26));

    BtnReport := TNewButton.Create(Form);
    BtnReport.Parent := Form;
    BtnReport.Caption := 'Report a problem';
    BtnReport.ModalResult := ChoiceReport;
    BtnReport.SetBounds(BtnUninstall.Left + W + ScaleX(10), BtnClose.Top, W, ScaleY(26));

    Result := Form.ShowModal();
    if (Result <> ChoiceUninstall) and (Result <> ChoiceReport) then
      Result := ChoiceClose;
  finally
    Form.Free();
  end;
end;

function InitializeSetup(): Boolean;
var
  Uninstaller: String;
  Code: Integer;
begin
  Result := True;
  Uninstaller := InstalledUninstaller();
  // Silent installs (scripts, IT tools) keep upgrading in place.
  if (Uninstaller = '') or WizardSilent() then
    exit;

  Result := False;
  case AskWhatToDo() of
    ChoiceUninstall: begin
         if not Exec(Uninstaller, '', '', SW_SHOW, ewWaitUntilTerminated, Code) then
           MsgBox('The uninstaller could not be started: ' + SysErrorMessage(Code), mbError, MB_OK);
       end;
    ChoiceReport: ShellExec('open', '{#ReportUrl}', '', '', SW_SHOWNORMAL, ewNoWait, Code);
  end;
end;

// An upgrade reuses the folder the previous version was installed in, and
// skips the folder page. If that folder was on a drive that is gone (a USB
// stick, a removed partition), Setup would fail with "The drive or UNC share
// you selected does not exist". Fall back to the default folder instead.
procedure FixUnreachableInstallDir();
var
  Drive: String;
begin
  Drive := ExtractFileDrive(WizardForm.DirEdit.Text);
  if (Drive = '') or not DirExists(AddBackslash(Drive)) then
  begin
    Log('Previous install folder "' + WizardForm.DirEdit.Text +
        '" is not reachable; using the default folder instead.');
    WizardForm.DirEdit.Text := ExpandConstant('{autopf}\{#AppName}');
  end;
end;

procedure InitializeWizard();
begin
  FixUnreachableInstallDir();
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  // Check again just before installing, in case the drive went away meanwhile.
  if CurPageID = wpReady then
    FixUnreachableInstallDir();
end;

// Before the program files go: "MonoLog.exe --purge-local-data" deletes the
// device key, the trusted-devices database, the log, the Home list and temp
// leftovers (monolog/cleanup.py). Vaults and their ledgers stay. Done here,
// not in [UninstallRun], so the check below happens at uninstall time: if a
// broken install lost the bundled Python, the cleanup is skipped instead of
// leaving the uninstaller waiting on an error window.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Code: Integer;
begin
  if CurUninstallStep <> usUninstall then
    exit;
  if not FileExists(ExpandConstant('{app}\_internal\python311.dll')) then
  begin
    Log('MonoLog runtime missing; skipping --purge-local-data.');
    exit;
  end;
  if not Exec(ExpandConstant('{app}\{#AppExe}'), '--purge-local-data', '',
              SW_HIDE, ewWaitUntilTerminated, Code) then
    Log('--purge-local-data could not start: ' + SysErrorMessage(Code))
  else
    Log('--purge-local-data finished with code ' + IntToStr(Code));
end;

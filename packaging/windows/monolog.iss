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
; If MonoLog is already installed, Setup asks what to do: Upgrade (or Reinstall),
; Uninstall, Report a problem (opens the Contact page on monologvault.org) or
; Close. Upgrading replaces the program files only. The old uninstaller is not
; run, so the device identity, trusted devices and settings stay, whichever
; version was installed before. Setup never installs over a newer version.
; The app's own update (monolog/updates.py) starts Setup with /UPGRADE=1: the
; user has already said yes there, so the question is skipped.
;
; Uninstalling asks whether to also remove what MonoLog keeps on this device
; (identity, trusted devices, settings, log); the default is to keep it. Vaults
; (.scaf) and their sync ledgers always stay. A silent uninstall keeps it too,
; unless it is started with /PURGE=1. monolog/cleanup.py does the removing.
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
  #define AppVersion "0.1.6"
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
; AppName and AppGuid are only ever changed to try Setup out next to a real copy.
#ifndef AppName
  #define AppName "MonoLog"
#endif
#define AppExe "MonoLog.exe"
; AppGuid identifies this app across versions: never change it, or upgrades
; would install side by side instead of replacing the old version.
#ifndef AppGuid
  #define AppGuid "62E70633-B6DB-4BA8-9533-CE9C461C56A3"
#endif
; Must match APP_ID in src/monolog/gui/main.py so a pinned taskbar icon and the
; running window are treated as the same app.
#define AppUserModelID "MonoLog.Vault.GUI"

[Setup]
AppId={{{#AppGuid}}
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
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{' + '{#AppGuid}' + '}_is1';

// The installed copy's uninstaller and version, or False if MonoLog is not
// installed. An entry whose uninstaller no longer exists (its drive is gone)
// counts as not installed, so Setup can install a fresh copy over the stale
// record.
function FindInstalled(var Uninstaller, Version: String): Boolean;
var
  Root: Integer;
begin
  Result := False;
  Version := '';
  Root := HKCU;
  if not RegQueryStringValue(Root, UninstallKey, 'UninstallString', Uninstaller) then
  begin
    Root := HKLM;
    if not RegQueryStringValue(Root, UninstallKey, 'UninstallString', Uninstaller) then
      exit;
  end;
  Uninstaller := RemoveQuotes(Uninstaller);
  RegQueryStringValue(Root, UninstallKey, 'DisplayVersion', Version);
  Result := FileExists(Uninstaller);
end;

// The installed version against this Setup's: below 0 = older, 0 = the same,
// above 0 = newer. A version that cannot be read counts as older.
function CompareInstalled(Version: String): Integer;
var
  Installed, Ours: Int64;
begin
  Result := -1;
  if StrToVersion(Version, Installed) and StrToVersion('{#AppVersion}', Ours) then
    Result := ComparePackedVersion(Installed, Ours);
end;

// What the "already installed" window returns. Close uses mrCancel, which is
// also what Esc and the title-bar X produce, so every way of dismissing the
// window means Close. The others use values no built-in action produces: with
// 1/2/3, closing the window (mrCancel = 2) would have started Uninstall.
const
  ChoiceClose = mrCancel;
  ChoiceUninstall = 101;
  ChoiceReport = 102;
  ChoiceUpgrade = 103;

// One of the window's buttons, right of the one before it.
function AddChoice(Form: TSetupForm; Position: Integer; Caption: String; Choice: Integer): TNewButton;
begin
  Result := TNewButton.Create(Form);
  Result.Parent := Form;
  Result.Caption := Caption;
  Result.ModalResult := Choice;
  Result.SetBounds(ScaleX(16) + Position * ScaleX(135), Form.ClientHeight - ScaleY(40), ScaleX(125), ScaleY(26));
end;

function AskWhatToDo(Version: String): Integer;
var
  Form: TSetupForm;
  Msg: TNewStaticText;
  BtnClose, BtnUpgrade: TNewButton;
  Order, Position: Integer;
  Text: String;
begin
  Order := CompareInstalled(Version);
  if Order > 0 then
    Text := 'A newer version, ' + Version + ', is installed on this computer. This Setup has {#VersionLabel}. ' +
      'It is not installed over a newer one, because an older version may not open vaults a newer one has saved.' + #13#10#13#10 +
      'To go back anyway, uninstall the newer version first.'
  else
  begin
    if Order = 0 then
      Text := '{#VersionLabel} is already installed on this computer.' + #13#10#13#10 + 'Reinstall replaces the program files.'
    else
      Text := 'Version ' + Version + ' is installed on this computer. This Setup has {#VersionLabel}.' + #13#10#13#10 +
        'Upgrade replaces the program files.';
    Text := Text + ' Your vaults, this device''s identity, trusted devices and settings are kept, so your devices stay paired.';
  end;

  Form := CreateCustomForm(ScaleX(562), ScaleY(140), False, True);
  try
    Form.Caption := '{#AppName} is already installed';
    Msg := TNewStaticText.Create(Form);
    Msg.Parent := Form;
    Msg.Left := ScaleX(16);
    Msg.Top := ScaleY(16);
    Msg.Width := Form.ClientWidth - ScaleX(32);
    Msg.AutoSize := False;
    Msg.WordWrap := True;
    Msg.Height := ScaleY(75);
    Msg.Caption := Text;

    Position := 0;
    if Order <= 0 then
    begin
      BtnUpgrade := AddChoice(Form, 0, 'Upgrade', ChoiceUpgrade);
      if Order = 0 then
        BtnUpgrade.Caption := 'Reinstall';
      BtnUpgrade.Default := True;
      Position := 1;
    end;
    AddChoice(Form, Position, 'Uninstall', ChoiceUninstall);
    AddChoice(Form, Position + 1, 'Report a problem', ChoiceReport);
    BtnClose := AddChoice(Form, Position + 2, 'Close', ChoiceClose);
    BtnClose.Cancel := True;
    if Order > 0 then
    begin
      BtnClose.Default := True;
      Form.ActiveControl := BtnClose;      // or Enter would press the first button, Uninstall
    end;

    Result := Form.ShowModal();
    if (Result < ChoiceUninstall) or (Result > ChoiceUpgrade) then
      Result := ChoiceClose;
  finally
    Form.Free();
  end;
end;

function InitializeSetup(): Boolean;
var
  Uninstaller, Version: String;
  Code: Integer;
begin
  Result := True;
  if not FindInstalled(Uninstaller, Version) then
    exit;
  Log('Installed version: ' + Version);
  // Silent installs (scripts, IT tools) and the app's own update upgrade in
  // place without asking, but never replace a newer version either.
  if WizardSilent() or (ExpandConstant('{param:UPGRADE|0}') = '1') then
    if CompareInstalled(Version) <= 0 then
      exit
    else if WizardSilent() then
    begin
      Log('A newer version is installed; not replacing it.');
      Result := False;
      exit;
    end;

  Result := False;
  case AskWhatToDo(Version) of
    ChoiceUpgrade: Result := True;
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

// Whether to remove the device identity, trusted devices, settings and log as
// well. No is the default: without them, every device has to pair again.
function RemoveDeviceData(): Boolean;
begin
  if UninstallSilent() then
    Result := ExpandConstant('{param:PURGE|0}') = '1'
  else
    Result := MsgBox('Also remove what MonoLog keeps on this computer: this device''s identity, its list of ' +
      'trusted devices, the app settings and the log?' + #13#10#13#10 +
      'Choose No if you may install MonoLog again. Your devices stay paired.' + #13#10 +
      'Choose Yes to remove it. Every device then has to pair with this one again.' + #13#10#13#10 +
      'Your vaults and their sync ledgers are kept either way.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
end;

// Before the program files go, the app removes its own data: everything
// (--purge-local-data) or only temporary leftovers, such as decrypted copies a
// crash left behind (--purge-temp-data). See monolog/cleanup.py. Done here, not
// in [UninstallRun], so the check below happens at uninstall time: if a broken
// install lost the bundled Python, the cleanup is skipped instead of leaving
// the uninstaller waiting on an error window.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Code: Integer;
  What: String;
begin
  if CurUninstallStep <> usUninstall then
    exit;
  if not FileExists(ExpandConstant('{app}\_internal\python311.dll')) then
  begin
    Log('MonoLog runtime missing; nothing but the program is removed.');
    exit;
  end;
  if RemoveDeviceData() then
    What := '--purge-local-data'
  else
    What := '--purge-temp-data';
  if not Exec(ExpandConstant('{app}\{#AppExe}'), What, '', SW_HIDE, ewWaitUntilTerminated, Code) then
    Log(What + ' could not start: ' + SysErrorMessage(Code))
  else
    Log(What + ' finished with code ' + IntToStr(Code));
end;

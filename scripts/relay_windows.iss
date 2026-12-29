[Setup]
AppId=Relay-PC
AppName=Relay PC
AppVersion={#RelayVersion}
AppPublisher=Relay PC
DefaultDirName={localappdata}\Programs\Relay-PC
DefaultGroupName=Relay-PC
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.19041
CloseApplications=no
RestartApplications=no
Compression=lzma2
SolidCompression=yes
TimeStampsInUTC=yes
TouchDate=2020-01-01
TouchTime=00:00
Uninstallable=yes
CreateUninstallRegKey=not IsSmoke
UninstallDisplayName=Relay PC {#RelayVersion}

[Tasks]
Name: "desktop"; Description: "Create desktop shortcuts"

[Files]
Source: "..\payload\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs touch

[Icons]
Name: "{code:MenuFolder}\Relay"; Filename: "{app}\Start Relay.cmd"; WorkingDir: "{app}"
Name: "{code:MenuFolder}\Start Relay with Qwen"; Filename: "{app}\Start with Qwen.cmd"; WorkingDir: "{app}"
Name: "{code:MenuFolder}\Pair Phone"; Filename: "{app}\Phone.cmd"; WorkingDir: "{app}"
Name: "{code:DesktopFolder}\Relay"; Filename: "{app}\Start Relay.cmd"; WorkingDir: "{app}"; Tasks: desktop
Name: "{code:DesktopFolder}\Start Relay with Qwen"; Filename: "{app}\Start with Qwen.cmd"; WorkingDir: "{app}"; Tasks: desktop
Name: "{code:DesktopFolder}\Pair Phone"; Filename: "{app}\Phone.cmd"; WorkingDir: "{app}"; Tasks: desktop

[Run]
Filename: "{app}\Start Relay.cmd"; Description: "Launch Relay now"; WorkingDir: "{app}"; Flags: postinstall skipifsilent nowait shellexec unchecked

[UninstallDelete]
#ifdef RelayBundledRuntime
Type: filesandordirs; Name: "{app}\installer-runtime"
Type: filesandordirs; Name: "{app}\installer-wheels"
#endif
Type: files; Name: "{app}\.relay-installed"

[Code]
var
  PythonCommand, PythonArgs: String;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  EnvDir: String;
begin
  EnvDir := ExpandConstant('{app}\.venv');
  if (CurUninstallStep = usUninstall) and FileExists(EnvDir + '\relay-setup-owned') then
    if not DelTree(EnvDir, True, True, True) then
      Log('Relay could not remove its generated Python environment.');
end;

function IsSmoke: Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), '/RELAYSMOKE') = 0 then
      Result := True;
end;

function MenuFolder(Param: String): String;
begin
  if IsSmoke then Result := ExpandConstant('{app}\InstallerSmoke\Start Menu')
  else Result := ExpandConstant('{group}');
end;

function DesktopFolder(Param: String): String;
begin
  if IsSmoke then Result := ExpandConstant('{app}\InstallerSmoke\Desktop')
  else Result := ExpandConstant('{userdesktop}');
end;

function VerifyPython(Command, Args: String): Boolean;
var
  ExitCode: Integer;
begin
  Result := Exec(Command, Args + ' -I -c "import struct,sys; sys.exit(not (struct.calcsize(''P'') == 8 and sys.version_info >= (3,11)))"',
    ExpandConstant('{tmp}'), SW_HIDE, ewWaitUntilTerminated, ExitCode) and (ExitCode = 0);
  if Result then begin
    PythonCommand := Command;
    PythonArgs := Args;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  AppDir, TestPython: String;
begin
  Result := '';
  AppDir := ExpandConstant('{app}');
  if DirExists(AppDir + '\.git') or FileExists(AppDir + '\.git') or
    ((FileExists(AppDir + '\relay.py') or DirExists(AppDir + '\.venv') or
      DirExists(AppDir + '\installer-runtime') or DirExists(AppDir + '\installer-wheels')) and
     not FileExists(AppDir + '\.relay-installed')) then begin
    Result := 'Choose a separate folder for this installation. Setup does not overwrite source or Git checkouts.';
    exit;
  end;
#ifdef RelayBundledRuntime
  exit;
#else
  if IsSmoke and (GetEnv('RELAY_SMOKE_BUNDLED_ONLY') = '1') then begin
    Result := 'This verification needs the installer with bundled Python.';
    exit;
  end;
  TestPython := GetEnv('RELAY_INSTALLER_PYTHON');
  if IsSmoke and (TestPython <> '') then begin
    if VerifyPython(TestPython, '') then exit;
  end else begin
    if VerifyPython('py.exe', '-3.12') then exit;
    if VerifyPython('py.exe', '-3') then exit;
    if VerifyPython('python.exe', '') then exit;
  end;
  Result := 'Install 64-bit Python 3.11 or newer and run Relay Setup again, or use the self-contained Relay installer.';
#endif
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ExitCode, ShowMode: Integer;
begin
  if CurStep <> ssPostInstall then exit;
  if not SaveStringToFile(ExpandConstant('{app}\.relay-installed'), '{#RelayVersion}' + #13#10, False) then
    RaiseException('Relay could not record the installation directory.');
#ifdef RelayBundledRuntime
  if not VerifyPython(ExpandConstant('{app}\installer-runtime\python.exe'), '') then
    RaiseException('Relay could not start its bundled 64-bit Python runtime.');
  WizardForm.StatusLabel.Caption := 'Installing Relay from the bundled offline wheel cache...';
#else
  WizardForm.StatusLabel.Caption := 'Preparing the Relay Python environment. This can take a few minutes...';
#endif
  ShowMode := SW_SHOW;
  if WizardSilent then ShowMode := SW_HIDE;
  if not Exec(PythonCommand, PythonArgs + ' -E -s -B "' +
    ExpandConstant('{app}\scripts\prepare_windows_install.py') + '"', ExpandConstant('{app}'),
    ShowMode, ewWaitUntilTerminated, ExitCode) or (ExitCode <> 0) then begin
    Log('Relay Python preparation failed.');
#ifdef RelayBundledRuntime
    RaiseException('Relay could not prepare its bundled Python packages. Verify the installer checksum and run Setup again.');
#else
    RaiseException('Relay could not download its Python packages. Check your connection or use the self-contained installer.');
#endif
  end;

end;

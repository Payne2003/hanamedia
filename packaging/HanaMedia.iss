; Inno Setup: tạo HanaMedia-Setup-<phiên bản>.exe từ dist\HanaMedia.
; Cài vào %LOCALAPPDATA%\Programs\HanaMedia (không cần quyền quản trị).
; Dữ liệu (tài khoản, hàng đợi, Chrome đã đăng nhập) nằm riêng ở %LOCALAPPDATA%\HanaMedia\data:
; cài bản mới đè lên hoặc gỡ cài đặt đều KHÔNG xóa dữ liệu này.
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{7B6C2A5E-3F1D-4C8E-9A61-2D4F5E8B9C10}
AppName=Reelix
AppVersion={#AppVersion}
AppPublisher=Reelix
DefaultDirName={localappdata}\Programs\HanaMedia
DefaultGroupName=Reelix
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=HanaMedia-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
CloseApplicationsFilter=*.exe,*.dll
RestartApplications=no
UninstallDisplayName=Reelix
UninstallDisplayIcon={app}\HanaMedia.exe
SetupIconFile=hanamedia.ico

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Tạo biểu tượng ngoài Desktop"; GroupDescription: "Biểu tượng:"

[Files]
Source: "..\dist\HanaMedia\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; Xóa thư viện của bản cũ trước khi chép bản mới (không đụng tới dữ liệu ở %LOCALAPPDATA%\HanaMedia).
Type: filesandordirs; Name: "{app}\_internal"
; Tên cũ HANA MEDIA: xóa shortcut cũ để không còn hai biểu tượng sau khi đổi tên thành Reelix.
Type: files; Name: "{group}\HANA MEDIA.lnk"
Type: files; Name: "{autodesktop}\HANA MEDIA.lnk"

[Icons]
Name: "{group}\Reelix"; Filename: "{app}\HanaMedia.exe"
Name: "{autodesktop}\Reelix"; Filename: "{app}\HanaMedia.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\HanaMedia.exe"; Description: "Mở Reelix"; Flags: nowait postinstall skipifsilent
; Tự cập nhật trong app: bộ cài chạy im lặng với /RELAUNCH=1 rồi mở lại app khi chép xong.
Filename: "{app}\HanaMedia.exe"; Flags: nowait; Check: ShouldRelaunch

[Code]
function EscapedAppPrefixPS: String;
var
  AppDir: String;
begin
  AppDir := RemoveBackslashUnlessRoot(ExpandConstant('{app}')) + '\';
  StringChangeEx(AppDir, '''', '''''', True);
  Result := AppDir;
end;

function IsHanaMediaRunning: Boolean;
var
  ResultCode: Integer;
  PsCmd: String;
begin
  ResultCode := 1;
  PsCmd := '-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "' +
    '$p=''' + EscapedAppPrefixPS + ''';' +
    '$hit=Get-CimInstance Win32_Process -Filter ''Name=''''HanaMedia.exe'''''' -ErrorAction SilentlyContinue | ' +
    'Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($p, [System.StringComparison]::OrdinalIgnoreCase) };' +
    'if ($hit) { exit 0 } else { exit 1 }"';
  Result := Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    PsCmd, '', SW_HIDE, ewWaitUntilTerminated, ResultCode) and (ResultCode = 0);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Tries: Integer;
  ResultCode: Integer;
  KillCmd: String;
begin
  Result := '';
  if WizardSilent then
  begin
    Tries := 0;
    while (Tries < 20) and IsHanaMediaRunning do
    begin
      Sleep(250);
      Tries := Tries + 1;
    end;
    if IsHanaMediaRunning then
    begin
      Log('HanaMedia.exe in target install folder still running after grace wait; stopping matching PIDs.');
      KillCmd := '-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "' +
        '$p=''' + EscapedAppPrefixPS + ''';' +
        'Get-CimInstance Win32_Process -Filter ''Name=''''HanaMedia.exe'''''' -ErrorAction SilentlyContinue | ' +
        'Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($p, [System.StringComparison]::OrdinalIgnoreCase) } | ' +
        'ForEach-Object { & taskkill.exe /F /T /PID $_.ProcessId | Out-Null }"';
      Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
        KillCmd, '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
      Sleep(500);
    end;
  end;
end;

function ShouldRelaunch: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:RELAUNCH|0}') = '1');
end;

; 「简校·离线版」轻量覆盖升级包脚本（Inno Setup 6 / 7 通用）
; 仅打包主程序 SpellCheckerApp.exe、后端 Sidecar 与 LICENSE，跳过约 240 MB 的内置基础模型与 llama 组件。
; 仅用于已安装过完整版（hanproof-offline.exe）的老用户覆盖升级；新用户请使用 setup.iss。
#define MyAppName "简校·离线版"
#define MyAppInstallFolder "hanproof-offline"
#define MyAppVersion "1.1.0"
#define MyAppPublisher "cineloom365"
#define MyAppURL "https://cineloom365.com"
#define MyAppExeName "SpellCheckerApp.exe"
#define MySidecarExeName "spellchecker-backend.exe"
#define MyAppId "{8F3B6D12-5C47-4A21-9E18-C1E003650100}"

[Setup]
; 与完整版保持相同 AppId 以自动复用原安装路径与单实例锁
AppId={{8F3B6D12-5C47-4A21-9E18-C1E003650100}
AppName={#MyAppName} 升级补丁
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppInstallFolder}
UsePreviousAppDir=yes
DisableProgramGroupPage=yes
DisableWelcomePage=no
DisableDirPage=no
; 不覆盖完整版的卸载程序与自定义卸载弹窗
Uninstallable=no
CreateUninstallRegKey=no
SetupIconFile=..\..\src-tauri\icons\icon.ico
WizardImageFile=..\assets\wizard_sidebar.bmp
OutputDir=..\..\dist
OutputBaseFilename=hanproof-offline-update
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
AppMutex=Local\com.cineloom365.offline-proofreader.single-instance
PrivilegesRequiredOverridesAllowed=dialog

[Languages]
Name: "chinesesimp"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "chinesetrad"; MessagesFile: "compiler:Languages\ChineseTraditional.isl"

[Messages]
WelcomeLabel2=本升级包仅更新「{#MyAppName}」主程序与后端服务（不改动已安装的模型、个人词库、配置及激活记录）。%n%n如尚未安装过完整版，请先下载安装完整安装包 hanproof-offline.exe。

[Files]
Source: "..\..\src-tauri\target\release\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\src-tauri\binaries\spellchecker-backend-x86_64-pc-windows-msvc.exe"; DestDir: "{app}"; DestName: "{#MySidecarExeName}"; Flags: ignoreversion
Source: "..\..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "升级完成后立即启动 {#MyAppName}"; Flags: nowait postinstall runasoriginaluser

[Code]
function IsExistingFullInstall(DirPath: String): Boolean;
begin
  Result := FileExists(DirPath + '\models\macbert4csc-v1\model.onnx')
    and FileExists(DirPath + '\llama\llama-server.exe');
end;

function FindPreviousInstallDir(): String;
var
  KeyPath: String;
  Val: String;
begin
  Result := '';
  KeyPath := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{#MyAppId}_is1';
  if RegQueryStringValue(HKLM, KeyPath, 'InstallLocation', Val) and (Val <> '') then
    Result := RemoveBackslashUnlessRoot(Trim(Val))
  else if RegQueryStringValue(HKCU, KeyPath, 'InstallLocation', Val) and (Val <> '') then
    Result := RemoveBackslashUnlessRoot(Trim(Val))
  else if IsWin64 and RegQueryStringValue(HKLM64, KeyPath, 'InstallLocation', Val) and (Val <> '') then
    Result := RemoveBackslashUnlessRoot(Trim(Val));
end;

function InitializeSetup(): Boolean;
begin
  Result := True;
end;

procedure InitializeWizard();
var
  PrevDir: String;
begin
  PrevDir := FindPreviousInstallDir();
  if (PrevDir <> '') and DirExists(PrevDir) then
    WizardForm.DirEdit.Text := PrevDir;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  TargetDir: String;
begin
  Result := True;
  if CurPageID = wpSelectDir then
  begin
    TargetDir := RemoveBackslashUnlessRoot(Trim(WizardDirValue()));
    if not IsExistingFullInstall(TargetDir) then
    begin
      MsgBox(
        '在以下目录未检测到完整的「{#MyAppName}」安装（缺少内置模型或推理组件）：' + #13#10 +
        TargetDir + #13#10#13#10 +
        '请选择原完整版的安装目录；如果是首次安装，请改用完整安装包 hanproof-offline.exe。',
        mbError,
        MB_OK
      );
      Result := False;
    end;
  end;
end;

procedure UpdateFullInstallVersionReg();
var
  KeyPath: String;
  InstallDir: String;
  TargetDir: String;
begin
  KeyPath := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{#MyAppId}_is1';
  TargetDir := RemoveBackslashUnlessRoot(Trim(ExpandConstant('{app}')));

  if RegQueryStringValue(HKLM, KeyPath, 'InstallLocation', InstallDir) and
     (CompareText(RemoveBackslashUnlessRoot(Trim(InstallDir)), TargetDir) = 0) then
  begin
    RegWriteStringValue(HKLM, KeyPath, 'DisplayVersion', '{#MyAppVersion}');
    RegWriteStringValue(HKLM, KeyPath, 'DisplayName', '{#MyAppName} version {#MyAppVersion}');
  end
  else if RegQueryStringValue(HKCU, KeyPath, 'InstallLocation', InstallDir) and
          (CompareText(RemoveBackslashUnlessRoot(Trim(InstallDir)), TargetDir) = 0) then
  begin
    RegWriteStringValue(HKCU, KeyPath, 'DisplayVersion', '{#MyAppVersion}');
    RegWriteStringValue(HKCU, KeyPath, 'DisplayName', '{#MyAppName} version {#MyAppVersion}');
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    UpdateFullInstallVersionReg();
end;

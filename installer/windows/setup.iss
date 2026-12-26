; 「简校·离线版」正式向导安装脚本（Inno Setup 6 / 7 通用）
#define MyAppName "简校·离线版"
#define MyAppInternalDir "SpellCheckerApp"
#define MyAppInstallFolder "hanproof-offline"
#define MyAppVersion "1.1.0"
#define MyAppPublisher "cineloom365"
#define MyAppURL "https://cineloom365.com"
#define MyAppExeName "SpellCheckerApp.exe"
#define MySidecarExeName "spellchecker-backend.exe"

[Setup]
AppId={{8F3B6D12-5C47-4A21-9E18-C1E003650100}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppInstallFolder}
UsePreviousAppDir=yes
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
DisableDirPage=no
DisableWelcomePage=no
LicenseFile=..\docs\eula_zh.txt
InfoBeforeFile=..\docs\info_before_zh.txt
SetupIconFile=..\..\src-tauri\icons\icon.ico
WizardImageFile=..\assets\wizard_sidebar.bmp
OutputDir=..\..\dist
OutputBaseFilename=hanproof-offline
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#MyAppExeName}
AppMutex=Local\com.cineloom365.offline-proofreader.single-instance

[Languages]
Name: "chinesesimp"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "chinesetrad"; MessagesFile: "compiler:Languages\ChineseTraditional.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Dirs]
Name: "{app}\data"; Permissions: users-modify
Name: "{app}\data\logs"; Permissions: users-modify
Name: "{app}\data\webview"; Permissions: users-modify
Name: "{code:GetEnhModelsDir}"; Permissions: users-modify

[Files]
Source: "..\..\src-tauri\target\release\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\src-tauri\binaries\spellchecker-backend-x86_64-pc-windows-msvc.exe"; DestDir: "{app}"; DestName: "{#MySidecarExeName}"; Flags: ignoreversion
Source: "..\..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\models\macbert4csc-v1\manifest.json"; DestDir: "{app}\models\macbert4csc-v1"; Flags: ignoreversion
Source: "..\..\models\macbert4csc-v1\model.onnx"; DestDir: "{app}\models\macbert4csc-v1"; Flags: ignoreversion
Source: "..\..\models\macbert4csc-v1\vocab.txt"; DestDir: "{app}\models\macbert4csc-v1"; Flags: ignoreversion
Source: "..\..\tools\llama\llama-server.exe"; DestDir: "{app}\llama"; Flags: ignoreversion
Source: "..\..\tools\llama\*.dll"; DestDir: "{app}\llama"; Excludes: "llama-batched-bench-impl.dll,llama-bench-impl.dll,llama-cli-impl.dll,llama-completion-impl.dll,llama-fit-params-impl.dll,llama-perplexity-impl.dll,llama-quantize-impl.dll"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"
Name: "{group}\卸载"; Filename: "{uninstallexe}"
Name: "{app}\卸载"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "立即启动 {#MyAppName}"; Flags: nowait postinstall skipifsilent

[Code]
var
  EnhDirPage: TInputDirWizardPage;
  SavedEnhDir: String;
  LastAutoEnhBase: String;
  UninstallHasSavedGguf: Boolean;
  UninstallHasUserGguf: Boolean;
  UninstallHasLegacyGguf: Boolean;
  DeleteModelsOnUninstall: Boolean;
  DeleteUserDataOnUninstall: Boolean;

procedure InitializeWizard();
begin
  EnhDirPage := CreateInputDirPage(
    wpSelectDir,
    '选择大模型增强包存放位置',
    '以后导入的离线增强大模型（.gguf，通常 2～4 GB）将保存在此位置。',
    '默认与软件安装在一起（models\enhancement），您也可以点击“浏览”改存到 D 盘或其他大容量磁盘：',
    False,
    ''
  );
  EnhDirPage.Add('');
  LastAutoEnhBase := '';
  EnhDirPage.Values[0] := '';
end;

procedure SyncDefaultEnhDir();
var
  DefaultBase: String;
begin
  DefaultBase := RemoveBackslashUnlessRoot(WizardDirValue()) + '\models';
  if (EnhDirPage.Values[0] = '') or (EnhDirPage.Values[0] = LastAutoEnhBase) then
  begin
    LastAutoEnhBase := DefaultBase;
    EnhDirPage.Values[0] := DefaultBase;
  end;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = wpSelectDir) or (CurPageID = EnhDirPage.ID) then
    SyncDefaultEnhDir();
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if CurPageID = wpSelectDir then
    SyncDefaultEnhDir();
end;

function GetEnhModelsDir(Param: String): String;
var
  Base: String;
begin
  Base := '';
  if EnhDirPage <> nil then
    Base := RemoveBackslashUnlessRoot(Trim(EnhDirPage.Values[0]));
  if Base = '' then
    Base := RemoveBackslashUnlessRoot(WizardDirValue()) + '\models';
  if Lowercase(ExtractFileName(Base)) = 'enhancement' then
    Result := Base
  else
    Result := Base + '\enhancement';
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  EnhDir: String;
  HintFile: String;
  Lines: TArrayOfString;
begin
  if CurStep = ssPostInstall then
  begin
    EnhDir := GetEnhModelsDir('');
    ForceDirectories(EnhDir);
    HintFile := ExpandConstant('{app}\enhancement_dir.txt');
    SetArrayLength(Lines, 1);
    Lines[0] := EnhDir;
    SaveStringsToUTF8File(HintFile, Lines, False);
  end;
end;

function DirHasGguf(DirPath: String): Boolean;
var
  FindRec: TFindRec;
begin
  Result := False;
  if DirExists(DirPath) then
  begin
    if FindFirst(DirPath + '\*.gguf', FindRec) then
    begin
      try
        Result := True;
      finally
        FindClose(FindRec);
      end;
    end;
  end;
end;

procedure ShowUninstallOptionsDialog(HasGguf, HasUserData: Boolean; ModelPath: String);
var
  Form: TSetupForm;
  LblIntro, LblModelPath, LblDataHint: TNewStaticText;
  ChkModels, ChkData: TNewCheckBox;
  OkBtn: TNewButton;
  FormH, CurY, PadX, ContentW, BtnW: Integer;
begin
  DeleteModelsOnUninstall := False;
  DeleteUserDataOnUninstall := False;
  if (not HasGguf) and (not HasUserData) then
    Exit;
  if UninstallSilent() then
    Exit;

  FormH := 102;
  if HasGguf then
    FormH := FormH + 66;
  if HasUserData then
    FormH := FormH + 54;

  #if VER >= EncodeVer(6,6,0)
    Form := CreateCustomForm(468, FormH, False, True);
  #else
    Form := CreateCustomForm();
    Form.ClientWidth := ScaleX(468);
    Form.ClientHeight := ScaleY(FormH);
  #endif
  try
    Form.Caption := '{#MyAppName} 卸载';
    Form.Position := poScreenCenter;

    PadX := ScaleX(18);
    ContentW := Form.ClientWidth - PadX * 2;
    CurY := ScaleY(16);

    LblIntro := TNewStaticText.Create(Form);
    LblIntro.Parent := Form;
    LblIntro.Left := PadX;
    LblIntro.Top := CurY;
    LblIntro.Width := ContentW;
    LblIntro.Height := ScaleY(28);
    LblIntro.AutoSize := False;
    LblIntro.WordWrap := True;
    LblIntro.Caption := '请选择卸载时要一并删除的项目（未勾选将保留，日后重装可继续使用）：';
    CurY := CurY + ScaleY(34);

    if HasGguf then
    begin
      ChkModels := TNewCheckBox.Create(Form);
      ChkModels.Parent := Form;
      ChkModels.Left := PadX;
      ChkModels.Top := CurY;
      ChkModels.Width := ContentW;
      ChkModels.Height := ScaleY(20);
      ChkModels.Checked := False;
      ChkModels.Caption := '同时删除本地增强大模型（.gguf，释放磁盘空间）';
      CurY := CurY + ScaleY(22);

      LblModelPath := TNewStaticText.Create(Form);
      LblModelPath.Parent := Form;
      LblModelPath.Left := PadX + ScaleX(20);
      LblModelPath.Top := CurY;
      LblModelPath.Width := ContentW - ScaleX(20);
      LblModelPath.Height := ScaleY(32);
      LblModelPath.AutoSize := False;
      LblModelPath.WordWrap := True;
      LblModelPath.ShowAccelChar := False;
      LblModelPath.Font.Color := clGrayText;
      LblModelPath.Caption := '路径：' + ModelPath;
      CurY := CurY + ScaleY(40);
    end;

    if HasUserData then
    begin
      ChkData := TNewCheckBox.Create(Form);
      ChkData.Parent := Form;
      ChkData.Left := PadX;
      ChkData.Top := CurY;
      ChkData.Width := ContentW;
      ChkData.Height := ScaleY(20);
      ChkData.Checked := False;
      ChkData.Caption := '同时删除自定义词库、配置、数据库与离线激活记录';
      CurY := CurY + ScaleY(22);

      LblDataHint := TNewStaticText.Create(Form);
      LblDataHint.Parent := Form;
      LblDataHint.Left := PadX + ScaleX(20);
      LblDataHint.Top := CurY;
      LblDataHint.Width := ContentW - ScaleX(20);
      LblDataHint.Height := ScaleY(20);
      LblDataHint.AutoSize := False;
      LblDataHint.WordWrap := True;
      LblDataHint.Font.Color := clGrayText;
      LblDataHint.Caption := '（未勾选则在日后重装时自动恢复本地用户数据）';
      CurY := CurY + ScaleY(28);
    end;

    OkBtn := TNewButton.Create(Form);
    OkBtn.Parent := Form;
    OkBtn.Caption := '继续卸载';
    BtnW := Form.CalculateButtonWidth([OkBtn.Caption]);
    if BtnW < ScaleX(96) then
      BtnW := ScaleX(96);
    OkBtn.Width := BtnW;
    OkBtn.Height := ScaleY(26);
    OkBtn.Left := Form.ClientWidth - PadX - BtnW;
    OkBtn.Top := Form.ClientHeight - ScaleY(14) - OkBtn.Height;
    OkBtn.Default := True;
    OkBtn.ModalResult := mrOk;

    if Form.ShowModal() = mrOk then
    begin
      if HasGguf then
        DeleteModelsOnUninstall := ChkModels.Checked;
      if HasUserData then
        DeleteUserDataOnUninstall := ChkData.Checked;
    end;
  finally
    Form.Free();
  end;
end;

function StripLeadingBom(S: String): String;
begin
  Result := S;
  if (Length(Result) >= 1) and (Ord(Result[1]) = $FEFF) then
    Delete(Result, 1, 1);
end;

procedure DeleteFilesByPattern(DirPath, Pattern: String);
var
  FindRec: TFindRec;
begin
  if not DirExists(DirPath) then
    Exit;
  if FindFirst(DirPath + '\' + Pattern, FindRec) then
  begin
    try
      repeat
        if (FindRec.Attributes and FILE_ATTRIBUTE_DIRECTORY) = 0 then
          DeleteFile(DirPath + '\' + FindRec.Name);
      until not FindNext(FindRec);
    finally
      FindClose(FindRec);
    end;
  end;
end;

procedure CleanEnhMetadataAndEmptyDirs(DirPath: String);
begin
  if (DirPath = '') or (not DirExists(DirPath)) then
    Exit;
  if not DirHasGguf(DirPath) then
  begin
    DeleteFile(DirPath + '\packs_manifest.json');
    DeleteFile(DirPath + '\pack_manifest.json');
    DeleteFilesByPattern(DirPath, '*.gguf.part');
    DeleteFilesByPattern(DirPath, '*.gguf.importing');
    RemoveDir(DirPath);
    RemoveDir(ExtractFileDir(DirPath));
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  BaseDataDir: String;
  UserEnhDir: String;
  LegacyEnhDir: String;
  AppDir: String;
  HintFile: String;
  Lines: TArrayOfString;
  HasAnyGguf: Boolean;
  HasUserData: Boolean;
  ShowPath: String;
begin
  BaseDataDir := ExpandConstant('{userappdata}\{#MyAppInternalDir}');
  UserEnhDir := BaseDataDir + '\models\enhancement';
  AppDir := ExpandConstant('{app}');
  LegacyEnhDir := AppDir + '\models\enhancement';

  if CurUninstallStep = usUninstall then
  begin
    SavedEnhDir := '';
    HintFile := AppDir + '\enhancement_dir.txt';
    if FileExists(HintFile) and LoadStringsFromFile(HintFile, Lines) then
    begin
      if GetArrayLength(Lines) > 0 then
        SavedEnhDir := RemoveBackslashUnlessRoot(Trim(StripLeadingBom(Lines[0])));
    end;

    UninstallHasSavedGguf := (SavedEnhDir <> '') and DirHasGguf(SavedEnhDir);
    UninstallHasUserGguf := DirHasGguf(UserEnhDir);
    UninstallHasLegacyGguf := DirHasGguf(LegacyEnhDir);
    HasAnyGguf := UninstallHasSavedGguf or UninstallHasUserGguf or UninstallHasLegacyGguf;
    HasUserData := DirExists(AppDir + '\data') or DirExists(BaseDataDir + '\data');

    ShowPath := '';
    if UninstallHasSavedGguf then
      ShowPath := SavedEnhDir
    else if UninstallHasLegacyGguf then
      ShowPath := LegacyEnhDir
    else if UninstallHasUserGguf then
      ShowPath := UserEnhDir;

    ShowUninstallOptionsDialog(HasAnyGguf, HasUserData, ShowPath);
  end
  else if CurUninstallStep = usPostUninstall then
  begin
    DeleteFile(AppDir + '\enhancement_dir.txt');

    if DeleteModelsOnUninstall then
    begin
      if UninstallHasSavedGguf then
      begin
        DelTree(SavedEnhDir, True, True, True);
        RemoveDir(ExtractFileDir(SavedEnhDir));
      end;
      if UninstallHasUserGguf then
      begin
        DelTree(UserEnhDir, True, True, True);
        RemoveDir(BaseDataDir + '\models');
      end;
      if UninstallHasLegacyGguf then
      begin
        DelTree(LegacyEnhDir, True, True, True);
        RemoveDir(AppDir + '\models');
      end;
    end;

    if DirExists(AppDir + '\data\webview') then
      DelTree(AppDir + '\data\webview', True, True, True);

    if DeleteUserDataOnUninstall then
    begin
      if DirExists(AppDir + '\data') then
        DelTree(AppDir + '\data', True, True, True);
      if DirExists(BaseDataDir + '\data') then
        DelTree(BaseDataDir + '\data', True, True, True);
      CleanEnhMetadataAndEmptyDirs(SavedEnhDir);
      CleanEnhMetadataAndEmptyDirs(UserEnhDir);
      CleanEnhMetadataAndEmptyDirs(LegacyEnhDir);
    end;

    // 仅删除空目录（若用户选择保留 .gguf 或用户数据，RemoveDir 会安全跳过）
    if SavedEnhDir <> '' then
    begin
      RemoveDir(SavedEnhDir);
      RemoveDir(ExtractFileDir(SavedEnhDir));
    end;
    RemoveDir(UserEnhDir);
    RemoveDir(BaseDataDir + '\models');
    RemoveDir(BaseDataDir);
    RemoveDir(LegacyEnhDir);
    RemoveDir(AppDir + '\models');
    RemoveDir(AppDir);
  end;
end;

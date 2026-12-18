#define Build GetVersionNumbersString("..\dist\PaperSail.exe")
#ifndef Release
  #error Provide the release version
#endif
#define Bin "..\dist\PaperSail.exe"
[Setup]
AppId={{372F4081-FA88-47C5-9ADB-3525ACFBE912}
AppName=文舟 PaperSail
AppVersion={#Release}
AppVerName=文舟 PaperSail {#Release}
AppPublisher=PaperSail
AppPublisherURL=https://github.com/izjxnxn/PaperSail
DefaultDirName={localappdata}\Programs\PaperSail
DefaultGroupName=文舟 PaperSail
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=PaperSail-{#Release}-Setup-x64
SetupIconFile=..\resources\app.ico
UninstallDisplayIcon={app}\PaperSail.exe
VersionInfoVersion={#Build}
WizardStyle=modern
DisableProgramGroupPage=yes
DisableDirPage=no
DisableWelcomePage=no
AllowNoIcons=yes
UsePreviousTasks=yes
UsePreviousLanguage=no
CreateUninstallRegKey=not IsTest
SetupMutex=PaperSailUserSetup
CloseApplications=no
RestartApplications=no
Compression=zip
SolidCompression=no
MinVersion=10.0
[Languages]
Name: "zh"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"
[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; Flags: unchecked
[Files]
Source: "{#Bin}"; DestDir: "{app}"; Flags: ignoreversion; AfterInstall: VerifyApp
Source: "..\dist\{#Worker}"; DestDir: "{app}"; Flags: ignoreversion nocompression
Source: "..\dist\engine.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\mineru-zotero-bridge.xpi"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\使用说明.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\RELEASE_NOTES.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\licenses\*"; DestDir: "{app}\licenses"; Flags: recursesubdirs ignoreversion
Source: "..\dist\PaperSail-{#Release}-source.zip"; DestDir: "{app}"; DestName: "PaperSail-source.zip"; Flags: ignoreversion
Source: "..\dist\installed-version.txt"; DestDir: "{app}"; Flags: ignoreversion
[Icons]
Name: "{autoprograms}\文舟 PaperSail"; Filename: "{app}\PaperSail.exe"; Check: not IsTest
Name: "{autodesktop}\文舟 PaperSail"; Filename: "{app}\PaperSail.exe"; Tasks: desktopicon; Check: not IsTest
[Run]
Filename: "{app}\PaperSail.exe"; Description: "启动文舟，检查 Zotero 桥接插件"; Flags: postinstall nowait skipifsilent unchecked; Check: not IsTest
[Code]
var
  Previous, Destination: String;
  Completed, HasPrevious: Boolean;

function IsTest: Boolean;
begin
  Result := (GetEnv('PAPERSAIL_QA') = 'isolated') and (GetEnv('MINERU_ZOTERO_HOME') <> '');
end;

function HomePath: String;
begin
  Result := GetEnv('MINERU_ZOTERO_HOME');
  if Result = '' then Result := ExpandConstant('{localappdata}\ZoteroMinerU');
end;

procedure InitializeWizard;
var Info: String;
begin
  Info := '安装程序只管理文舟程序文件。请先从托盘退出旧版。';
  if FileExists(AddBackslash(HomePath) + 'settings.json') or FileExists(AddBackslash(HomePath) + 'jobs-v2.sqlite3') then
    Info := '已识别旧版数据。升级将沿用本账户配置、密钥与历史任务，首次启动前自动备份。' + #13#10 + HomePath;
  WizardForm.WelcomeLabel2.Caption := Info + #13#10#13#10 +
    '从便携版升级时，原目录和输出文献保留。请勿选择旧便携版目录。' + #13#10#13#10 +
    '安装完成后请在「设置 → 关于与更新」核对 Zotero 插件。';
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
  Dir: String;
  OldV, NewV: Int64;
  Files: TFindRec;
begin
  Result := '';
  Dir := AddBackslash(ExpandConstant('{app}'));
  Destination := Dir + 'PaperSail.exe';
  if FileExists(AddBackslash(HomePath) + 'application.lock') then begin
    Result := '检测到程序锁。请从托盘退出旧版，异常退出时先重新打开并正常退出。';
    exit;
  end;
  if not (FileExists(Dir + 'installed-version.txt') and FileExists(Dir + 'PaperSail.exe') and
      FileExists(Dir + 'unins000.dat')) and FindFirst(Dir + '*', Files) then begin
    try
      repeat
        if (Files.Name <> '.') and (Files.Name <> '..') then begin
          Result := '此目录已有其他文件。请选择空目录，旧便携版配置会自动沿用。';
          exit;
        end;
      until not FindNext(Files);
    finally
      FindClose(Files);
    end;
  end;
  if FileExists(Destination) and GetPackedVersion(Destination, OldV) and
      GetPackedVersion(ExpandConstant('{srcexe}'), NewV) and (ComparePackedVersion(OldV, NewV) > 0) then begin
    Result := '已安装更高版本，取消降级。';
    exit;
  end;
  if not FileExists(ExpandConstant('{tmp}\PaperSail.exe')) then ExtractTemporaryFile('PaperSail.exe');
  if not Exec(ExpandConstant('{tmp}\PaperSail.exe'), '--prepare-upgrade', ExpandConstant('{tmp}'), SW_HIDE, ewWaitUntilTerminated, Code)
      or (Code <> 0) then begin
    Result := '旧配置解密、任务库校验或程序锁检查未通过。未替换程序，请检查旧版并重试。';
    exit;
  end;
  if FileExists(Destination) then begin
    Previous := ExpandConstant('{tmp}\previous.exe');
    if not FileCopy(Destination, Previous, False) then begin
      Result := '无法备份原程序，已取消。';
      exit;
    end;
    HasPrevious := True;
  end;
end;

procedure VerifyApp;
begin
  if GetSHA256OfFile(Destination) <> GetSHA256OfFile(ExpandConstant('{tmp}\PaperSail.exe')) then
    RaiseException('安装文件核验失败');
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then Completed := True;
end;

procedure DeinitializeSetup;
begin
  if HasPrevious and not Completed and FileExists(Previous) then
    if not FileCopy(Previous, Destination, False) then
      MsgBox('恢复旧程序失败，请重新运行旧版安装包。数据目录未被卸载。', mbError, MB_OK);
end;

function InitializeUninstall: Boolean;
begin
  Result := not FileExists(AddBackslash(HomePath) + 'application.lock');
  if not Result and not UninstallSilent then
    MsgBox('请先退出文舟。卸载仅清理程序文件，用户文献和设置保留。', mbInformation, MB_OK);
end;

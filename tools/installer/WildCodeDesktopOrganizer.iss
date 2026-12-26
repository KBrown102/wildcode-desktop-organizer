; WildCode 桌面整理 安装包脚本（Inno Setup 6）
; 构建：py -3.12 tools\build_installer.py
; 参数由构建脚本传入：MyAppVersion / MyAppDir（目录版产物）/ MySourceRoot（仓库根）

#define MyAppName "WildCode 桌面整理"
#define MyAppShort "WildCodeDesktopOrganizer"
#define MyAppExeName "WildCodeDesktopOrganizer.exe"
#define MyPublisher "WildCode"
#define MyAppId "90DB09D8-B04C-45C4-8AE6-BDDB3D02E2E2"
#define MyAppURL "https://github.com/KBrown102/wildcode-desktop-organizer"

#ifndef MyAppVersion
  #define MyAppVersion "0.0.0.0"
#endif
#ifndef MyAppDir
  #define MyAppDir "..\..\dist\WildCodeDesktopOrganizer"
#endif
#ifndef MySourceRoot
  #define MySourceRoot "..\.."
#endif

[Setup]
AppId={{{#MyAppId}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyPublisher}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName={autopf}\{#MyAppShort}
DefaultGroupName={#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName} {#MyAppVersion}
OutputDir={#MySourceRoot}\dist
OutputBaseFilename=WildCode-Desktop-Organizer-Setup-{#MyAppVersion}
SetupIconFile={#MySourceRoot}\assets\app.ico
Compression=lzma2/max
SolidCompression=yes
; 免 UAC：默认装到用户程序目录（{autopf} 在 lowest 下 = {userpf}），目录选择页保留，可浏览改到别的盘
PrivilegesRequired=lowest
DisableDirPage=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=yes
RestartApplications=no
AllowNoIcons=yes
DisableProgramGroupPage=yes
VersionInfoVersion={#MyAppVersion}
VersionInfoCompany={#MyPublisher}
VersionInfoDescription={#MyAppName} 安装程序
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}

[Languages]
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加图标："; Flags: unchecked

[Files]
Source: "{#MyAppDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; 覆盖升级时清掉 Inno 自己留下的临时文件
Type: files; Name: "{app}\is-*.tmp"

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
; 手动装完勾选「立即运行」
Filename: "{app}\{#MyAppExeName}"; Description: "立即运行 {#MyAppName}"; Flags: nowait postinstall skipifsilent
; 自动更新走静默安装（/SILENT）时没有勾选项，装完直接拉起新版本
Filename: "{app}\{#MyAppExeName}"; Flags: nowait; Check: WizardSilent

[UninstallRun]
; 卸载前先让程序处理「之前收纳到其他盘的文件」：按剩余空间搬回桌面 / 只在桌面放快捷方式，
; 完成后往桌面写一份卸载说明 txt。是否静默由程序自己看父进程命令行（/SILENT /VERYSILENT），
; 覆盖升级 / 自动更新时新安装器放了升级标记（见 [Code]），程序看到标记会直接跳过。
Filename: "{app}\{#MyAppExeName}"; Parameters: "--uninstall-restore"; Flags: waituntilterminated skipifdoesntexist; RunOnceId: "WcOrgUninstallRestore"

[UninstallDelete]
; 只清程序目录里的运行日志；配置目录 %APPDATA%\WildCodeDesktopOrganizer 保留；
; 收纳根目录（比如 F:\WildCode 桌面收纳）和里面的文件、收纳记录永远不删。
Type: files; Name: "{app}\*.log"

[Code]
function UpgradeFlagPath(): String;
begin
  Result := AddBackslash(GetEnv('TEMP')) + 'WildCodeDesktopOrganizer.upgrade.flag';
end;

function InitializeSetup(): Boolean;
begin
  // 安装器一起来就放标记：被它顺手调起的旧卸载器看到标记就只清程序，不做卸载后事
  SaveStringToFile(UpgradeFlagPath(), 'upgrade', False);
  Result := True;
end;

procedure DeinitializeSetup();
begin
  DeleteFile(UpgradeFlagPath());
end;
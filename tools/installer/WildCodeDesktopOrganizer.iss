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

[UninstallDelete]
; 只清程序目录里的运行日志；配置目录 %APPDATA%\WildCodeDesktopOrganizer 保留
Type: files; Name: "{app}\*.log"
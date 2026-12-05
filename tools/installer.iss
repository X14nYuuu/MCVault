; 方块云匣 Windows 安装程序（Inno Setup 6）
;
; 编译：  "C:\Users\<你>\AppData\Local\Programs\Inno Setup 6\ISCC.exe" tools\installer.iss
; 前置：  先跑 tools\make_release.py 生成 dist\方块云匣_v<版本>_Win64\
;
; 为什么装到 %LOCALAPPDATA%\Programs：
;   程序要在自己旁边写 config.json 和 _assets（QSS 小图标），
;   装进 Program Files 会因为没写权限而丢配置，所以默认 per-user、不需要管理员。

#define AppName "方块云匣"
#ifndef AppVer
  #define AppVer "1.0.2"
#endif
#define AppExe "方块云匣.exe"
#define AppUrl "https://github.com/X14nYuuu/MCVault"
#ifndef SrcDir
  #define SrcDir "..\dist\方块云匣_v1.0.2_Win64"
#endif

[Setup]
AppId={{B7E4A2C9-3F51-4D8E-9A6C-1E2D5F7A8B04}
AppName={#AppName} · MC 存档管家
AppVersion={#AppVer}
AppVerName={#AppName} {#AppVer}
AppPublisher=X14nYuuu
AppPublisherURL={#AppUrl}
AppSupportURL={#AppUrl}/issues
AppUpdatesURL={#AppUrl}/releases
VersionInfoCompany=X14nYuuu
VersionInfoDescription={#AppName} · MC 存档管家 安装程序
VersionInfoProductName={#AppName} · MC 存档管家
VersionInfoProductVersion={#AppVer}
VersionInfoVersion={#AppVer}

; per-user 安装：双击就能装，不弹 UAC
DefaultDirName={localappdata}\Programs\方块云匣
DefaultGroupName=方块云匣
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
; Inno 6 默认跳过欢迎页（DisableWelcomePage 默认 yes），改成显示，让用户第一眼看到品牌图
DisableWelcomePage=no
DisableDirPage=no

OutputDir=..\dist
OutputBaseFilename=方块云匣-{#AppVer}-安装版
SetupIconFile=..\app_icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName} · MC 存档管家
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
WizardImageFile=wizard.bmp
WizardImageStretch=no
WizardSmallImageFile=wizard_small.bmp
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0

; 程序已经在跑时先提示关掉，否则覆盖 exe 会失败
AppMutex=CubeVault.MC.Save.SingleInstance.v1
CloseApplications=yes
RestartApplications=no
SetupLogging=yes

; 简体中文语言文件来自 Inno Setup 官方翻译列表推荐的
; https://github.com/kira-96/Inno-Setup-Chinese-Simplified-Translation
[Languages]
Name: "cn"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: checkedonce

[Files]
Source: "{#SrcDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; Comment: "给存档做多版本快照"
Name: "{group}\使用说明"; Filename: "{app}\使用说明.md"
Name: "{group}\卸载 {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Comment: "给存档做多版本快照"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "立即启动 {#AppName}"; Flags: nowait postinstall skipifsilent

[Code]
// 覆盖安装开始前，注册表里的 DisplayVersion 还是旧版本号。
// 把它写进 {app}\prev_version.txt，新版本首次启动好判断"这是一次升级"，
// 让「已更新到 vX」弹窗对手动覆盖安装也生效。全新安装没有旧键，不写文件。
procedure CurStepChanged(CurStep: TSetupStep);
var
  Old: String;
begin
  if CurStep = ssInstall then
  begin
    Old := '';
    if not RegQueryStringValue(HKCU,
        'Software\Microsoft\Windows\CurrentVersion\Uninstall\{B7E4A2C9-3F51-4D8E-9A6C-1E2D5F7A8B04}_is1',
        'DisplayVersion', Old) then
      Old := '';
    if Old <> '' then
      SaveStringToFile(ExpandConstant('{app}\prev_version.txt'), Old, False);
  end;
end;
[UninstallDelete]
; 运行时生成、不是安装进去的，卸载时一并清掉（备份在文档目录，不在这里，不会误删）
Type: filesandordirs; Name: "{app}\_assets"
Type: files; Name: "{app}\config.json"
Type: files; Name: "{app}\config.json.tmp"
Type: files; Name: "{app}\error.log"

[Messages]
; 覆盖几条默认文案，把语气改成对普通用户友好的
cn.WelcomeLabel1=安装 方块云匣
cn.WelcomeLabel2=给《我的世界》存档做多版本快照的小工具。%n%n备份全部在你自己的硬盘上，不联网、不上传、不要账号。
cn.FinishedHeadingLabel=装好了
cn.FinishedLabel=方块云匣 已装到本机。桌面快捷方式叫「方块云匣」，双击就能用。%n%n第一次打开提示「Windows 已保护你的电脑」时，点「更多信息」→「仍要运行」——安装包没有买数字签名，不是病毒。

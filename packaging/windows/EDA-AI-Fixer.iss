#define MyAppName "EDA AI Fixer"
#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif
#ifndef MyAppVersionNumeric
  #define MyAppVersionNumeric "0.0.0.0"
#endif
#define MyAppPublisher "EDA_AI_Fixer"
#define MyAppExeName "EDA-AI-Fixer.exe"

[Setup]
AppId={{D7E983A0-7292-4D42-B8FB-20F0D8E6E3A7}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\EDA-AI-Fixer
DefaultGroupName=EDA AI Fixer
DisableProgramGroupPage=yes
DisableWelcomePage=no
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\dist
OutputBaseFilename=EDA-AI-Fixer-Setup
SetupIconFile=..\..\desktop\EDA-AI-Fixer.ico
UninstallDisplayIcon={app}\assets\EDA-AI-Fixer.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
LicenseFile=..\..\LICENSE
VersionInfoVersion={#MyAppVersionNumeric}
VersionInfoProductName=EDA AI Fixer
VersionInfoDescription=EDA AI Fixer installer
CloseApplications=yes
RestartApplications=no
SetupLogging=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional icons:"; Flags: checkedonce

[Files]
Source: "..\..\dist\EDA-AI-Fixer\*"; DestDir: "{app}"; Excludes: "models.json rules.json device-semantics.json .env.local"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "install-mode.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\dist\EDA-AI-Fixer\models.json"; DestDir: "{app}"; Flags: onlyifdoesntexist ignoreversion
Source: "..\..\dist\EDA-AI-Fixer\rules.json"; DestDir: "{app}"; Flags: onlyifdoesntexist ignoreversion
Source: "..\..\dist\EDA-AI-Fixer\device-semantics.json"; DestDir: "{app}"; Flags: onlyifdoesntexist ignoreversion

[Icons]
Name: "{autoprograms}\EDA AI Fixer\EDA AI Fixer Studio"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\assets\EDA-AI-Fixer.ico"
Name: "{autodesktop}\EDA AI Fixer"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\assets\EDA-AI-Fixer.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch EDA AI Fixer Studio"; Flags: nowait postinstall skipifsilent

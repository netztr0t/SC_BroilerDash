; Inno Setup script for the SC Telemetrie dashboard. Built by build.ps1.
#define AppName "SC Telemetrie"
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{6B0E8D52-3C47-4A0B-9E0D-5C1F7D2A9B31}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Community-Projekt (inoffiziell)
DefaultDirName={autopf}\SC Telemetrie
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; installs for the current user only - no admin rights needed
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\build-out\installer
OutputBaseFilename=SC-Telemetrie-Setup-{#AppVersion}
SetupIconFile=..\build-assets\icon.ico
UninstallDisplayIcon={app}\SC-Telemetrie.exe
InfoBeforeFile=INFO.txt
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "de"; MessagesFile: "compiler:Languages\German.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\build-out\dist\SC-Telemetrie\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\proto\LICENSE-StarCitizen-Developer-Terms.txt"; DestDir: "{app}\licenses"; Flags: ignoreversion
Source: "..\proto\NOTICE.txt"; DestDir: "{app}\licenses"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\SC-Telemetrie.exe"
Name: "{group}\{#AppName} deinstallieren"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\SC-Telemetrie.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\SC-Telemetrie.exe"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

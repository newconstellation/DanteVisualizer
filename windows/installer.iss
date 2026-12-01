; Inno Setup script for the Windows installer. Built by windows\build.ps1, which passes
; /DAppVersion and fills windows\build\app first.
;
; Installs for all users into Program Files (read-only, like the signed Mac app), adds Start
; menu (and optionally desktop) shortcuts, and adds Windows Firewall rules so the app can hear
; Dante devices. Dante networks with self-assigned 169.254 addresses show up in Windows as
; "Unidentified network", which Windows treats as Public, so the rules cover every profile;
; they allow incoming UDP for the app's own Python and netaudio daemon only.

#ifndef AppVersion
  #define AppVersion "0.0"
#endif
#define AppName "Dante Visualizer"
#define AppId "com.newconstellation.dantevisualizer"

[Setup]
AppId={{ffcab484-040a-4089-86f9-fabe712da70f}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=New Constellation
AppPublisherURL=https://github.com/newconstellation/DanteVisualizer
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=build
OutputBaseFilename={#AppName} {#AppVersion} Setup
SetupIconFile=build\app\engine\windows\app.ico
UninstallDisplayIcon={app}\engine\windows\app.ico
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; An upgrade starts from a clean copy (the person's data is in %LOCALAPPDATA%, not here).
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\engine"

[Files]
Source: "build\app\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\engine\windows\launcher.py"""; WorkingDir: "{app}\engine"; IconFilename: "{app}\engine\windows\app.ico"; AppUserModelID: "{#AppId}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\engine\windows\launcher.py"""; WorkingDir: "{app}\engine"; IconFilename: "{app}\engine\windows\app.ico"; AppUserModelID: "{#AppId}"; Tasks: desktopicon

[Run]
; Firewall: remove any rules from an earlier install, then add them again for this path.
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""{#AppName} (engine)"""; Flags: runhidden
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""{#AppName} (netaudio daemon)"""; Flags: runhidden
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""{#AppName} (engine)"" dir=in action=allow protocol=UDP profile=any program=""{app}\python\python.exe"" enable=yes"; Flags: runhidden; StatusMsg: "Allowing Dante traffic through Windows Firewall..."
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""{#AppName} (netaudio daemon)"" dir=in action=allow protocol=UDP profile=any program=""{app}\python\Lib\site-packages\netaudio\bin\netaudio-daemon.exe"" enable=yes"; Flags: runhidden
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\engine\windows\launcher.py"""; WorkingDir: "{app}\engine"; Description: "Open {#AppName}"; Flags: nowait postinstall skipifsilent runasoriginaluser

[UninstallRun]
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""{#AppName} (engine)"""; Flags: runhidden; RunOnceId: "FwEngine"
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""{#AppName} (netaudio daemon)"""; Flags: runhidden; RunOnceId: "FwDaemon"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\engine"

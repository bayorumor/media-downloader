; Inno Setup script for Media Downloader. Built by build.py --installer,
; which passes the version: ISCC /DAppVersion=1.0.0 installer.iss

#define AppName "Media Downloader"
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{8C1B6F0E-4D7A-4C51-9E2B-7A3F5D9C1E42}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
; Per-user install without admin rights: the app keeps logins, settings and
; updates in a data folder next to the exe, which must stay writable.
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\Media Downloader
DisableProgramGroupPage=yes
OutputDir=dist
OutputBaseFilename=MediaDownloader-Setup-{#AppVersion}
SetupIconFile=assets\icon.ico
UninstallDisplayIcon={app}\MediaDownloader.exe
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; Upgrades replace the program files; data\ (logins, settings, updates) stays.
Source: "dist\MediaDownloader\*"; DestDir: "{app}"; Excludes: "data\*"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; Files of the previous version that a new build no longer ships.
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\MediaDownloader.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\MediaDownloader.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\MediaDownloader.exe"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Data: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    Data := ExpandConstant('{app}\data');
    { Silent uninstalls keep the data; interactive ones ask. Downloaded
      media lives elsewhere and is never touched. }
    if DirExists(Data) and not UninstallSilent and
       (MsgBox('Also delete your saved logins, settings and updates?' + #13#10 +
               'Your downloaded files are not affected.',
               mbConfirmation, MB_YESNO) = IDYES) then
      DelTree(Data, True, True, True);
    RemoveDir(ExpandConstant('{app}'));
  end;
end;

#define MyAppName "SmartPost"
#ifndef MyAppVersion
  #define MyAppVersion "3.1.0"
#endif
#define MyAppPublisher "SmartPost"
#define MyAppExeName "SmartPost.exe"

[Setup]
AppId={{A18AF7C6-0CA7-4A48-9A5E-CB5178EEA458}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\SmartPost
DefaultGroupName=SmartPost
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist-installer
OutputBaseFilename=SmartPost_Instalador
SetupIconFile=..\assets\smartpost.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
MinVersion=10.0

[Files]
Source: "..\dist\SmartPost\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\docs\INSTRUCTIVO_USUARIO.pdf"; DestDir: "{app}\docs"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\SmartPost"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyAppExeName}"; AppUserModelID: "SmartPost.Desktop"
Name: "{autodesktop}\SmartPost"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyAppExeName}"; AppUserModelID: "SmartPost.Desktop"
Name: "{autoprograms}\SmartPost - Guía rápida"; Filename: "{app}\docs\INSTRUCTIVO_USUARIO.pdf"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\.smartpost-updates"

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Abrir SmartPost"; Flags: nowait postinstall skipifsilent

[Code]
procedure CurStepChanged(CurStep: TSetupStep);
var
  SeedPath: String;
  ResultCode: Integer;
begin
  if CurStep = ssPostInstall then
  begin
    // Only after all new files have been installed. The executable verifies
    // the manifest and restricts cleanup to its own obsolete binary folders.
    if not Exec(ExpandConstant('{app}\SmartPost.exe'), '--limpiar-componentes-antiguos', '',
      SW_HIDE, ewWaitUntilTerminated, ResultCode) or (ResultCode <> 0) then
      Log('No se pudieron retirar los componentes antiguos; se intentará en la próxima actualización.');
    SeedPath := ExpandConstant('{src}\SmartPost_Configuracion.json');
    if FileExists(SeedPath) then
    begin
      if not Exec(ExpandConstant('{app}\SmartPost.exe'),
        '--importar-configuracion-inicial "' + SeedPath + '"', '', SW_HIDE,
        ewWaitUntilTerminated, ResultCode) or (ResultCode <> 0) then
      begin
        if not WizardSilent then
          MsgBox('No pude cargar el archivo SmartPost_Configuracion.json. Revisalo antes de seguir.', mbError, MB_OK);
      end;
    end;
  end;
end;

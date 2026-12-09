; Revi's setup (V4): one file a classmate runs. `.venv\Scripts\python -m tools.build_installer` makes it (never by
; hand) from the folder PyInstaller built (dist\Revi), with the version and the folders below. For this user only, no
; administrator rights: the program in %LOCALAPPDATA%\Programs\Revi, a Start menu shortcut with Revi's id for Windows
; (V3: a pinned Revi and the running one are one taskbar button), "Start Revi with Windows" as a choice, an uninstall
; that keeps your data (%LOCALAPPDATA%\Revi: the user's answer of 2026-12-01). The setup holds only the program.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\Revi"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif

[Setup]
; One id for every version: a new setup replaces the program of the one before (your data stay).
AppId={{6F2D8A0E-5B3C-4D7A-9E21-3C8F4B6A1D57}
AppName=Revi
AppVersion={#AppVersion}
AppPublisher=Revi
DefaultDirName={autopf}\Revi
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Setup asks to quit a running Revi (the app holds this mutex, app/windows_id.py), also the project's copy.
AppMutex=Revi
CloseApplications=yes
RestartApplications=no
OutputDir={#OutputDir}
OutputBaseFilename=Revi-setup-{#AppVersion}
SetupIconFile=..\app\ui\revi.ico
UninstallDisplayIcon={app}\Revi.exe
UninstallDisplayName=Revi
Compression=lzma2/ultra64
SolidCompression=yes
LZMAUseSeparateProcess=yes
WizardStyle=modern
ShowLanguageDialog=auto

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "french"; MessagesFile: "compiler:Languages\French.isl"
Name: "arabic"; MessagesFile: "compiler:Languages\Arabic.isl"

[CustomMessages]
english.StartWithWindows=Start Revi with Windows (beside the clock)
french.StartWithWindows=Démarrer Revi avec Windows (près de l'horloge)
arabic.StartWithWindows=تشغيل Revi مع ويندوز (بجانب الساعة)
english.ItsChoices=Your choice:
french.ItsChoices=Votre choix :
arabic.ItsChoices=اختيارك:

[Tasks]
Name: "startup"; Description: "{cm:StartWithWindows}"; GroupDescription: "{cm:ItsChoices}"; Flags: unchecked

[InstallDelete]
; 32a: a new version replaces the program whole, so what an earlier one had and this one has not goes first (1.0.1
; kept 55 MB of 1.0.0's). Only the folders the build writes whole: never {app} itself (the uninstall's files are
; there), never your data (%LOCALAPPDATA%\Revi, tests/test_installed.py).
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\licenses"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\Revi"; Filename: "{app}\Revi.exe"; WorkingDir: "{app}"; AppUserModelID: "Revi"
Name: "{userstartup}\Revi"; Filename: "{app}\Revi.exe"; Parameters: "--autostart"; WorkingDir: "{app}"; AppUserModelID: "Revi"; Tasks: startup

[Run]
Filename: "{app}\Revi.exe"; Description: "{cm:LaunchProgram,Revi}"; Flags: nowait postinstall skipifsilent

[Code]
const
  NoteName = 'earlier copy.txt';   { app/earlier_copy.py's NOTE }

var
  StartupChosen: Boolean;

{ The folder of a copy run from a project folder (python with main.py), from its shortcut; '' for any other. }
function ProjectFolder(const Link: String): String;
var
  Shell, Shortcut: Variant;
  Target: String;
begin
  Result := '';
  if not FileExists(Link) then
    Exit;
  try
    Shell := CreateOleObject('WScript.Shell');
    Shortcut := Shell.CreateShortcut(Link);
    Target := LowerCase(ExtractFileName(Shortcut.TargetPath));
    if (Target = 'pythonw.exe') or (Target = 'python.exe') then
      Result := Shortcut.WorkingDirectory;
  except
    Result := '';
  end;
end;

{ True when this shortcut starts this installed program. }
function StartsThisCopy(const Link: String): Boolean;
var
  Shell, Shortcut: Variant;
begin
  Result := False;
  if not FileExists(Link) then
    Exit;
  try
    Shell := CreateOleObject('WScript.Shell');
    Shortcut := Shell.CreateShortcut(Link);
    Result := CompareText(Shortcut.TargetPath, ExpandConstant('{app}\Revi.exe')) = 0;
  except
    Result := False;
  end;
end;

function StartupLink(const Name: String): String;
begin
  Result := ExpandConstant('{userstartup}\') + Name;
end;

function StartMenuLink(const Name: String): String;
begin
  Result := ExpandConstant('{userprograms}\') + Name;
end;

{ "Start Revi with Windows" ticked as it is now: this copy starts with Windows, or the project's copy did (the
  installed one takes its place). 41l: else unticked, though Inno Setup remembers the last setup's choice (you may
  have turned it off in Settings since). }
procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = wpSelectTasks) and not StartupChosen then
  begin
    StartupChosen := True;
    if StartsThisCopy(StartupLink('Revi.lnk')) or (ProjectFolder(StartupLink('Revi.lnk')) <> '') or
       (ProjectFolder(StartupLink('Study Assistant.lnk')) <> '') then
      WizardSelectTasks('startup')
    else
      WizardSelectTasks('!startup');
  end;
end;

{ Notes the project's copy for the installed copy's first start (it offers that copy's data), when this one has no
  settings yet. }
procedure NoteEarlierCopy;
var
  Folder, Home: String;
  Lines: TArrayOfString;
begin
  Folder := ProjectFolder(StartMenuLink('Revi.lnk'));
  if Folder = '' then
    Folder := ProjectFolder(StartupLink('Revi.lnk'));
  if Folder = '' then
    Folder := ProjectFolder(StartMenuLink('Study Assistant.lnk'));
  if Folder = '' then
    Folder := ProjectFolder(StartupLink('Study Assistant.lnk'));
  Home := ExpandConstant('{localappdata}\Revi');
  if (Folder = '') or not FileExists(AddBackslash(Folder) + 'config.json') or FileExists(Home + '\config.json') then
    Exit;
  ForceDirectories(Home);
  SetArrayLength(Lines, 1);
  Lines[0] := Folder;
  SaveStringsToUTF8FileWithoutBOM(Home + '\' + NoteName, Lines, False);
end;

{ One copy's Revi.lnk, never both: the project's shortcuts give way to the installed copy's. }
procedure RemoveProjectLink(const Link: String);
begin
  if ProjectFolder(Link) <> '' then
    DeleteFile(Link);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
  begin
    NoteEarlierCopy;
    RemoveProjectLink(StartMenuLink('Revi.lnk'));
    RemoveProjectLink(StartMenuLink('Study Assistant.lnk'));
    RemoveProjectLink(StartupLink('Revi.lnk'));
    RemoveProjectLink(StartupLink('Study Assistant.lnk'));
  end;
end;

{ The uninstall removes this copy's shortcuts, also one the app made itself (Settings, "Start with Windows"), and
  never your data. }
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
  begin
    if StartsThisCopy(StartupLink('Revi.lnk')) then
      DeleteFile(StartupLink('Revi.lnk'));
    if StartsThisCopy(StartMenuLink('Revi.lnk')) then
      DeleteFile(StartMenuLink('Revi.lnk'));
  end;
end;

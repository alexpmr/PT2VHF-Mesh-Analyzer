#define AppName "PT2VHF Mesh Analyzer"
#define AppVersion "0.8.0"
[Setup]
AppId={{8AB1D4E5-9A9C-46DC-8C24-5D89A6D98701}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Alex, PT2VHF
DefaultDirName={localappdata}\Programs\PT2VHF Mesh Analyzer
DefaultGroupName=PT2VHF Mesh Analyzer
OutputDir=..\dist
OutputBaseFilename=PT2VHF-Mesh-Analyzer-Setup-Win10-Win11-x64
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=lowest
; Windows 10 1809 (build 17763) / Windows 11 x64. Inno compiler should reject older systems.
MinVersion=10.0.17763
ArchitecturesAllowed=x64compatible
UninstallDisplayIcon={app}\branding\mesh-analyzer.ico
WizardStyle=modern
SetupIconFile=..\branding\mesh-analyzer.ico
CloseApplications=no
RestartApplications=no
; #276: o app cria este mutex enquanto roda; o Setup espera ele sumir (no OTA, fecha as copias que sobraram).
AppMutex=PT2VHF_Mesh_Analyzer_Running

[Languages]
; O assistente abre no idioma do Windows; sem tradução para ele, em inglês. O Inno Setup não traz o malaio.
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "pt"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "de"; MessagesFile: "compiler:Languages\German.isl"
Name: "fr"; MessagesFile: "compiler:Languages\French.isl"
Name: "it"; MessagesFile: "compiler:Languages\Italian.isl"
Name: "pl"; MessagesFile: "compiler:Languages\Polish.isl"
Name: "tr"; MessagesFile: "compiler:Languages\Turkish.isl"

[CustomMessages]
en.CloseCheckFailed=Could not run the check for earlier processes. The installation will not continue.
pt.CloseCheckFailed=Falha ao executar a verificação de processos antigos. A instalação não continuará.
es.CloseCheckFailed=No se pudo ejecutar la verificación de procesos anteriores. La instalación no continuará.
de.CloseCheckFailed=Die Prüfung auf ältere Prozesse konnte nicht ausgeführt werden. Die Installation wird nicht fortgesetzt.
fr.CloseCheckFailed=Impossible de vérifier les anciens processus. L’installation ne continuera pas.
it.CloseCheckFailed=Impossibile eseguire il controllo dei processi precedenti. L’installazione non continuerà.
pl.CloseCheckFailed=Nie udało się sprawdzić wcześniejszych procesów. Instalacja nie będzie kontynuowana.
tr.CloseCheckFailed=Önceki işlemler denetlenemedi. Kurulum devam etmeyecek.
en.CloseFailed=The previous version could not be closed safely. The installation was stopped to protect your data. See installer-close.log in the Mesh Analyzer data folder. Code: %1
pt.CloseFailed=Não foi possível encerrar com segurança a versão anterior. A instalação foi interrompida para proteger os dados. Consulte installer-close.log na pasta de dados do Mesh Analyzer. Código: %1
es.CloseFailed=No se pudo cerrar con seguridad la versión anterior. La instalación se detuvo para proteger los datos. Consulte installer-close.log en la carpeta de datos de Mesh Analyzer. Código: %1
de.CloseFailed=Die vorherige Version konnte nicht sicher beendet werden. Die Installation wurde zum Schutz der Daten abgebrochen. Siehe installer-close.log im Datenordner von Mesh Analyzer. Code: %1
fr.CloseFailed=La version précédente n’a pas pu être fermée en toute sécurité. L’installation a été interrompue pour protéger les données. Consultez installer-close.log dans le dossier de données de Mesh Analyzer. Code : %1
it.CloseFailed=Non è stato possibile chiudere in sicurezza la versione precedente. L’installazione è stata interrotta per proteggere i dati. Consulti installer-close.log nella cartella dati di Mesh Analyzer. Codice: %1
pl.CloseFailed=Nie udało się bezpiecznie zamknąć poprzedniej wersji. Instalację przerwano, aby chronić dane. Zobacz installer-close.log w folderze danych Mesh Analyzer. Kod: %1
tr.CloseFailed=Önceki sürüm güvenli biçimde kapatılamadı. Verileri korumak için kurulum durduruldu. Mesh Analyzer veri klasöründeki installer-close.log dosyasına bakın. Kod: %1

[Files]
Source: "..\dist\PT2VHF-Mesh-Analyzer.exe"; DestDir: "{app}"; Flags: ignoreversion
; Icon stored separately at a stable path, independent of onefile exe resource cache.
Source: "..\branding\mesh-analyzer.ico"; DestDir: "{app}\branding"; Flags: ignoreversion
Source: "..\windows\close_running_mesh.ps1"; Flags: dontcopy

[Icons]
Name: "{group}\PT2VHF Mesh Analyzer"; Filename: "{app}\PT2VHF-Mesh-Analyzer.exe"; IconFilename: "{app}\branding\mesh-analyzer.ico"; AppUserModelID: "PT2VHF.MeshAnalyzer"
Name: "{autodesktop}\PT2VHF Mesh Analyzer"; Filename: "{app}\PT2VHF-Mesh-Analyzer.exe"; IconFilename: "{app}\branding\mesh-analyzer.ico"; AppUserModelID: "PT2VHF.MeshAnalyzer"; Tasks: desktopicon
[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked
[Run]
Filename: "{app}\PT2VHF-Mesh-Analyzer.exe"; Description: "{cm:LaunchProgram,PT2VHF Mesh Analyzer}"; Flags: nowait postinstall skipifsilent
; #276: no OTA (/OTA) o proprio Setup reabre o programa, como usuario normal.
Filename: "{app}\PT2VHF-Mesh-Analyzer.exe"; Flags: nowait runasoriginaluser; Check: IsOta
[Code]
// #276: atualizacao automatica no padrao do PT2VHF SAT Tool v1.10.2.
function IsOta(): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), '/OTA') = 0 then
      Result := True;
end;

// Uma copia que sobrasse aberta seguraria o AppMutex; em /SILENT /SUPPRESSMSGBOXES o Inno responde
// Cancelar ao "programa em execucao" e aborta com codigo 1. Como o InitializeSetup roda ANTES da checagem
// do AppMutex, no OTA o Setup fecha as copias que ainda estiverem abertas.
const
  AppMutexName = 'PT2VHF_Mesh_Analyzer_Running';

function WaitAppClosed(Seconds: Integer): Boolean;
var
  I: Integer;
begin
  for I := 1 to Seconds * 2 do
  begin
    if not CheckForMutexes(AppMutexName) then
    begin
      Result := True;
      Exit;
    end;
    Sleep(500);
  end;
  Result := not CheckForMutexes(AppMutexName);
end;

// Somente processos do Mesh Analyzer (PT2VHF-Mesh-Analyzer*.exe), nunca o proprio Setup nem outros programas.
procedure CloseOtherCopies(Force: Boolean);
var
  Action: String;
  Code: Integer;
begin
  if Force then
    Action := 'Stop-Process -Id $_.Id -Force'
  else
    Action := '[void]$_.CloseMainWindow()';
  Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    '-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "Get-Process | Where-Object { ' +
    '$_.ProcessName -like ''PT2VHF-Mesh-Analyzer*'' -and $_.ProcessName -notlike ''*Setup*'' } | ' +
    'ForEach-Object { ' + Action + ' }"',
    '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

function InitializeSetup(): Boolean;
begin
  Result := True;
  if not IsOta then
    Exit;
  if not WaitAppClosed(15) then
  begin
    Log('OTA: ainda ha copias do programa abertas; pedindo para fecharem');
    CloseOtherCopies(False);
    if not WaitAppClosed(20) then
    begin
      Log('OTA: encerrando as copias que nao fecharam');
      CloseOtherCopies(True);
      WaitAppClosed(10);
    end;
  end;
end;

{ The Restart Manager cannot reliably stop both PyInstaller one-file
  bootloader and its GUI child. Explicitly close only same-user instances
  whose full executable path equals this installation target. }
procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
  ScriptName, TargetName, Params: String;
begin
  if CurStep <> ssInstall then
    Exit;
  ExtractTemporaryFile('close_running_mesh.ps1');
  ScriptName := ExpandConstant('{tmp}\close_running_mesh.ps1');
  TargetName := ExpandConstant('{app}\PT2VHF-Mesh-Analyzer.exe');
  Params := '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' +
    ScriptName + '" -TargetExe "' + TargetName + '"';
  Log('Preparing to stop existing Mesh Analyzer process for: ' + TargetName);
  if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
     Params, '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
  begin
    MsgBox(CustomMessage('CloseCheckFailed'), mbError, MB_OK);
    Abort;
  end;
  if ResultCode <> 0 then
  begin
    MsgBox(FmtMessage(CustomMessage('CloseFailed'), [IntToStr(ResultCode)]), mbError, MB_OK);
    Abort;
  end;
end;

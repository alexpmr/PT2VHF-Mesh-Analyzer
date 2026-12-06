#define AppName "PT2VHF Mesh Analyzer"
#define AppVersion "0.7.6"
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
; #1: instalador no idioma da interface do Windows, sem perguntar; sem tradução, o primeiro (inglês).
ShowLanguageDialog=no
LanguageDetectionMethod=uilanguage

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "german"; MessagesFile: "compiler:Languages\German.isl"
Name: "french"; MessagesFile: "compiler:Languages\French.isl"
Name: "italian"; MessagesFile: "compiler:Languages\Italian.isl"
Name: "polish"; MessagesFile: "compiler:Languages\Polish.isl"
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"

[CustomMessages]
english.DesktopIcon=Create a desktop shortcut
brazilianportuguese.DesktopIcon=Criar atalho na área de trabalho
spanish.DesktopIcon=Crear un acceso directo en el escritorio
german.DesktopIcon=Verknüpfung auf dem Desktop erstellen
french.DesktopIcon=Créer un raccourci sur le bureau
italian.DesktopIcon=Crea un collegamento sul desktop
polish.DesktopIcon=Utwórz skrót na pulpicie
turkish.DesktopIcon=Masaüstü kısayolu oluştur
english.OpenApp=Open PT2VHF Mesh Analyzer
brazilianportuguese.OpenApp=Abrir PT2VHF Mesh Analyzer
spanish.OpenApp=Abrir PT2VHF Mesh Analyzer
german.OpenApp=PT2VHF Mesh Analyzer öffnen
french.OpenApp=Ouvrir PT2VHF Mesh Analyzer
italian.OpenApp=Apri PT2VHF Mesh Analyzer
polish.OpenApp=Otwórz PT2VHF Mesh Analyzer
turkish.OpenApp=PT2VHF Mesh Analyzer uygulamasını aç
english.CloseCheckFailed=Could not check for a running copy of the previous version. Setup will not continue.
brazilianportuguese.CloseCheckFailed=Falha ao executar a verificação de processos antigos. A instalação não continuará.
spanish.CloseCheckFailed=No se pudo comprobar si la versión anterior está en ejecución. La instalación no continuará.
german.CloseCheckFailed=Laufende Instanzen der vorherigen Version konnten nicht geprüft werden. Die Installation wird nicht fortgesetzt.
french.CloseCheckFailed=Impossible de vérifier si l’ancienne version est en cours d’exécution. L’installation ne continuera pas.
italian.CloseCheckFailed=Impossibile verificare se la versione precedente è in esecuzione. L’installazione non proseguirà.
polish.CloseCheckFailed=Nie udało się sprawdzić, czy poprzednia wersja jest uruchomiona. Instalacja nie będzie kontynuowana.
turkish.CloseCheckFailed=Önceki sürümün çalışıp çalışmadığı denetlenemedi. Kurulum devam etmeyecek.
english.CloseFailed=The previous version could not be closed safely. Setup was stopped to protect your data. See installer-close.log in the Mesh Analyzer data folder. Code: %1
brazilianportuguese.CloseFailed=Não foi possível encerrar com segurança a versão anterior. A instalação foi interrompida para proteger os dados. Consulte installer-close.log na pasta de dados do Mesh Analyzer. Código: %1
spanish.CloseFailed=No se pudo cerrar con seguridad la versión anterior. La instalación se detuvo para proteger los datos. Consulte installer-close.log en la carpeta de datos de Mesh Analyzer. Código: %1
german.CloseFailed=Die vorherige Version konnte nicht sicher beendet werden. Die Installation wurde angehalten, um Ihre Daten zu schützen. Siehe installer-close.log im Datenordner von Mesh Analyzer. Code: %1
french.CloseFailed=Impossible de fermer l’ancienne version en toute sécurité. L’installation a été arrêtée pour protéger vos données. Consultez installer-close.log dans le dossier de données de Mesh Analyzer. Code : %1
italian.CloseFailed=Impossibile chiudere in sicurezza la versione precedente. L’installazione è stata interrotta per proteggere i dati. Vedi installer-close.log nella cartella dati di Mesh Analyzer. Codice: %1
polish.CloseFailed=Nie udało się bezpiecznie zamknąć poprzedniej wersji. Instalację przerwano, aby chronić dane. Zobacz installer-close.log w folderze danych Mesh Analyzer. Kod: %1
turkish.CloseFailed=Önceki sürüm güvenli şekilde kapatılamadı. Verilerinizi korumak için kurulum durduruldu. Mesh Analyzer veri klasöründeki installer-close.log dosyasına bakın. Kod: %1

[Files]
Source: "..\dist\PT2VHF-Mesh-Analyzer.exe"; DestDir: "{app}"; Flags: ignoreversion
; Icon stored separately at a stable path, independent of onefile exe resource cache.
Source: "..\branding\mesh-analyzer.ico"; DestDir: "{app}\branding"; Flags: ignoreversion
Source: "..\windows\close_running_mesh.ps1"; Flags: dontcopy

[Icons]
Name: "{group}\PT2VHF Mesh Analyzer"; Filename: "{app}\PT2VHF-Mesh-Analyzer.exe"; IconFilename: "{app}\branding\mesh-analyzer.ico"; AppUserModelID: "PT2VHF.MeshAnalyzer"
Name: "{autodesktop}\PT2VHF Mesh Analyzer"; Filename: "{app}\PT2VHF-Mesh-Analyzer.exe"; IconFilename: "{app}\branding\mesh-analyzer.ico"; AppUserModelID: "PT2VHF.MeshAnalyzer"; Tasks: desktopicon
[Tasks]
Name: desktopicon; Description: "{cm:DesktopIcon}"; Flags: unchecked
[Run]
Filename: "{app}\PT2VHF-Mesh-Analyzer.exe"; Description: "{cm:OpenApp}"; Flags: nowait postinstall skipifsilent
[Code]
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

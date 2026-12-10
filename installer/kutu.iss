; Kutu's installer (Inno Setup 6). build_exe.bat runs it; by hand:
;   ISCC /DAppVersion=1.0.0 installer\kutu.iss
;
; - Installs for the current user only: no admin prompt (%LOCALAPPDATA%\Programs\Kutu).
; - As few clicks as possible: Responsible use ("I accept"), one page (desktop shortcut, ticked), the progress bar,
;   Finish (Launch Kutu, ticked). Silent updates from inside Kutu skip all pages.
; - Uninstalling removes everything Kutu made: the app, its helpers, history, logs and settings.
;   Only the videos/music people downloaded stay (Downloads\Kutu by default): those are theirs.
; - Kutu's own updater runs this with /SILENT /SUPPRESSMSGBOXES /NORESTART /UPDATE: a progress window only,
;   waits for Kutu to close, installs, starts Kutu again.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
; Never change AppId: Windows uses it to recognise an existing Kutu (updates, uninstall entry)
AppId={{5C80F45D-18EE-433F-9815-93ECAFFC7809}
AppName=Kutu
AppVersion={#AppVersion}
AppVerName=Kutu {#AppVersion}
AppPublisher=Kutu contributors
AppPublisherURL=https://mmt-software.github.io/kutu/
AppSupportURL=https://github.com/MMT-Software/kutu/issues
AppUpdatesURL=https://github.com/MMT-Software/kutu/releases
VersionInfoVersion={#AppVersion}
PrivilegesRequired=lowest
DefaultDirName={autopf}\Kutu
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableWelcomePage=yes
DisableReadyPage=yes
UsePreviousTasks=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
SetupIconFile=..\assets\kutu.ico
UninstallDisplayIcon={app}\Kutu.exe
UninstallDisplayName=Kutu
OutputDir=..\dist
OutputBaseFilename=Kutu-Setup
Compression=lzma2/max
SolidCompression=yes
ShowLanguageDialog=auto
; two installers at once (a double double-click) would fight over the same files
SetupMutex=KutuSetupMutex

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"; LicenseFile: "responsible_use_en.txt"
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"; LicenseFile: "responsible_use_tr.txt"
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"; LicenseFile: "responsible_use_es.txt"
Name: "portuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"; LicenseFile: "responsible_use_pt.txt"
Name: "french"; MessagesFile: "compiler:Languages\French.isl"; LicenseFile: "responsible_use_fr.txt"
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"; LicenseFile: "responsible_use_ru.txt"

[Messages]
; the license page is our Responsible use page
english.WizardLicense=Responsible use
english.LicenseLabel=Please read this before installing Kutu.
english.LicenseLabel3=You need to accept this to install Kutu.
turkish.WizardLicense=Sorumlu kullanım
turkish.LicenseLabel=Kutu'yu kurmadan önce lütfen bunu oku.
turkish.LicenseLabel3=Kutu'yu kurmak için bunu kabul etmen gerekiyor.
spanish.WizardLicense=Uso responsable
spanish.LicenseLabel=Lee esto antes de instalar Kutu.
spanish.LicenseLabel3=Tienes que aceptarlo para instalar Kutu.
portuguese.WizardLicense=Uso responsável
portuguese.LicenseLabel=Leia isto antes de instalar o Kutu.
portuguese.LicenseLabel3=Você precisa aceitar para instalar o Kutu.
french.WizardLicense=Utilisation responsable
french.LicenseLabel=Lisez ceci avant d'installer Kutu.
french.LicenseLabel3=Vous devez l'accepter pour installer Kutu.
russian.WizardLicense=Ответственное использование
russian.LicenseLabel=Прочитайте это перед установкой Kutu.
russian.LicenseLabel3=Чтобы установить Kutu, нужно это принять.
; the uninstall question says plainly that people's own files stay
english.ConfirmUninstall=Remove %1 with its helpers, history and settings?%n%nThe files you downloaded or converted stay where they are.
turkish.ConfirmUninstall=%1, yardımcı araçları, geçmişi ve ayarlarıyla birlikte kaldırılsın mı?%n%nİndirdiğin ya da dönüştürdüğün dosyalar olduğu yerde kalır.
spanish.ConfirmUninstall=¿Quitar %1 junto con sus herramientas, su historial y sus ajustes?%n%nLos archivos que descargaste o convertiste se quedan donde están.
portuguese.ConfirmUninstall=Remover o %1 com as ferramentas, o histórico e as configurações dele?%n%nOs arquivos que você baixou ou converteu continuam onde estão.
french.ConfirmUninstall=Supprimer %1 avec ses outils, son historique et ses paramètres ?%n%nLes fichiers que vous avez téléchargés ou convertis restent là où ils sont.
russian.ConfirmUninstall=Удалить %1 вместе со вспомогательными программами, историей и настройками?%n%nСкачанные и сконвертированные файлы останутся на месте.

[CustomMessages]
english.KutuOpen=Kutu is open. Quit it first (tray icon, right-click, Quit Kutu), then click OK.
turkish.KutuOpen=Kutu açık. Önce kapat (bildirim alanındaki simge, sağ tık, Kutu'dan çık), sonra Tamam'a tıkla.
spanish.KutuOpen=Kutu está abierto. Ciérralo primero (icono de la bandeja, clic derecho, Salir de Kutu) y luego haz clic en Aceptar.
portuguese.KutuOpen=O Kutu está aberto. Feche-o primeiro (ícone da bandeja, botão direito, Sair do Kutu) e clique em OK.
french.KutuOpen=Kutu est ouvert. Quittez-le d'abord (icône de la zone de notification, clic droit, Quitter Kutu), puis cliquez sur OK.
russian.KutuOpen=Kutu открыт. Сначала закройте его (значок в трее, правая кнопка, Выйти из Kutu), затем нажмите OK.
english.SameVersion=Kutu %1 is already installed.%n%nClick OK to install it again (your settings and history stay), or Cancel to leave it as it is.
turkish.SameVersion=Kutu %1 zaten kurulu.%n%nYeniden kurmak için Tamam'a tıkla (ayarların ve geçmişin kalır), olduğu gibi bırakmak için İptal'e.
spanish.SameVersion=Kutu %1 ya está instalado.%n%nHaz clic en Aceptar para instalarlo de nuevo (tus ajustes e historial se conservan) o en Cancelar para dejarlo como está.
portuguese.SameVersion=O Kutu %1 já está instalado.%n%nClique em OK para instalar de novo (suas configurações e histórico continuam) ou em Cancelar para deixar como está.
french.SameVersion=Kutu %1 est déjà installé.%n%nCliquez sur OK pour le réinstaller (vos paramètres et votre historique sont conservés) ou sur Annuler pour le laisser tel quel.
russian.SameVersion=Kutu %1 уже установлен.%n%nНажмите OK, чтобы установить его заново (настройки и история сохранятся), или «Отмена», чтобы оставить как есть.
english.NewerVersion=A newer Kutu (%1) is already installed.%n%nThis installer would replace it with the older %2. Click Cancel to keep %1.
turkish.NewerVersion=Daha yeni bir Kutu (%1) zaten kurulu.%n%nBu kurulum onu eski %2 sürümüyle değiştirir. %1 sürümünü tutmak için İptal'e tıkla.
spanish.NewerVersion=Ya hay instalado un Kutu más nuevo (%1).%n%nEste instalador lo reemplazaría por la versión anterior %2. Haz clic en Cancelar para quedarte con %1.
portuguese.NewerVersion=Um Kutu mais novo (%1) já está instalado.%n%nEste instalador o substituiria pela versão anterior %2. Clique em Cancelar para manter a %1.
french.NewerVersion=Une version plus récente de Kutu (%1) est déjà installée.%n%nCet installateur la remplacerait par l'ancienne version %2. Cliquez sur Annuler pour garder %1.
russian.NewerVersion=Уже установлена более новая версия Kutu (%1).%n%nЭтот установщик заменит её старой версией %2. Нажмите «Отмена», чтобы оставить %1.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; each version replaces the previous one's files completely (nothing stale left behind)
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\Kutu\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; AppUserModelID must match the one Kutu gives itself (ui.run), or a pinned taskbar icon and the open window
; show up as two separate icons. Kutu's own updates don't bring back a desktop shortcut someone deleted.
Name: "{autoprograms}\Kutu"; Filename: "{app}\Kutu.exe"; AppUserModelID: "Kutu.MediaToolbox"
Name: "{autodesktop}\Kutu"; Filename: "{app}\Kutu.exe"; AppUserModelID: "Kutu.MediaToolbox"; Tasks: desktopicon; Check: not IsUpdate

[Registry]
; Kutu's settings live here; created empty so the uninstaller knows to remove it
Root: HKCU; Subkey: "Software\Kutu"; Flags: uninsdeletekey

[Run]
Filename: "{app}\Kutu.exe"; Description: "{cm:LaunchProgram,Kutu}"; Flags: nowait postinstall skipifsilent
; after an update from inside Kutu, Kutu comes back by itself
Filename: "{app}\Kutu.exe"; Flags: nowait; Check: IsUpdate

[UninstallDelete]
; everything Kutu created at runtime: helpers (yt-dlp, FFmpeg, Deno), history, thumbnails, logs, temp work
Type: filesandordirs; Name: "{localappdata}\Kutu"
; never the whole {app}: with /DIR or "winget install --location" it can be any folder (C:\Tools...), and
; everything else in it would go too. The files Setup installed are removed anyway, then {app} if it's empty.
Type: filesandordirs; Name: "{app}\_internal"

[Code]
function IsUpdate(): Boolean;
var
  i: Integer;
begin
  Result := False;
  for i := 1 to ParamCount do
    if CompareText(ParamStr(i), '/UPDATE') = 0 then
      Result := True;
end;

{ Kutu holds this mutex while it runs. An update waits for Kutu to finish closing; otherwise ask. }
function KutuClosed(): Boolean;
var
  waited: Integer;
begin
  waited := 0;
  while CheckForMutexes('KutuAppMutex') do
  begin
    if IsUpdate() and (waited < 30000) then
    begin
      Sleep(250);
      waited := waited + 250;
    end
    else if SuppressibleMsgBox(CustomMessage('KutuOpen'), mbInformation, MB_OKCANCEL, IDCANCEL) = IDCANCEL then
    begin
      Result := False;
      exit;
    end;
  end;
  Result := True;
end;

{ The version an earlier install recorded, '' if there's none. }
function InstalledVersion(): String;
var
  key: String;
begin
  key := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{5C80F45D-18EE-433F-9815-93ECAFFC7809}_is1';
  Result := '';
  if not RegQueryStringValue(HKCU, key, 'DisplayVersion', Result) then
    RegQueryStringValue(HKLM, key, 'DisplayVersion', Result);
end;

{ Installing the same version again, or an older one over a newer one, asks first.
  An older version is a normal update and just goes ahead. Kutu's own updater never asks. }
function VersionOK(): Boolean;
var
  installed: String;
  a, b: Int64;
begin
  Result := True;
  if IsUpdate() then
    exit;
  installed := InstalledVersion();
  if (installed = '') or not StrToVersion(installed, a) or not StrToVersion('{#AppVersion}', b) then
    exit;
  if ComparePackedVersion(a, b) = 0 then
    Result := SuppressibleMsgBox(FmtMessage(CustomMessage('SameVersion'), [installed]),
                                 mbConfirmation, MB_OKCANCEL, IDOK) = IDOK
  else if ComparePackedVersion(a, b) > 0 then
    Result := SuppressibleMsgBox(FmtMessage(CustomMessage('NewerVersion'), [installed, '{#AppVersion}']),
                                 mbError, MB_OKCANCEL or MB_DEFBUTTON2, IDCANCEL) = IDOK;
end;

function InitializeSetup(): Boolean;
begin
  Result := VersionOK() and KutuClosed();
end;

function InitializeUninstall(): Boolean;
begin
  Result := KutuClosed();
end;

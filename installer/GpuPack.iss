; ============================================================================
;  PAKET GPU NVIDIA (opsional) untuk Cyber Forensic Evidence Search
;  Karya Alfin Aqila Muzaki - https://github.com/AlfinAqilaMuzaki/forensic_evidence_search
;
;  Berisi library CUDA (cuBLAS + cuDNN) agar transkrip suara/video memakai GPU NVIDIA
;  di komputer yang TIDAK memiliki CUDA Toolkit. Dipasang ke subfolder "gpu" di folder
;  aplikasi utama (lokasi dibaca otomatis dari instalasi aplikasi).
;  Dibangun oleh build_installer.bat dari folder gpu_runtime\ (lihat README).
; ============================================================================

#define AppName      "Cyber Forensic Evidence Search - Paket GPU NVIDIA"
#define MainAppName  "Cyber Forensic Evidence Search"
#define MainAppId    "{B6C1E7A4-5F2D-4C8E-9A3B-2E7F1D4C6A90}"
#define AppVersion   "2.5.1"
#define AppPublisher "Alfin Aqila Muzaki"
#define AppURL       "https://github.com/AlfinAqilaMuzaki/forensic_evidence_search"

[Setup]
AppId={{3C9D7E21-8A4B-4F6E-B1D2-7E5A9C0F4B13}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DefaultDirName={code:MainAppDir}
DisableDirPage=auto
DirExistsWarning=no
AppendDefaultDirName=no
DisableProgramGroupPage=yes
CreateUninstallRegKey=yes
UninstallDisplayName={#AppName}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
SetupIconFile=..\assets\app.ico
OutputDir=..\installer_output
OutputBaseFilename=CyberForensicEvidenceSearch-GPU-Pack-v{#AppVersion}
Compression=lzma2/fast
SolidCompression=no
DiskSpanning=yes
DiskSliceSize=1990000000

[Languages]
Name: "id"; MessagesFile: "compiler:Default.isl"

[Messages]
WelcomeLabel1=Paket GPU NVIDIA
WelcomeLabel2=Paket ini membuat transkrip suara & video di [name] memakai GPU NVIDIA (jauh lebih cepat).%n%nHanya untuk komputer dengan kartu grafis NVIDIA. Pasang aplikasi utama terlebih dahulu.%n%nKlik Lanjut untuk meneruskan.
SelectDirLabel3=Paket akan dipasang ke folder aplikasi utama di bawah ini (subfolder "gpu").
ButtonNext=&Lanjut >
ButtonBack=< &Kembali
ButtonInstall=&Pasang
ButtonFinish=&Selesai
ButtonCancel=Batal
FinishedHeadingLabel=Paket GPU terpasang
FinishedLabel=Buka (atau tutup lalu buka lagi) aplikasi. Di modul Ekstraksi, baris MESIN akan menunjukkan "Transkrip: CUDA".
SelectDiskLabel2=File %2 tidak ditemukan. Pastikan semua file paket GPU (.exe dan .bin) berada di folder yang sama, lalu klik OK.

[Files]
Source: "..\gpu_runtime\*.dll"; DestDir: "{app}\gpu"; Flags: ignoreversion

[Code]
// Ada GPU NVIDIA? (driver NVIDIA memasang nvidia-smi.exe; cadangan: cek kelas adapter display di registry)
function HasNvidiaGpu(): Boolean;
var
  I: Integer;
  Key, Prov, Desc: String;
begin
  Result := FileExists(ExpandConstant('{sys}\nvidia-smi.exe'));
  if Result then Exit;
  for I := 0 to 15 do
  begin
    Key := Format('SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}\%.4d', [I]);
    Prov := ''; Desc := '';
    RegQueryStringValue(HKLM, Key, 'ProviderName', Prov);
    RegQueryStringValue(HKLM, Key, 'DriverDesc', Desc);
    if (Pos('NVIDIA', Uppercase(Prov)) > 0) or (Pos('NVIDIA', Uppercase(Desc)) > 0) then
    begin
      Result := True;
      Exit;
    end;
  end;
end;

function InitializeSetup(): Boolean;
begin
  Result := True;
  if not HasNvidiaGpu() then
    Result := MsgBox('GPU NVIDIA tidak terdeteksi di komputer ini.' + #13#10#13#10 +
      'Paket GPU hanya berguna untuk kartu grafis NVIDIA. Tanpa NVIDIA (mis. Intel/AMD atau tanpa GPU), ' +
      'aplikasi tetap berjalan lengkap memakai CPU dan paket ini TIDAK diperlukan.' + #13#10#13#10 +
      'Tetap pasang Paket GPU?', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
end;

function MainAppDir(Param: String): String;
var
  Loc: String;
begin
  Result := ExpandConstant('{autopf}\{#MainAppName}');
  if RegQueryStringValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{#MainAppId}_is1',
                         'InstallLocation', Loc) then
    Result := RemoveBackslashUnlessRoot(Loc)
  else if RegQueryStringValue(HKLM, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{#MainAppId}_is1',
                              'InstallLocation', Loc) then
    Result := RemoveBackslashUnlessRoot(Loc);
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = wpSelectDir) and not FileExists(AddBackslash(WizardDirValue) + 'ForensicEvidenceSearch.exe') then
  begin
    MsgBox('Aplikasi utama tidak ditemukan di folder ini. Pasang Cyber Forensic Evidence Search dulu, '
           + 'atau pilih folder tempat ForensicEvidenceSearch.exe berada.', mbError, MB_OK);
    Result := False;
  end;
end;

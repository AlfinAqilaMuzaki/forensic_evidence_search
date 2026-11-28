@echo off
REM ============================================================================
REM  Membuat installer Setup.exe dari hasil build_exe.bat.
REM  Butuh Inno Setup 6 (gratis): winget install JRSoftware.InnoSetup
REM  Hasil: installer_output\CyberForensicEvidenceSearch-Setup-v*.exe + *.bin
REM  Opsi: set NOPAUSE=1 agar tidak berhenti di akhir.
REM ============================================================================
setlocal
cd /d %~dp0

if not exist "dist\ForensicEvidenceSearch\ForensicEvidenceSearch.exe" (
    echo [GAGAL] Jalankan build_exe.bat terlebih dahulu.
    goto :akhir
)

set "ISCC="
for %%P in ("D:\Tools\InnoSetup6\ISCC.exe" "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe" "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe") do (
    if exist "%%~P" set "ISCC=%%~P"
)
if not defined ISCC (
    for /f "delims=" %%P in ('where ISCC 2^>nul') do set "ISCC=%%P"
)
if not defined ISCC (
    echo [GAGAL] Inno Setup 6 tidak ditemukan. Install: winget install JRSoftware.InnoSetup
    goto :akhir
)

echo === Membuat installer dengan %ISCC% (bisa 10-30 menit) ===
if exist "installer_output" rmdir /s /q "installer_output"
"%ISCC%" "installer\ForensicEvidenceSearch.iss"
if errorlevel 1 (
    echo [GAGAL] Pembuatan installer gagal.
    goto :akhir
)

echo === Paket GPU NVIDIA (opsional) ===
REM DLL CUDA diambil dari CUDA Toolkit di komputer developer (cuBLAS + cuDNN untuk Whisper/CTranslate2)
if not exist "gpu_runtime\cublas64_12.dll" (
    if defined CUDA_PATH if exist "%CUDA_PATH%\bin\cublas64_12.dll" (
        mkdir "gpu_runtime" 2>nul
        for %%D in (cublas64_12 cublasLt64_12 cudnn_ops64_9 cudnn_cnn64_9 cudnn_graph64_9 cudnn_heuristic64_9 cudnn_engines_precompiled64_9 cudnn_engines_runtime_compiled64_9) do (
            if exist "%CUDA_PATH%\bin\%%D.dll" copy /y "%CUDA_PATH%\bin\%%D.dll" "gpu_runtime\" >nul
        )
    )
)
if exist "gpu_runtime\cublas64_12.dll" (
    "%ISCC%" "installer\GpuPack.iss"
    if errorlevel 1 echo [PERINGATAN] Paket GPU gagal dibuat - installer utama tetap valid.
) else (
    echo CUDA Toolkit tidak ditemukan - Paket GPU dilewati ^(installer utama tetap lengkap^).
)
echo.
echo === SELESAI ===
dir /b installer_output
echo Upload SEMUA file di installer_output ke GitHub Releases.

:akhir
if not "%NOPAUSE%"=="1" pause

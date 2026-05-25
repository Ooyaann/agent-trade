@echo off
REM AegisCent v1.3 — Startup with MT5 Health Check
REM Target: Windows Server 2019/2022, 2 vCPU, 4GB RAM
REM Usage: startup.bat [INSTANCE_NAME] [MT5_PATH] (e.g. startup.bat AegisCent_Real "C:\MT5_Real\terminal64.exe")

SET INSTANCE_NAME=%1
SET MT5_PATH=%2
IF "%INSTANCE_NAME%"=="" SET INSTANCE_NAME=AegisCent
IF "%MT5_PATH%"=="" SET MT5_PATH="C:\Program Files\MetaTrader 5\terminal64.exe"

echo [%date% %time%] [STARTUP] Menunggu 60 detik agar jaringan siap...
timeout /t 60 /nobreak

REM Membuka MT5 dengan mode /portable agar memiliki direktori data terisolasi (anti-tabrakan multi-instance)
echo [%date% %time%] [STARTUP] Membuka terminal MT5 dengan switch /portable...
start "" %MT5_PATH% /portable
echo [%date% %time%] [STARTUP] Menunggu 10 menit agar sinkronisasi data historis MT5 selesai...
timeout /t 600 /nobreak

:CHECK_MT5
tasklist /FI "IMAGENAME eq terminal64.exe" | find /I "terminal64.exe" >nul
if errorlevel 1 (
    echo [%date% %time%] [STARTUP] MT5 belum siap. Ulangi pengecekan dalam 30 detik...
    timeout /t 30 /nobreak
    goto CHECK_MT5
)

echo [%date% %time%] [STARTUP] MT5 OK. Memulai Agen %INSTANCE_NAME%...
cd /d "%~dp0"
call venv\Scripts\activate.bat
REM [E2/H14] Judul jendela CMD & argument target sinkron dengan watchdog.bat spesifik instance
start "%INSTANCE_NAME%" cmd /c "title %INSTANCE_NAME% && python main.py --instance %INSTANCE_NAME% >> logs\startup_%INSTANCE_NAME%.log 2>&1"
echo [%date% %time%] [STARTUP] Agen %INSTANCE_NAME% berhasil dipicu.

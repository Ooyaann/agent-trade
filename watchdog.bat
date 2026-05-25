@echo off
REM AegisCent Watchdog v3.7 — Production-Ready dengan MT5 Recovery Guard
REM Usage: watchdog.bat [INSTANCE_NAME] [MT5_PATH] (e.g. watchdog.bat AegisCent_Real "C:\MT5_Real\terminal64.exe")

SET INSTANCE_NAME=%1
SET MT5_PATH=%2
IF "%INSTANCE_NAME%"=="" SET INSTANCE_NAME=AegisCent
IF "%MT5_PATH%"=="" SET MT5_PATH="C:\Program Files\MetaTrader 5\terminal64.exe"

echo [WATCHDOG] Monitoring %INSTANCE_NAME% heartbeat — interval 5 menit

:WATCHDOG
cd /d "%~dp0"

REM [E5/H14] COLD START GUARD: Jika heartbeat instance belum pernah terbentuk, jangan trigger restart
if not exist "logs\heartbeat_%INSTANCE_NAME%.txt" (
    echo [%date% %time%] [WATCHDOG] Heartbeat %INSTANCE_NAME% belum terbentuk, menunggu inisialisasi...
    timeout /t 300 /nobreak
    goto WATCHDOG
)

REM [H14] Verifikasi staleness file heartbeat spesifik instance (>10 menit = unresponsive)
venv\Scripts\python.exe -c "import os,time,sys;path='logs/heartbeat_'+sys.argv[1]+'.txt';exit(0 if os.path.exists(path) and (time.time()-os.path.getmtime(path))<600 else 1)" "%INSTANCE_NAME%" 2>nul
if errorlevel 1 (
    echo [%date% %time%] [WATCHDOG] Agent %INSTANCE_NAME% unresponsive. Memulai prosedur pemulihan...
    
    REM 1. [H14] Bunuh sisa proses Python pada instance ini
    taskkill /F /IM python.exe /FI "WINDOWTITLE eq *%INSTANCE_NAME%*" 2>nul
    timeout /t 5 /nobreak
    
    REM 2. [H17 RECOVERY GUARD] Deteksi path terminal menggunakan PowerShell (Lebih aman dari depresiasi WMIC)
    SET CLEAN_MT5_PATH=%MT5_PATH:"=%
    powershell -Command "$p = Get-Process terminal64 -ErrorAction SilentlyContinue; if ($p -and ($p.Path -like '*%CLEAN_MT5_PATH:\=\\%*')) { exit 0 } else { exit 1 }"
    if errorlevel 1 (
        echo [%date% %time%] [WATCHDOG] Terminal MT5 untuk %INSTANCE_NAME% terdeteksi mati! Membuka ulang...
        start "" %MT5_PATH% /portable
        timeout /t 60 /nobreak
    )
    
    REM 3. Jalankan kembali Agent Python
    call venv\Scripts\activate.bat
    REM [E4/H14] cmd /c wrapper agar log redirection bekerja dengan log unik
    start "%INSTANCE_NAME%" cmd /c "title %INSTANCE_NAME% && python main.py --instance %INSTANCE_NAME% >> logs\startup_%INSTANCE_NAME%.log 2>&1"
)
timeout /t 300 /nobreak
goto WATCHDOG

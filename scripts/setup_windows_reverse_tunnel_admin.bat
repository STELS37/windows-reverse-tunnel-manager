@echo off
setlocal EnableExtensions EnableDelayedExpansion

set "SCRIPT_DIR=%~dp0"
set "SELF_BAT=%~f0"
set "PS1_PATH=%SCRIPT_DIR%setup_windows_reverse_tunnel.ps1"

if not defined RTM_SERVER_HOST set "RTM_SERVER_HOST=46.225.218.192"
if not defined RTM_SERVER_USER set "RTM_SERVER_USER=root"
if not defined RTM_REMOTE_PORT set "RTM_REMOTE_PORT=2224"
if not defined RTM_REMOTE_BIND_ADDRESS set "RTM_REMOTE_BIND_ADDRESS=127.0.0.1"
if not defined RTM_LOCAL_PORT set "RTM_LOCAL_PORT=22"
if not defined RTM_TUNNEL_ALIAS set "RTM_TUNNEL_ALIAS="
if not defined RTM_SERVER_BACK_ALIAS set "RTM_SERVER_BACK_ALIAS="
if not defined RTM_TUNNEL_KEY_PATH set "RTM_TUNNEL_KEY_PATH="
if not defined RTM_LOG_PATH set "RTM_LOG_PATH=%TEMP%\setup_windows_reverse_tunnel.log"
if not defined RTM_BOOTSTRAP_ID_FILE set "RTM_BOOTSTRAP_ID_FILE="
if not defined RTM_SKIP_SERVER_BOOTSTRAP set "RTM_SKIP_SERVER_BOOTSTRAP=0"
if not defined RTM_SKIP_AUTO_START set "RTM_SKIP_AUTO_START=0"
if not defined RTM_FORCE_RESTART_TUNNEL set "RTM_FORCE_RESTART_TUNNEL=0"

if not exist "%PS1_PATH%" (
    echo ERROR: PowerShell script not found: "%PS1_PATH%"
    exit /b 1
)

if not defined RTM_BOOTSTRAP_ID_FILE (
    for %%I in ("%USERPROFILE%\.ssh\id_rsa_oc_ivan" "%USERPROFILE%\.ssh\id_ed25519" "%USERPROFILE%\.ssh\id_rsa") do (
        if not defined RTM_BOOTSTRAP_ID_FILE if exist "%%~fI" set "RTM_BOOTSTRAP_ID_FILE=%%~fI"
    )
)

if /I "%~1"=="--help" goto help
if /I "%~1"=="--dry-run" goto dryrun
if /I "%~1"=="__elevated" goto elevated

if not defined RTM_BOOTSTRAP_ID_FILE (
    echo WARN: bootstrap key not found. The script will try password login to %RTM_SERVER_USER%@%RTM_SERVER_HOST%.
)

fltmc >nul 2>&1
if "%ERRORLEVEL%"=="0" (
    goto elevated
) else (
    echo Requesting administrator privileges...
    powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -Verb RunAs -FilePath $env:SELF_BAT -ArgumentList '__elevated' -WorkingDirectory $env:SCRIPT_DIR -Wait"
)
set "RC=%ERRORLEVEL%"

if not "%RC%"=="0" (
    echo.
    echo Tunnel setup finished with error code %RC%.
    echo Check log: "%RTM_LOG_PATH%"
)
exit /b %RC%

:elevated
echo Running in current elevated window...
set "PS_ARGS=-ServerHost ""%RTM_SERVER_HOST%"" -ServerUser ""%RTM_SERVER_USER%"" -RemotePort %RTM_REMOTE_PORT% -RemoteBindAddress ""%RTM_REMOTE_BIND_ADDRESS%"" -LocalPort %RTM_LOCAL_PORT% -LogPath ""%RTM_LOG_PATH%"""
if defined RTM_TUNNEL_ALIAS set "PS_ARGS=!PS_ARGS! -TunnelAlias ""%RTM_TUNNEL_ALIAS%"""
if defined RTM_SERVER_BACK_ALIAS set "PS_ARGS=!PS_ARGS! -ServerBackAlias ""%RTM_SERVER_BACK_ALIAS%"""
if defined RTM_TUNNEL_KEY_PATH set "PS_ARGS=!PS_ARGS! -TunnelKeyPath ""%RTM_TUNNEL_KEY_PATH%"""
if defined RTM_BOOTSTRAP_ID_FILE set "PS_ARGS=!PS_ARGS! -BootstrapIdentityFile ""%RTM_BOOTSTRAP_ID_FILE%"""
if /I "%RTM_SKIP_SERVER_BOOTSTRAP%"=="1" set "PS_ARGS=!PS_ARGS! -SkipServerBootstrap"
if /I "%RTM_SKIP_AUTO_START%"=="1" set "PS_ARGS=!PS_ARGS! -SkipAutoStart"
if /I "%RTM_FORCE_RESTART_TUNNEL%"=="1" set "PS_ARGS=!PS_ARGS! -ForceRestartTunnel"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%PS1_PATH%" !PS_ARGS!
set "RC=%ERRORLEVEL%"

if not "%RC%"=="0" (
    echo.
    echo Tunnel setup finished with error code %RC%.
    echo Check log: "%RTM_LOG_PATH%"
)
exit /b %RC%

:dryrun
echo Script: "%PS1_PATH%"
echo Host: %RTM_SERVER_HOST%
echo User: %RTM_SERVER_USER%
echo Remote port: %RTM_REMOTE_PORT%
echo Local port: %RTM_LOCAL_PORT%
echo Log: "%RTM_LOG_PATH%"
if defined RTM_BOOTSTRAP_ID_FILE (
    echo Bootstrap key: "%RTM_BOOTSTRAP_ID_FILE%"
) else (
    echo Bootstrap key: NOT FOUND
)
exit /b 0

:help
echo Reverse Tunnel Manager BAT launcher
echo.
echo Optional environment variables:
echo   RTM_SERVER_HOST
echo   RTM_SERVER_USER
echo   RTM_REMOTE_PORT
echo   RTM_REMOTE_BIND_ADDRESS
echo   RTM_LOCAL_PORT
echo   RTM_TUNNEL_ALIAS
echo   RTM_SERVER_BACK_ALIAS
echo   RTM_TUNNEL_KEY_PATH
echo   RTM_LOG_PATH
echo   RTM_BOOTSTRAP_ID_FILE
echo   RTM_SKIP_SERVER_BOOTSTRAP=1
echo   RTM_SKIP_AUTO_START=1
echo   RTM_FORCE_RESTART_TUNNEL=1
echo.
echo Example:
echo   set RTM_SERVER_HOST=46.225.218.192
echo   set RTM_SERVER_USER=root
echo   set RTM_REMOTE_PORT=2224
echo   setup_windows_reverse_tunnel_admin.bat
exit /b 0

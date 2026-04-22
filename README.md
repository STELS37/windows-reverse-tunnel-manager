# Reverse Tunnel Manager

Windows-набор для автоматической настройки reverse SSH tunnel на сервер и обратного входа с сервера в Windows.

Что входит:

- `scripts/setup_windows_reverse_tunnel.ps1` — основной PowerShell-установщик
- `scripts/setup_windows_reverse_tunnel_admin.bat` — удобный BAT-запуск с UAC
- `app/main.py` — GUI-программа для настройки через интерфейс
- `build_exe.ps1` — прогон тестов и сборка `ReverseTunnelManager.exe`

Что умеет:

- проверяет доступность сервера по SSH
- включает `OpenSSH Client` и `OpenSSH Server` на Windows
- настраивает reverse tunnel
- создаёт обратный ключ на сервере для входа с сервера в Windows
- обновляет `authorized_keys` на Windows
- прописывает локальный SSH alias
- создаёт автозапуск tunnel-процесса
- экспортирует готовый пакет скриптов под выбранные параметры

## Быстрый старт

### Вариант 1. Через GUI

```powershell
python .\app\main.py
```

Или после сборки:

```powershell
.\release\ReverseTunnelManager.exe
```

### Вариант 2. Только скрипты

```cmd
set RTM_SERVER_HOST=46.225.218.192
set RTM_SERVER_USER=root
set RTM_REMOTE_PORT=2224
scripts\setup_windows_reverse_tunnel_admin.bat
```

## Сборка EXE

```powershell
pwsh .\build_exe.ps1
```

Скрипт:

- запускает `unittest`
- собирает `ReverseTunnelManager.exe` через `PyInstaller`
- делает `--self-test`
- складывает артефакты в `release\`

## Что будет после успеха

С сервера можно заходить обратно так:

```bash
ssh -p 2224 <windows_user>@127.0.0.1
```

Если на сервере уже создан alias, можно так:

```bash
ssh back-<computer-name>-2224
```

## Примечания

- GUI запускает BAT-обёртку, а BAT сам запрашивает UAC.
- Если bootstrap-ключ не найден, установщик попросит пароль `root@server`.
- Настройки интерфейса сохраняются в `%APPDATA%\ReverseTunnelManager\settings.json`.

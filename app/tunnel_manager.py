from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from pathlib import Path
from typing import Any

from app import __version__

APP_NAME = "Reverse Tunnel Manager"
DEFAULT_SERVER_HOST = "46.225.218.192"
DEFAULT_SERVER_USER = "root"
DEFAULT_REMOTE_PORT = 2224
DEFAULT_REMOTE_BIND_ADDRESS = "127.0.0.1"
DEFAULT_LOCAL_PORT = 22
DEFAULT_LOG_NAME = "setup_windows_reverse_tunnel.log"
DEFAULT_BUNDLE_NAME = "setup_windows_reverse_tunnel_admin.bat"
DEFAULT_SCRIPT_NAME = "setup_windows_reverse_tunnel.ps1"
SETTINGS_DIR_NAME = "ReverseTunnelManager"


def _env_path(name: str, fallback: Path) -> Path:
    value = os.environ.get(name, "").strip()
    return Path(value) if value else fallback


def user_profile_dir() -> Path:
    return _env_path("USERPROFILE", Path.home())


def temp_dir() -> Path:
    return _env_path("TEMP", Path(tempfile.gettempdir()))


def app_data_dir() -> Path:
    base = _env_path("APPDATA", user_profile_dir() / "AppData" / "Roaming")
    return base / SETTINGS_DIR_NAME


def runs_dir() -> Path:
    return app_data_dir() / "runs"


def settings_path() -> Path:
    return app_data_dir() / "settings.json"


def default_log_path() -> Path:
    return temp_dir() / DEFAULT_LOG_NAME


def _bundle_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parents[1]


def scripts_dir() -> Path:
    return _bundle_root() / "scripts"


def bundled_script_path() -> Path:
    return scripts_dir() / DEFAULT_SCRIPT_NAME


def bundled_admin_bat_path() -> Path:
    return scripts_dir() / "setup_windows_reverse_tunnel_admin.bat"


def current_windows_user() -> str:
    return os.environ.get("USERNAME", "User")


def current_computer_name() -> str:
    return os.environ.get("COMPUTERNAME", "Windows-PC")


def slugify(value: str) -> str:
    safe = []
    for char in value.lower():
        if char.isalnum() or char in "._-":
            safe.append(char)
        else:
            safe.append("-")
    rendered = "".join(safe).strip("-")
    while "--" in rendered:
        rendered = rendered.replace("--", "-")
    return rendered or "item"


def ensure_directory(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def read_text_guess(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-16", "utf-16-le", "cp1251", "cp866"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def is_admin() -> bool:
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def probe_tcp(host: str, port: int, timeout: float = 4.0) -> tuple[bool, str]:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, f"{host}:{port} reachable"
    except OSError as exc:
        return False, str(exc)


def candidate_bootstrap_keys(home: Path | None = None) -> list[Path]:
    ssh_dir = (home or user_profile_dir()) / ".ssh"
    return [
        ssh_dir / "id_rsa_oc_ivan",
        ssh_dir / "id_ed25519",
        ssh_dir / "id_rsa",
    ]


def find_bootstrap_key(home: Path | None = None) -> Path | None:
    for candidate in candidate_bootstrap_keys(home):
        if candidate.exists():
            return candidate
    return None


@dataclass(slots=True)
class TunnelConfig:
    server_host: str = DEFAULT_SERVER_HOST
    server_user: str = DEFAULT_SERVER_USER
    remote_port: int = DEFAULT_REMOTE_PORT
    remote_bind_address: str = DEFAULT_REMOTE_BIND_ADDRESS
    local_port: int = DEFAULT_LOCAL_PORT
    tunnel_alias: str = ""
    server_back_alias: str = ""
    tunnel_key_path: str = ""
    bootstrap_identity_file: str = ""
    log_path: str = ""
    skip_server_bootstrap: bool = False
    skip_auto_start: bool = False
    force_restart_tunnel: bool = False

    @classmethod
    def from_mapping(cls, payload: dict[str, Any]) -> "TunnelConfig":
        allowed = {field.name for field in fields(cls)}
        filtered = {key: payload[key] for key in payload if key in allowed}
        config = cls(**filtered)
        return config.normalized()

    def normalized(self) -> "TunnelConfig":
        normalized = TunnelConfig(
            server_host=self.server_host.strip() or DEFAULT_SERVER_HOST,
            server_user=self.server_user.strip() or DEFAULT_SERVER_USER,
            remote_port=int(self.remote_port or DEFAULT_REMOTE_PORT),
            remote_bind_address=self.remote_bind_address.strip() or DEFAULT_REMOTE_BIND_ADDRESS,
            local_port=int(self.local_port or DEFAULT_LOCAL_PORT),
            tunnel_alias=self.tunnel_alias.strip(),
            server_back_alias=self.server_back_alias.strip(),
            tunnel_key_path=self.tunnel_key_path.strip(),
            bootstrap_identity_file=self.bootstrap_identity_file.strip(),
            log_path=self.log_path.strip(),
            skip_server_bootstrap=bool(self.skip_server_bootstrap),
            skip_auto_start=bool(self.skip_auto_start),
            force_restart_tunnel=bool(self.force_restart_tunnel),
        )
        if not normalized.log_path:
            normalized.log_path = str(default_log_path())
        if not normalized.bootstrap_identity_file:
            bootstrap_key = find_bootstrap_key()
            if bootstrap_key:
                normalized.bootstrap_identity_file = str(bootstrap_key)
        return normalized

    def validate(self) -> None:
        if not self.server_host:
            raise ValueError("Укажите IP или hostname сервера.")
        if not self.server_user:
            raise ValueError("Укажите пользователя сервера.")
        if not 1 <= int(self.remote_port) <= 65535:
            raise ValueError("Удалённый порт должен быть в диапазоне 1-65535.")
        if not 1 <= int(self.local_port) <= 65535:
            raise ValueError("Локальный порт должен быть в диапазоне 1-65535.")
        if self.bootstrap_identity_file and not Path(self.bootstrap_identity_file).exists():
            raise ValueError(f"Bootstrap-ключ не найден: {self.bootstrap_identity_file}")

    def effective_tunnel_alias(self) -> str:
        return self.tunnel_alias or f"reverse-{slugify(self.server_host)}-{self.remote_port}"

    def effective_server_back_alias(self) -> str:
        return self.server_back_alias or f"back-{slugify(current_computer_name())}-{self.remote_port}"

    def effective_tunnel_key_path(self) -> str:
        if self.tunnel_key_path:
            return self.tunnel_key_path
        return str(user_profile_dir() / ".ssh" / f"id_ed25519_{slugify(self.server_host)}_{self.remote_port}")

    def effective_log_path(self) -> str:
        return self.log_path or str(default_log_path())

    def result_connect_command(self) -> str:
        return f"ssh -p {self.remote_port} {current_windows_user()}@127.0.0.1"

    def result_alias_command(self) -> str:
        return f"ssh {self.effective_server_back_alias()}"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self.normalized())


def save_settings(config: TunnelConfig) -> Path:
    path = settings_path()
    ensure_directory(path.parent)
    path.write_text(json.dumps(config.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_settings() -> TunnelConfig:
    path = settings_path()
    if not path.exists():
        return TunnelConfig().normalized()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return TunnelConfig().normalized()
    return TunnelConfig.from_mapping(payload)


def _bat_set(name: str, value: str) -> str:
    cleaned = value.replace('"', "'").replace("%", "%%")
    return f'set "{name}={cleaned}"'


def render_launcher_bat(config: TunnelConfig) -> str:
    config = config.normalized()
    assignments = [
        _bat_set("SERVER_HOST", config.server_host),
        _bat_set("SERVER_USER", config.server_user),
        _bat_set("REMOTE_PORT", str(config.remote_port)),
        _bat_set("REMOTE_BIND_ADDRESS", config.remote_bind_address),
        _bat_set("LOCAL_PORT", str(config.local_port)),
        _bat_set("TUNNEL_ALIAS", config.tunnel_alias),
        _bat_set("SERVER_BACK_ALIAS", config.server_back_alias),
        _bat_set("TUNNEL_KEY_PATH", config.tunnel_key_path),
        _bat_set("LOG_PATH", config.effective_log_path()),
        _bat_set("BOOTSTRAP_ID_FILE", config.bootstrap_identity_file),
        _bat_set("SKIP_SERVER_BOOTSTRAP", "1" if config.skip_server_bootstrap else "0"),
        _bat_set("SKIP_AUTO_START", "1" if config.skip_auto_start else "0"),
        _bat_set("FORCE_RESTART_TUNNEL", "1" if config.force_restart_tunnel else "0"),
    ]
    return "\r\n".join(
        [
            "@echo off",
            "setlocal EnableExtensions EnableDelayedExpansion",
            "",
            "set \"SCRIPT_DIR=%~dp0\"",
            "set \"SELF_BAT=%~f0\"",
            "set \"PS1_PATH=%SCRIPT_DIR%setup_windows_reverse_tunnel.ps1\"",
            *assignments,
            "",
            "if not exist \"%PS1_PATH%\" (",
            "    echo ERROR: PowerShell script not found: \"%PS1_PATH%\"",
            "    exit /b 1",
            ")",
            "",
            "if /I \"%~1\"==\"--dry-run\" goto dryrun",
            "if /I \"%~1\"==\"__elevated\" goto elevated",
            "",
            "if not defined BOOTSTRAP_ID_FILE (",
            "    echo WARN: bootstrap key not found. The script will try password login to %SERVER_USER%@%SERVER_HOST%.",
            ")",
            "",
            "fltmc >nul 2>&1",
            "if \"%ERRORLEVEL%\"==\"0\" (",
            "    goto elevated",
            ") else (",
            "    echo Requesting administrator privileges...",
            "    powershell.exe -NoProfile -ExecutionPolicy Bypass -Command \"Start-Process -Verb RunAs -FilePath $env:SELF_BAT -ArgumentList '__elevated' -WorkingDirectory $env:SCRIPT_DIR -Wait\"",
            ")",
            "set \"RC=%ERRORLEVEL%\"",
            "if not \"%RC%\"==\"0\" (",
            "    echo.",
            "    echo Tunnel setup finished with error code %RC%.",
            "    echo Check log: \"%LOG_PATH%\"",
            ")",
            "exit /b %RC%",
            "",
            ":elevated",
            "echo Running in current elevated window...",
            "set \"PS_ARGS=-ServerHost \"\"%SERVER_HOST%\"\" -ServerUser \"\"%SERVER_USER%\"\" -RemotePort %REMOTE_PORT% -RemoteBindAddress \"\"%REMOTE_BIND_ADDRESS%\"\" -LocalPort %LOCAL_PORT% -LogPath \"\"%LOG_PATH%\"\"\"",
            "if defined TUNNEL_ALIAS set \"PS_ARGS=!PS_ARGS! -TunnelAlias \"\"%TUNNEL_ALIAS%\"\"\"",
            "if defined SERVER_BACK_ALIAS set \"PS_ARGS=!PS_ARGS! -ServerBackAlias \"\"%SERVER_BACK_ALIAS%\"\"\"",
            "if defined TUNNEL_KEY_PATH set \"PS_ARGS=!PS_ARGS! -TunnelKeyPath \"\"%TUNNEL_KEY_PATH%\"\"\"",
            "if defined BOOTSTRAP_ID_FILE set \"PS_ARGS=!PS_ARGS! -BootstrapIdentityFile \"\"%BOOTSTRAP_ID_FILE%\"\"\"",
            "if /I \"%SKIP_SERVER_BOOTSTRAP%\"==\"1\" set \"PS_ARGS=!PS_ARGS! -SkipServerBootstrap\"",
            "if /I \"%SKIP_AUTO_START%\"==\"1\" set \"PS_ARGS=!PS_ARGS! -SkipAutoStart\"",
            "if /I \"%FORCE_RESTART_TUNNEL%\"==\"1\" set \"PS_ARGS=!PS_ARGS! -ForceRestartTunnel\"",
            "powershell.exe -NoProfile -ExecutionPolicy Bypass -File \"%PS1_PATH%\" !PS_ARGS!",
            "set \"RC=%ERRORLEVEL%\"",
            "if not \"%RC%\"==\"0\" (",
            "    echo.",
            "    echo Tunnel setup finished with error code %RC%.",
            "    echo Check log: \"%LOG_PATH%\"",
            ")",
            "exit /b %RC%",
            "",
            ":dryrun",
            "echo Script: \"%PS1_PATH%\"",
            "echo Host: %SERVER_HOST%",
            "echo User: %SERVER_USER%",
            "echo Remote port: %REMOTE_PORT%",
            "echo Local port: %LOCAL_PORT%",
            "echo Log: \"%LOG_PATH%\"",
            "if defined BOOTSTRAP_ID_FILE (",
            "    echo Bootstrap key: \"%BOOTSTRAP_ID_FILE%\"",
            ") else (",
            "    echo Bootstrap key: NOT FOUND",
            ")",
            "exit /b 0",
            "",
        ]
    )


def export_bundle(export_dir: Path, config: TunnelConfig) -> dict[str, Path]:
    config = config.normalized()
    ensure_directory(export_dir)
    script_source = bundled_script_path()
    if not script_source.exists():
        raise FileNotFoundError(f"PowerShell script not found: {script_source}")

    script_target = export_dir / DEFAULT_SCRIPT_NAME
    bat_target = export_dir / DEFAULT_BUNDLE_NAME
    note_target = export_dir / "README_FIRST.txt"

    shutil.copy2(script_source, script_target)
    bat_target.write_text(render_launcher_bat(config), encoding="utf-8", newline="\r\n")
    note_target.write_text(
        "\r\n".join(
            [
                "Reverse Tunnel Manager",
                "",
                "1. Run setup_windows_reverse_tunnel_admin.bat",
                "2. Approve UAC if Windows asks for administrator rights",
                "3. If there is no bootstrap key, enter the server password when prompted",
                "",
                f"Server connect command: {config.result_alias_command()}",
                f"Direct connect command: {config.result_connect_command()}",
            ]
        ),
        encoding="utf-8",
        newline="\r\n",
    )
    return {
        "script": script_target,
        "launcher": bat_target,
        "readme": note_target,
    }


def build_dry_run_command(bundle_bat: Path) -> list[str]:
    return ["cmd.exe", "/c", str(bundle_bat), "--dry-run"]


def build_runtime_command(bundle_bat: Path) -> list[str]:
    return ["cmd.exe", "/c", str(bundle_bat)]


def new_run_directory() -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = runs_dir() / stamp
    ensure_directory(path)
    return path


def self_test() -> dict[str, Any]:
    config = TunnelConfig().normalized()
    script = bundled_script_path()
    admin_bat = bundled_admin_bat_path()
    success, probe_message = probe_tcp(config.server_host, 22, timeout=2.5)
    exported: dict[str, str] = {}
    dry_run_stdout = ""
    dry_run_stderr = ""
    dry_run_rc = -1

    with tempfile.TemporaryDirectory(prefix="rtm_selftest_") as temp_name:
        export_dir = Path(temp_name)
        files = export_bundle(export_dir, config)
        exported = {name: str(path) for name, path in files.items()}
        result = subprocess.run(
            build_dry_run_command(files["launcher"]),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        dry_run_stdout = result.stdout
        dry_run_stderr = result.stderr
        dry_run_rc = result.returncode

    return {
        "app_name": APP_NAME,
        "version": __version__,
        "is_admin": is_admin(),
        "current_user": current_windows_user(),
        "computer_name": current_computer_name(),
        "scripts_dir": str(scripts_dir()),
        "script_exists": script.exists(),
        "bat_exists": admin_bat.exists(),
        "default_log_path": str(default_log_path()),
        "bootstrap_key_found": str(find_bootstrap_key() or ""),
        "network_probe_ok": success,
        "network_probe_message": probe_message,
        "dry_run_returncode": dry_run_rc,
        "dry_run_stdout": dry_run_stdout,
        "dry_run_stderr": dry_run_stderr,
        "exported_files": exported,
        "result_alias_command": config.result_alias_command(),
        "result_connect_command": config.result_connect_command(),
    }

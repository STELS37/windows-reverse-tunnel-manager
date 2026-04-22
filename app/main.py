from __future__ import annotations

import argparse
import json
import os
import queue
import subprocess
import threading
import traceback
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

if __package__ in {None, ""}:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dataclasses import fields

from app import __version__
from app.tunnel_manager import (
    APP_NAME,
    TunnelConfig,
    build_runtime_command,
    current_windows_user,
    default_log_path,
    export_bundle,
    is_admin,
    load_settings,
    new_run_directory,
    probe_tcp,
    read_text_guess,
    save_settings,
    self_test,
    user_profile_dir,
)

BG = "#f4efe5"
CARD = "#fffdf9"
ALT = "#f7f1e8"
TEXT = "#1d2939"
MUTED = "#667085"
ACCENT = "#0f766e"
ACCENT_DARK = "#115e59"
WARN = "#b54708"
ERROR = "#b42318"
SUCCESS = "#166534"


class ReverseTunnelManagerApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(f"{APP_NAME} {__version__}")
        self.root.geometry("1180x820")
        self.root.minsize(1080, 760)
        self.root.configure(bg=BG)

        self.style = ttk.Style()
        self.style.theme_use("clam")
        self._configure_styles()

        self.output_queue: queue.Queue[tuple[str, str]] = queue.Queue()
        self.current_process: subprocess.Popen[str] | None = None
        self.current_log_path = Path(default_log_path())
        self.current_export_dir: Path | None = None
        self.wrapper_lines: list[str] = []
        self.last_log_text = ""

        config = load_settings()
        self.vars = {
            "server_host": tk.StringVar(value=config.server_host),
            "server_user": tk.StringVar(value=config.server_user),
            "remote_port": tk.StringVar(value=str(config.remote_port)),
            "remote_bind_address": tk.StringVar(value=config.remote_bind_address),
            "local_port": tk.StringVar(value=str(config.local_port)),
            "tunnel_alias": tk.StringVar(value=config.tunnel_alias),
            "server_back_alias": tk.StringVar(value=config.server_back_alias),
            "tunnel_key_path": tk.StringVar(value=config.tunnel_key_path),
            "bootstrap_identity_file": tk.StringVar(value=config.bootstrap_identity_file),
            "log_path": tk.StringVar(value=config.effective_log_path()),
            "skip_server_bootstrap": tk.BooleanVar(value=config.skip_server_bootstrap),
            "skip_auto_start": tk.BooleanVar(value=config.skip_auto_start),
            "force_restart_tunnel": tk.BooleanVar(value=config.force_restart_tunnel),
        }
        self.status_var = tk.StringVar(value="Готово к настройке")
        self.server_status_var = tk.StringVar(value="Проверка сервера ещё не запускалась")
        self.result_var = tk.StringVar(value="После успешного запуска здесь появятся готовые команды.")
        self.alias_var = tk.StringVar(value="")
        self.connect_var = tk.StringVar(value="")
        self.admin_var = tk.StringVar(
            value="Приложение запущено от администратора" if is_admin() else "Приложение можно запускать обычно: BAT сам запросит UAC"
        )

        self._build_layout()
        self._refresh_result_preview()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(200, self._process_queue)
        self.root.after(1000, self._poll_log)

    def _configure_styles(self) -> None:
        self.style.configure(".", background=BG, foreground=TEXT, font=("Segoe UI", 10))
        self.style.configure("Card.TFrame", background=CARD)
        self.style.configure("AltCard.TFrame", background=ALT)
        self.style.configure("CardTitle.TLabel", background=CARD, foreground=TEXT, font=("Segoe UI Semibold", 12))
        self.style.configure("HeroTitle.TLabel", background=BG, foreground=TEXT, font=("Segoe UI Semibold", 20))
        self.style.configure("HeroBody.TLabel", background=BG, foreground=MUTED, font=("Segoe UI", 10))
        self.style.configure("Value.TLabel", background=CARD, foreground=TEXT, font=("Consolas", 10))
        self.style.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=("Segoe UI", 10))
        self.style.configure("Field.TLabel", background=CARD, foreground=TEXT, font=("Segoe UI Semibold", 10))
        self.style.configure("Small.TButton", font=("Segoe UI Semibold", 10), padding=(10, 7))
        self.style.configure("Accent.TButton", background=ACCENT, foreground="white", font=("Segoe UI Semibold", 10), padding=(14, 10))
        self.style.map(
            "Accent.TButton",
            background=[("active", ACCENT_DARK), ("pressed", ACCENT_DARK)],
            foreground=[("disabled", "#d0d5dd"), ("!disabled", "white")],
        )

    def _build_layout(self) -> None:
        outer = tk.Frame(self.root, bg=BG)
        outer.pack(fill="both", expand=True, padx=22, pady=20)
        outer.grid_columnconfigure(0, weight=0, minsize=420)
        outer.grid_columnconfigure(1, weight=1)
        outer.grid_rowconfigure(1, weight=1)

        header = tk.Frame(outer, bg=BG)
        header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 14))
        header.grid_columnconfigure(0, weight=1)

        ttk.Label(header, text="Reverse SSH Tunnel для Windows", style="HeroTitle.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(
            header,
            text="Один экран для скриптов, автозапуска, обратного входа с сервера и наглядного журнала.",
            style="HeroBody.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))
        tk.Label(
            header,
            textvariable=self.admin_var,
            bg="#dff3ed" if is_admin() else "#fff4e5",
            fg=SUCCESS if is_admin() else WARN,
            font=("Segoe UI Semibold", 10),
            padx=12,
            pady=8,
        ).grid(row=0, column=1, rowspan=2, sticky="e")

        left = ttk.Frame(outer, style="Card.TFrame", padding=18)
        left.grid(row=1, column=0, sticky="nsew", padx=(0, 16))
        right = ttk.Frame(outer, style="Card.TFrame", padding=18)
        right.grid(row=1, column=1, sticky="nsew")
        right.grid_rowconfigure(2, weight=1)
        right.grid_columnconfigure(0, weight=1)

        self._build_left_panel(left)
        self._build_right_panel(right)

    def _build_left_panel(self, parent: ttk.Frame) -> None:
        row = 0
        ttk.Label(parent, text="Параметры подключения", style="CardTitle.TLabel").grid(row=row, column=0, sticky="w")
        row += 1

        fields_frame = ttk.Frame(parent, style="Card.TFrame")
        fields_frame.grid(row=row, column=0, sticky="ew", pady=(12, 0))
        fields_frame.grid_columnconfigure(1, weight=1)
        row += 1

        self._entry_row(fields_frame, 0, "Сервер", self.vars["server_host"])
        self._entry_row(fields_frame, 1, "Пользователь сервера", self.vars["server_user"])
        self._entry_row(fields_frame, 2, "Удалённый порт", self.vars["remote_port"], width=14)
        self._entry_row(fields_frame, 3, "Remote bind address", self.vars["remote_bind_address"])
        self._entry_row(fields_frame, 4, "Локальный порт Windows", self.vars["local_port"], width=14)
        self._entry_row(fields_frame, 5, "Tunnel alias", self.vars["tunnel_alias"])
        self._entry_row(fields_frame, 6, "Server back alias", self.vars["server_back_alias"])
        self._file_row(fields_frame, 7, "Tunnel key path", self.vars["tunnel_key_path"], save=True)
        self._file_row(fields_frame, 8, "Bootstrap key", self.vars["bootstrap_identity_file"], save=False)
        self._file_row(fields_frame, 9, "Лог", self.vars["log_path"], save=True)

        options = ttk.Frame(parent, style="AltCard.TFrame", padding=14)
        options.grid(row=row, column=0, sticky="ew", pady=(18, 0))
        row += 1
        ttk.Label(options, text="Опции", style="CardTitle.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(options, text="Не трогать серверную bootstrap-часть", variable=self.vars["skip_server_bootstrap"]).grid(row=1, column=0, sticky="w", pady=(10, 0))
        ttk.Checkbutton(options, text="Не создавать автозапуск", variable=self.vars["skip_auto_start"]).grid(row=2, column=0, sticky="w", pady=(8, 0))
        ttk.Checkbutton(options, text="Перезапустить tunnel-процесс, если он уже есть", variable=self.vars["force_restart_tunnel"]).grid(row=3, column=0, sticky="w", pady=(8, 0))

        helper = ttk.Frame(parent, style="Card.TFrame")
        helper.grid(row=row, column=0, sticky="ew", pady=(18, 0))
        row += 1
        ttk.Label(helper, text="Подсказка", style="CardTitle.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(
            helper,
            text="Если bootstrap-ключ не указан, установщик сам попросит пароль root на сервере.",
            style="Muted.TLabel",
            wraplength=340,
            justify="left",
        ).grid(row=1, column=0, sticky="w", pady=(10, 0))

        actions = ttk.Frame(parent, style="Card.TFrame")
        actions.grid(row=row, column=0, sticky="ew", pady=(18, 0))
        actions.grid_columnconfigure(0, weight=1)
        actions.grid_columnconfigure(1, weight=1)
        ttk.Button(actions, text="Проверить сервер", style="Small.TButton", command=self._check_server).grid(row=0, column=0, sticky="ew", padx=(0, 6))
        ttk.Button(actions, text="Экспортировать пакет", style="Small.TButton", command=self._export_bundle).grid(row=0, column=1, sticky="ew", padx=(6, 0))
        ttk.Button(actions, text="Запустить автоматическую настройку", style="Accent.TButton", command=self._run_setup).grid(row=1, column=0, columnspan=2, sticky="ew", pady=(10, 0))

    def _build_right_panel(self, parent: ttk.Frame) -> None:
        top = ttk.Frame(parent, style="Card.TFrame")
        top.grid(row=0, column=0, sticky="ew")
        top.grid_columnconfigure(0, weight=1)
        ttk.Label(top, text="Статус", style="CardTitle.TLabel").grid(row=0, column=0, sticky="w")
        self.status_label = tk.Label(top, textvariable=self.status_var, bg="#e8f6f1", fg=ACCENT_DARK, font=("Segoe UI Semibold", 11), padx=12, pady=8)
        self.status_label.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        ttk.Label(top, textvariable=self.server_status_var, style="Muted.TLabel", wraplength=620, justify="left").grid(row=2, column=0, sticky="w", pady=(10, 0))

        result = ttk.Frame(parent, style="AltCard.TFrame", padding=14)
        result.grid(row=1, column=0, sticky="ew", pady=(16, 16))
        result.grid_columnconfigure(1, weight=1)
        ttk.Label(result, text="Готовые команды", style="CardTitle.TLabel").grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(result, text="Alias на сервере", style="Field.TLabel").grid(row=1, column=0, sticky="w", pady=(12, 0))
        ttk.Label(result, textvariable=self.alias_var, style="Value.TLabel").grid(row=1, column=1, sticky="ew", pady=(12, 0), padx=(10, 0))
        ttk.Button(result, text="Копировать", style="Small.TButton", command=lambda: self._copy(self.alias_var.get())).grid(row=1, column=2, sticky="e", padx=(10, 0), pady=(12, 0))
        ttk.Label(result, text="Прямой вход", style="Field.TLabel").grid(row=2, column=0, sticky="w", pady=(10, 0))
        ttk.Label(result, textvariable=self.connect_var, style="Value.TLabel").grid(row=2, column=1, sticky="ew", pady=(10, 0), padx=(10, 0))
        ttk.Button(result, text="Копировать", style="Small.TButton", command=lambda: self._copy(self.connect_var.get())).grid(row=2, column=2, sticky="e", padx=(10, 0), pady=(10, 0))
        ttk.Label(result, textvariable=self.result_var, style="Muted.TLabel", wraplength=620, justify="left").grid(row=3, column=0, columnspan=3, sticky="w", pady=(12, 0))

        log_card = ttk.Frame(parent, style="Card.TFrame")
        log_card.grid(row=2, column=0, sticky="nsew")
        log_card.grid_rowconfigure(1, weight=1)
        log_card.grid_columnconfigure(0, weight=1)
        ttk.Label(log_card, text="Журнал установки", style="CardTitle.TLabel").grid(row=0, column=0, sticky="w")

        text_frame = tk.Frame(log_card, bg=CARD)
        text_frame.grid(row=1, column=0, sticky="nsew", pady=(10, 0))
        text_frame.grid_rowconfigure(0, weight=1)
        text_frame.grid_columnconfigure(0, weight=1)
        self.log_text = tk.Text(
            text_frame,
            bg="#fffaf3",
            fg=TEXT,
            font=("Consolas", 10),
            relief="flat",
            padx=12,
            pady=12,
            wrap="word",
        )
        self.log_text.grid(row=0, column=0, sticky="nsew")
        self.log_text.insert("1.0", "Лог пуст. Нажмите «Запустить автоматическую настройку» или экспортируйте пакет.\n")
        self.log_text.configure(state="disabled")
        scroll = ttk.Scrollbar(text_frame, orient="vertical", command=self.log_text.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=scroll.set)

        buttons = ttk.Frame(log_card, style="Card.TFrame")
        buttons.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        buttons.grid_columnconfigure(0, weight=1)
        buttons.grid_columnconfigure(1, weight=1)
        buttons.grid_columnconfigure(2, weight=1)
        ttk.Button(buttons, text="Открыть лог", style="Small.TButton", command=self._open_log).grid(row=0, column=0, sticky="ew", padx=(0, 6))
        ttk.Button(buttons, text="Открыть .ssh", style="Small.TButton", command=lambda: self._open_path(user_profile_dir() / ".ssh")).grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Button(buttons, text="Открыть Startup", style="Small.TButton", command=self._open_startup).grid(row=0, column=2, sticky="ew", padx=(6, 0))

    def _entry_row(self, parent: ttk.Frame, row: int, label: str, variable: tk.StringVar, width: int = 28) -> None:
        ttk.Label(parent, text=label, style="Field.TLabel").grid(row=row, column=0, sticky="w", pady=(10 if row else 0, 0))
        entry = ttk.Entry(parent, textvariable=variable, width=width)
        entry.grid(row=row, column=1, sticky="ew", padx=(12, 0), pady=(10 if row else 0, 0))
        variable.trace_add("write", lambda *_: self._refresh_result_preview())

    def _file_row(self, parent: ttk.Frame, row: int, label: str, variable: tk.StringVar, save: bool) -> None:
        ttk.Label(parent, text=label, style="Field.TLabel").grid(row=row, column=0, sticky="w", pady=(10, 0))
        wrap = ttk.Frame(parent, style="Card.TFrame")
        wrap.grid(row=row, column=1, sticky="ew", padx=(12, 0), pady=(10, 0))
        wrap.grid_columnconfigure(0, weight=1)
        ttk.Entry(wrap, textvariable=variable).grid(row=0, column=0, sticky="ew")
        ttk.Button(
            wrap,
            text="...",
            style="Small.TButton",
            command=lambda: self._browse_path(variable, save=save),
            width=3,
        ).grid(row=0, column=1, padx=(8, 0))
        variable.trace_add("write", lambda *_: self._refresh_result_preview())

    def _browse_path(self, variable: tk.StringVar, save: bool) -> None:
        current = variable.get().strip()
        initial_dir = str(Path(current).parent) if current else str(user_profile_dir())
        if save:
            chosen = filedialog.asksaveasfilename(initialdir=initial_dir)
        else:
            chosen = filedialog.askopenfilename(initialdir=initial_dir)
        if chosen:
            variable.set(chosen)

    def _collect_config(self) -> TunnelConfig:
        payload = {
            field.name: self.vars[field.name].get() if field.name not in {"skip_server_bootstrap", "skip_auto_start", "force_restart_tunnel"} else self.vars[field.name].get()
            for field in fields(TunnelConfig)
        }
        payload["remote_port"] = int(payload["remote_port"])
        payload["local_port"] = int(payload["local_port"])
        config = TunnelConfig.from_mapping(payload)
        config.validate()
        return config

    def _refresh_result_preview(self) -> None:
        try:
            config = self._collect_config()
        except Exception:
            config = TunnelConfig.from_mapping(
                {
                    "server_host": self.vars["server_host"].get(),
                    "server_user": self.vars["server_user"].get(),
                    "remote_port": int(self.vars["remote_port"].get() or 0),
                    "local_port": int(self.vars["local_port"].get() or 0),
                    "remote_bind_address": self.vars["remote_bind_address"].get(),
                    "log_path": self.vars["log_path"].get(),
                }
            )
        self.alias_var.set(config.result_alias_command())
        self.connect_var.set(config.result_connect_command())

    def _set_status(self, message: str, *, tone: str = "info") -> None:
        self.status_var.set(message)
        colors = {
            "info": ("#e8f6f1", ACCENT_DARK),
            "warn": ("#fff4e5", WARN),
            "error": ("#fdecea", ERROR),
            "success": ("#e6f6ec", SUCCESS),
        }
        background, foreground = colors.get(tone, colors["info"])
        self.status_label.configure(bg=background, fg=foreground)

    def _append_wrapper_line(self, line: str) -> None:
        self.wrapper_lines.append(line.rstrip())
        self._render_log()

    def _render_log(self) -> None:
        transcript = ""
        if self.current_log_path.exists():
            try:
                transcript = read_text_guess(self.current_log_path)
            except Exception:
                transcript = ""
        parts = []
        if self.wrapper_lines:
            parts.append("\n".join(self.wrapper_lines).strip())
        if transcript.strip():
            parts.append(transcript.strip())
        rendered = "\n\n".join(part for part in parts if part).strip()
        if not rendered:
            rendered = "Лог пуст. Нажмите «Запустить автоматическую настройку» или экспортируйте пакет.\n"
        if rendered == self.last_log_text:
            return
        self.last_log_text = rendered
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.insert("1.0", rendered)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _process_queue(self) -> None:
        try:
            while True:
                kind, payload = self.output_queue.get_nowait()
                if kind == "line":
                    self._append_wrapper_line(payload)
                elif kind == "done":
                    rc = int(payload)
                    if rc == 0:
                        self._set_status("Настройка завершена успешно.", tone="success")
                        self.result_var.set(
                            "Туннель поднят. С сервера можно использовать alias или прямой ssh на 127.0.0.1:{port}.".format(
                                port=self.vars["remote_port"].get()
                            )
                        )
                    else:
                        self._set_status(f"Установщик завершился с кодом {rc}. Откройте лог справа.", tone="error")
                        self.result_var.set("Серверная часть могла выполниться частично. В правом блоке открыт полный журнал установки.")
                    self.current_process = None
                    self._render_log()
        except queue.Empty:
            pass
        finally:
            self.root.after(200, self._process_queue)

    def _poll_log(self) -> None:
        self._render_log()
        self.root.after(1000, self._poll_log)

    def _run_subprocess(self, command: list[str], cwd: Path) -> None:
        def worker() -> None:
            try:
                process = subprocess.Popen(
                    command,
                    cwd=str(cwd),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                )
                self.current_process = process
                assert process.stdout is not None
                for line in process.stdout:
                    self.output_queue.put(("line", line.rstrip()))
                process.wait()
                self.output_queue.put(("done", str(process.returncode)))
            except Exception:
                self.output_queue.put(("line", traceback.format_exc()))
                self.output_queue.put(("done", "1"))

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()

    def _check_server(self) -> None:
        try:
            config = self._collect_config()
        except Exception as exc:
            messagebox.showerror("Проверьте форму", str(exc))
            return

        self.server_status_var.set("Проверяю TCP-доступ к серверу...")

        def worker() -> None:
            ok, message = probe_tcp(config.server_host, 22, timeout=4.0)
            if ok:
                self.root.after(0, lambda: self.server_status_var.set(f"OK: {message}"))
            else:
                self.root.after(0, lambda: self.server_status_var.set(f"Ошибка: {message}"))

        threading.Thread(target=worker, daemon=True).start()

    def _export_bundle(self) -> None:
        try:
            config = self._collect_config()
        except Exception as exc:
            messagebox.showerror("Проверьте форму", str(exc))
            return

        target = filedialog.askdirectory(title="Куда сохранить пакет")
        if not target:
            return

        try:
            files = export_bundle(Path(target), config)
            save_settings(config)
        except Exception as exc:
            messagebox.showerror("Не удалось экспортировать", str(exc))
            return

        self._set_status("Пакет скриптов сохранён.", tone="success")
        self.result_var.set(f"Экспортировано: {files['launcher'].name}, {files['script'].name}, {files['readme'].name}")
        self._open_path(Path(target))

    def _run_setup(self) -> None:
        if self.current_process and self.current_process.poll() is None:
            messagebox.showwarning("Установка уже идёт", "Подождите завершения текущего запуска.")
            return

        try:
            config = self._collect_config()
            save_settings(config)
        except Exception as exc:
            messagebox.showerror("Проверьте форму", str(exc))
            return

        self.wrapper_lines.clear()
        self.last_log_text = ""
        self.current_log_path = Path(config.effective_log_path())
        self.current_export_dir = new_run_directory()
        try:
            files = export_bundle(self.current_export_dir, config)
        except Exception as exc:
            messagebox.showerror("Не удалось подготовить пакет", str(exc))
            return

        self._set_status("Подготавливаю UAC и автозапуск установщика...", tone="info")
        self.result_var.set("Если BAT попросит права администратора, просто подтвердите UAC. Подробности будут появляться в журнале справа.")
        self._run_subprocess(build_runtime_command(files["launcher"]), self.current_export_dir)

    def _open_log(self) -> None:
        if self.current_log_path.exists():
            os.startfile(self.current_log_path)  # type: ignore[attr-defined]
        else:
            messagebox.showinfo("Лог пока пуст", f"Файл ещё не создан:\n{self.current_log_path}")

    def _open_path(self, path: Path) -> None:
        ensure = path if path.is_dir() else path.parent
        ensure.mkdir(parents=True, exist_ok=True)
        os.startfile(ensure)  # type: ignore[attr-defined]

    def _open_startup(self) -> None:
        startup = Path(os.environ.get("APPDATA", str(user_profile_dir() / "AppData" / "Roaming"))) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
        self._open_path(startup)

    def _copy(self, value: str) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(value)
        self.root.update()
        self._set_status("Команда скопирована в буфер обмена.", tone="success")

    def _on_close(self) -> None:
        try:
            save_settings(self._collect_config())
        except Exception:
            pass
        self.root.destroy()


def run_gui() -> int:
    root = tk.Tk()
    app = ReverseTunnelManagerApp(root)
    root.mainloop()
    return 0


def write_self_test(output_path: str | None) -> int:
    payload = self_test()
    rendered = json.dumps(payload, ensure_ascii=False, indent=2)
    if output_path:
        Path(output_path).write_text(rendered, encoding="utf-8")
    else:
        print(rendered)
    return 0 if payload["dry_run_returncode"] == 0 else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=True)
    parser.add_argument("--self-test", action="store_true", help="Run a headless smoke test and exit.")
    parser.add_argument("--self-test-output", help="Write self-test JSON to a file.")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.self_test:
        return write_self_test(args.self_test_output)
    return run_gui()


if __name__ == "__main__":
    raise SystemExit(main())

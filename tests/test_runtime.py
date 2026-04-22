from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.tunnel_manager import (
    DEFAULT_SCRIPT_NAME,
    TunnelConfig,
    build_dry_run_command,
    export_bundle,
    render_launcher_bat,
)


class RuntimeTests(unittest.TestCase):
    def test_render_launcher_contains_expected_values(self) -> None:
        config = TunnelConfig(
            server_host="1.2.3.4",
            server_user="root",
            remote_port=22022,
            remote_bind_address="127.0.0.1",
            local_port=22,
            bootstrap_identity_file=r"C:\Keys\id_ed25519",
            log_path=r"C:\Temp\reverse.log",
            force_restart_tunnel=True,
        ).normalized()

        rendered = render_launcher_bat(config)
        self.assertIn("1.2.3.4", rendered)
        self.assertIn("22022", rendered)
        self.assertIn("reverse.log", rendered)
        self.assertIn("-ForceRestartTunnel", rendered)
        self.assertIn("Bootstrap key", rendered)

    def test_export_bundle_creates_expected_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            temp_dir = Path(temp_name)
            scripts_dir = temp_dir / "scripts"
            scripts_dir.mkdir(parents=True, exist_ok=True)
            (scripts_dir / DEFAULT_SCRIPT_NAME).write_text("Write-Host 'test'\n", encoding="utf-8")

            from app import tunnel_manager

            original = tunnel_manager.bundled_script_path
            tunnel_manager.bundled_script_path = lambda: scripts_dir / DEFAULT_SCRIPT_NAME
            try:
                config = TunnelConfig().normalized()
                files = export_bundle(temp_dir / "bundle", config)
            finally:
                tunnel_manager.bundled_script_path = original

            self.assertTrue(files["script"].exists())
            self.assertTrue(files["launcher"].exists())
            self.assertTrue(files["readme"].exists())
            self.assertEqual(build_dry_run_command(files["launcher"])[-1], "--dry-run")


if __name__ == "__main__":
    unittest.main()

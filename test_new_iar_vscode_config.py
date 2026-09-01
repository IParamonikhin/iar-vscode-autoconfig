import tempfile
import unittest
from pathlib import Path

from new_iar_vscode_config import target_files


class DatabaseTargetFilesTests(unittest.TestCase):
    def make_target(self, device: str, vendor: str, cpu: str, fpu: str):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        config = Path(temporary.name)
        device_dir = config / "devices" / vendor / "family"
        debugger_dir = config / "debugger" / vendor
        loader_dir = config / "flashloader" / vendor
        device_dir.mkdir(parents=True)
        debugger_dir.mkdir(parents=True)
        loader_dir.mkdir(parents=True)

        ddf = debugger_dir / f"{device}.ddf"
        macro = debugger_dir / "family.dmac"
        loader = loader_dir / "family.board"
        for path in (ddf, macro, loader):
            path.touch()

        (device_dir / f"{device}.i79").write_text(
            f"""[CHIP]
fpu={fpu}
DeviceMacros=$TOOLKIT_DIR$/config/debugger/{vendor}/family.dmac

[CORE]
name={cpu}

[DDF FILE]
name={vendor}/{device}.ddf

[FLASH LOADER]
little=$TOOLKIT_DIR$/config/flashloader/{vendor}/family.board
""",
            encoding="utf-8",
        )
        return config, ddf, macro, loader

    def test_gd32_uses_gd_device_database(self):
        config, ddf, macro, loader = self.make_target(
            "GD32F103xB", "GD", "Cortex-M3", "None"
        )
        self.assertEqual(
            target_files("GD32F103xB", config),
            (ddf, macro, loader, "Cortex-M3", "None"),
        )

    def test_apm32_uses_geehy_device_database(self):
        config, ddf, macro, loader = self.make_target(
            "APM32F407ZG", "Geehy", "Cortex-M4", "VFPv4_SP"
        )
        self.assertEqual(
            target_files("APM32F407ZG", config),
            (ddf, macro, loader, "Cortex-M4", "VFPv4_SP"),
        )


if __name__ == "__main__":
    unittest.main()

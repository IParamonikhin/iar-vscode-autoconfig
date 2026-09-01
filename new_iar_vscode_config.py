#!/usr/bin/env python3
"""Generate VS Code build/flash/debug files for supported IAR Arm projects."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path


DEFAULT_IAR = Path(r"C:\Program Files (x86)\IAR Systems\Embedded Workbench 9.60")
IGNORED_DIRS = {"Debug", "Release", "Exe", "Obj", "List", "BrowseInfo"}
DEVICE_VENDORS = {
    "GD32": "GD",
    "APM32": "Geehy",
}


@dataclass
class Project:
    name: str
    configuration: str
    ewp: str
    eww: str | None
    working_directory: str
    out: str
    device: str
    ddf: str
    device_macro: str
    flash_loader: str
    cpu: str
    fpu: str


def vscode_path(root: Path, path: Path) -> str:
    relative = os.path.relpath(path.resolve(), root.resolve()).replace("/", "\\")
    return "${workspaceFolder}\\" + relative


def option_value(configuration: ET.Element, option_name: str) -> str | None:
    for option in configuration.findall("./settings/data/option"):
        if option.findtext("name") == option_name:
            state = option.findtext("state")
            if state and state.strip():
                return state.strip()
    return None


def parse_i79(path: Path) -> dict[str, dict[str, str]]:
    """Read the small INI-like subset used by IAR device description files."""
    sections: dict[str, dict[str, str]] = {}
    current: dict[str, str] | None = None
    for raw_line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith((";", "#", "//")):
            continue
        if line.startswith("[") and line.endswith("]"):
            current = sections.setdefault(line[1:-1].strip().casefold(), {})
            continue
        if current is not None and "=" in line:
            key, value = line.split("=", 1)
            current[key.strip().casefold()] = value.strip()
    return sections


def toolkit_config_path(value: str, iar_config: Path) -> Path:
    normalized = value.replace("\\", "/")
    prefix = "$TOOLKIT_DIR$/config/"
    if normalized.casefold().startswith(prefix.casefold()):
        normalized = normalized[len(prefix):]
    return iar_config / Path(normalized)


def database_target_files(
    device: str,
    iar_config: Path,
    vendor: str,
) -> tuple[Path, Path, Path, str, str]:
    device_root = iar_config / "devices" / vendor
    matches = [
        path for path in device_root.rglob("*.i79")
        if path.stem.casefold() == device.casefold()
    ]
    if not matches:
        raise FileNotFoundError(
            f"IAR device description not found for '{device}' under: {device_root}"
        )
    if len(matches) > 1:
        raise ValueError(
            f"Multiple IAR device descriptions found for '{device}': "
            + ", ".join(str(path) for path in matches)
        )

    data = parse_i79(matches[0])
    try:
        chip = data["chip"]
        ddf_name = data["ddf file"]["name"]
        loader_name = data["flash loader"]["little"]
        cpu = data["core"]["name"]
        fpu = chip["fpu"]
        macro_name = chip["devicemacros"]
    except KeyError as exc:
        raise ValueError(
            f"Incomplete IAR device description for '{device}': {matches[0]} "
            f"(missing {exc})"
        ) from exc

    ddf = iar_config / "debugger" / Path(ddf_name.replace("\\", "/"))
    macro = toolkit_config_path(macro_name, iar_config)
    loader = toolkit_config_path(loader_name, iar_config)
    for required in (ddf, macro, loader):
        if not required.is_file():
            raise FileNotFoundError(f"IAR target file not found: {required}")
    return ddf, macro, loader, cpu, fpu


def target_files(device: str, iar_config: Path) -> tuple[Path, Path, Path, str, str]:
    for prefix, vendor in DEVICE_VENDORS.items():
        if device.upper().startswith(prefix):
            return database_target_files(device, iar_config, vendor)

    ddf = iar_config / "debugger" / "ST" / f"{device}.ddf"
    if re.fullmatch(r"STM32L4\d{2}K([A-Z0-9])", device):
        memory_code = device[-1]
        suffix = "8" if memory_code == "8" else "B"
        macro = iar_config / "debugger" / "ST" / "STM32L4xx.dmac"
        loader = iar_config / "flashloader" / "ST" / f"FlashSTM32L41xx{suffix}.board"
        cpu, fpu = "Cortex-M4", "VFPv4_SP"
    elif match := re.fullmatch(r"STM32F0(\d{2})[A-Z]([A-Z0-9])", device):
        model, memory_code = match.groups()
        loader_group = model[0]
        macro = iar_config / "debugger" / "ST" / "STM32F0xx.dmac"
        loader = iar_config / "flashloader" / "ST" / f"FlashSTM32F0{loader_group}xx{memory_code}.board"
        cpu, fpu = "Cortex-M0", "None"
    elif match := re.fullmatch(r"STM32F1(\d{2})[A-Z]([A-Z0-9])", device):
        model, memory_code = match.groups()
        macro = iar_config / "debugger" / "ST" / "STM32F1xx.dmac"
        if model == "00":
            loader_name = f"FlashSTM32F100x{memory_code}.board"
        elif model in {"05", "07"}:
            loader_name = f"FlashSTM32F105x{memory_code}.board"
        else:
            loader_name = f"FlashSTM32F10xx{memory_code}.board"
        loader = iar_config / "flashloader" / "ST" / loader_name
        cpu, fpu = "Cortex-M3", "None"
    elif device.startswith("STM32F4"):
        macro = iar_config / "debugger" / "ST" / "STM32F4xx.dmac"
        loader = iar_config / "flashloader" / "ST" / "FlashSTM32F4xxx.board"
        cpu, fpu = "Cortex-M4", "VFPv4_SP"
    else:
        raise ValueError(
            f"MCU '{device}' has no flash-loader rule. "
            "Add its family to target_files()."
        )
    for required in (ddf, macro, loader):
        if not required.is_file():
            raise FileNotFoundError(f"IAR target file not found: {required}")
    return ddf, macro, loader, cpu, fpu


def workspace_project_paths(eww: Path) -> list[Path]:
    """Return absolute .ewp paths referenced by an IAR workspace."""
    try:
        xml_root = ET.parse(eww).getroot()
    except (ET.ParseError, OSError):
        return []

    result: list[Path] = []
    for node in xml_root.findall("./project/path"):
        raw = (node.text or "").strip()
        if not raw:
            continue
        expanded = re.sub(r"^\$WS_DIR\$[\\/]?", "", raw, flags=re.IGNORECASE)
        candidate = Path(expanded.replace("\\", "/"))
        if not candidate.is_absolute():
            candidate = eww.parent / candidate
        result.append(candidate.resolve())
    return result


def find_project_workspaces(root: Path) -> dict[Path, Path]:
    """Map each .ewp to the real .eww that references it, regardless of name."""
    matches: dict[Path, list[Path]] = {}
    eww_files = sorted(
        (path for path in root.rglob("*") if path.is_file() and path.suffix.lower() == ".eww"),
        key=lambda path: str(path).lower(),
    )
    for eww in eww_files:
        for ewp in workspace_project_paths(eww):
            matches.setdefault(ewp, []).append(eww.resolve())

    selected: dict[Path, Path] = {}
    for ewp, candidates in matches.items():
        candidates.sort(key=lambda eww: (eww.parent != ewp.parent, str(eww).lower()))
        selected[ewp] = candidates[0]
    return selected


def read_projects(
    root: Path,
    ewp: Path,
    iar_config: Path,
    project_workspaces: dict[Path, Path],
) -> list[Project]:
    xml_root = ET.parse(ewp).getroot()
    configurations = xml_root.findall("configuration")
    if not configurations:
        raise ValueError(f"No configuration in {ewp}")
    project_root = ewp.parent.parent
    result: list[Project] = []
    for configuration in configurations:
        configuration_name = (configuration.findtext("name") or "").strip()
        if not configuration_name:
            raise ValueError(f"Cannot determine configuration in {ewp}")
        raw_device = option_value(configuration, "OGChipSelectEditMenu")
        if not raw_device:
            raise ValueError(f"Cannot find OGChipSelectEditMenu in {ewp} [{configuration_name}]")
        device = re.split(r"\s+", raw_device)[0]
        if not re.fullmatch(r"(?:STM32|GD32|APM32)[A-Za-z0-9]+", device):
            raise ValueError(f"Unsupported or unknown MCU '{device}' in {ewp}")
        ddf, macro, loader, cpu, fpu = target_files(device, iar_config)
        exe_path = option_value(configuration, "ExePath") or f"{configuration_name}/Exe"
        out_name = option_value(configuration, "IlinkOutputFile") or f"{ewp.stem}.out"
        out_file = ewp.parent / Path(exe_path.replace("\\", "/")) / out_name
        eww = project_workspaces.get(ewp.resolve())
        result.append(Project(
            name=configuration_name,
            configuration=configuration_name,
            ewp=vscode_path(root, ewp),
            eww=vscode_path(root, eww) if eww else None,
            working_directory=vscode_path(root, project_root),
            out=vscode_path(root, out_file),
            device=device,
            ddf=str(ddf),
            device_macro=str(macro),
            flash_loader=str(loader),
            cpu=cpu,
            fpu=fpu,
        ))
    return result


def find_projects(root: Path, iar_config: Path) -> list[Project]:
    projects: list[Project] = []
    project_workspaces = find_project_workspaces(root)
    for ewp in sorted(root.rglob("*.ewp")):
        if any(part in IGNORED_DIRS for part in ewp.parts):
            continue
        if re.match(r"^(Backup of|Copy of|~)", ewp.name, re.IGNORECASE):
            continue
        projects.extend(read_projects(root, ewp, iar_config, project_workspaces))
    if not projects:
        raise FileNotFoundError(f"No IAR .ewp projects found under: {root}")
    return projects


def make_files(projects: list[Project], iar: Path, modes: set[str]) -> dict[str, dict]:
    iar_build = str(iar / "common" / "bin" / "iarbuild.exe")
    cspy = str(iar / "common" / "bin" / "CSpyBat.exe")
    arm_bin = iar / "arm" / "bin"
    tasks: list[dict] = []
    launches: list[dict] = []
    workspaces: dict[str, dict] = {}

    for project in projects:
        build = f"IAR: Build {project.name}"
        download = f"IAR: Download {project.name} only"
        flash = f"{project.name}: Build + Flash (no debug)"
        if modes & {"debug", "flash"}:
            tasks.append({
                    "label": build,
                    "type": "process",
                    "command": iar_build,
                    "args": [project.ewp, "-build", project.configuration, "-log", "warnings", "-parallel", "4"],
                    "options": {"cwd": project.working_directory},
                    "problemMatcher": [],
                    "group": "build",
                })
        if "flash" in modes:
            tasks.extend([{
                    "label": download,
                    "type": "process",
                    "command": cspy,
                    "args": [
                        str(arm_bin / "armproc.dll"),
                        str(arm_bin / "armstlink.dll"),
                        project.out,
                        "--download_only",
                        "--plugin", str(arm_bin / "armLibsupportUniversal.dll"),
                        "--device_macro", project.device_macro,
                        "--flash_loader", project.flash_loader,
                        "--backend", "--endian=little", f"--cpu={project.cpu}", f"--fpu={project.fpu}",
                        "-p", project.ddf, f"--device={project.device}", "--drv_interface=SWD",
                        "--stlink_reset_strategy=0,2", "--drv_verify_download",
                    ],
                    "options": {"cwd": project.working_directory},
                    "problemMatcher": [],
                    "hide": True,
                }, {
                    "label": flash,
                    "dependsOrder": "sequence",
                    "dependsOn": [build, download],
                    "problemMatcher": [],
                    "group": "build",
                }])

        driver_options = [
            "--crun=disabled", "--endian=little", f"--cpu={project.cpu}", f"--fpu={project.fpu}",
            "-p", project.ddf, "--drv_verify_download", "--semihosting",
            f"--device={project.device}", "--drv_interface=SWD", "--stlink_reset_strategy=0,2",
            "--drv_swo_clock_setup=80000000,0,2000000", "--drv_catch_exceptions=0x000",
            "--drv_debug_ap=0", "--stlink_probe=stlinkv2",
        ]
        common = {
            "type": "cspy", "target": "arm", "program": project.out, "driver": "ST-LINK",
            "workbenchPath": "${command:iar-config.toolchain}", "projectPath": project.ewp,
            "projectConfiguration": project.configuration, "buildBeforeDebugging": "Disabled",
            "driverOptions": driver_options,
        }
        if "debug" in modes:
            launches.append(common | {
                "request": "launch", "name": f"{project.name}: Build + Flash + Debug",
                "stopOnSymbol": "main", "preLaunchTask": build,
                "download": {"extraImages": [], "deviceMacros": [project.device_macro], "flashLoader": project.flash_loader},
            })
        if "attach" in modes:
            launches.append(common | {"request": "attach", "name": f"{project.name}: Attach (no flash)"})
        if "flash" in modes:
            launches.append({
                "type": "node-terminal", "request": "launch", "name": flash,
                "preLaunchTask": flash,
                "command": f'powershell -NoProfile -Command "Write-Host \'{project.name}: firmware downloaded successfully.\'"',
            })
        if project.eww is not None and project.eww not in workspaces:
            workspaces[project.eww] = {
                "configs": {project.ewp: project.configuration},
                "selected": {"path": project.ewp},
            }

    iar_vsc: dict[str, object] = {
        "workbench": {"path": str(iar)},
    }
    if workspaces:
        first_workspace = next(iter(workspaces))
        iar_vsc["workspace"] = {"path": first_workspace}
        iar_vsc["workspaces"] = workspaces

    return {
        "tasks.json": {"version": "2.0.0", "tasks": tasks},
        "launch.json": {"version": "0.2.0", "configurations": launches},
        "iar-vsc.json": iar_vsc,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", default=".", help="Folder containing one or more IAR .ewp projects")
    parser.add_argument("--iar-path", default=str(DEFAULT_IAR), help="IAR Embedded Workbench installation")
    parser.add_argument("--force", action="store_true", help="Replace existing VS Code files")
    parser.add_argument("--dry-run", action="store_true", help="Detect and validate without writing files")
    parser.add_argument("--list-json", action="store_true", help="Print detected configurations as JSON and exit")
    parser.add_argument("--configuration", action="append", dest="configurations", help="Configuration to generate; repeat as needed")
    parser.add_argument("--mode", action="append", choices=("debug", "attach", "flash"), help="Launch mode to generate; repeat as needed")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    iar = Path(args.iar_path).resolve()
    if not root.is_dir():
        parser.error(f"Root folder does not exist: {root}")
    for required in (
        iar / "common" / "bin" / "iarbuild.exe",
        iar / "common" / "bin" / "CSpyBat.exe",
        iar / "arm" / "bin" / "armproc.dll",
        iar / "arm" / "bin" / "armstlink.dll",
        iar / "arm" / "bin" / "armLibsupportUniversal.dll",
    ):
        if not required.is_file():
            raise FileNotFoundError(f"Required IAR file not found: {required}")

    projects = find_projects(root, iar / "arm" / "config")
    if args.list_json:
        print(json.dumps([
            {"name": project.name, "device": project.device, "project": project.ewp}
            for project in projects
        ], ensure_ascii=False))
        return 0
    if args.configurations:
        requested = set(args.configurations)
        known = {project.configuration for project in projects}
        unknown = requested - known
        if unknown:
            raise ValueError("Unknown configuration(s): " + ", ".join(sorted(unknown)))
        projects = [project for project in projects if project.configuration in requested]
    modes = set(args.mode or ("debug", "attach", "flash"))
    files = make_files(projects, iar, modes)
    vscode = root / ".vscode"
    existing = [vscode / name for name in files if (vscode / name).exists()]
    if existing and not args.force and not args.dry_run:
        names = ", ".join(str(path) for path in existing)
        raise FileExistsError(f"Files already exist; use --force to replace them: {names}")

    print("Detected projects: " + ", ".join(project.name for project in projects))
    for project in projects:
        print(f"  {project.name}: {project.device}, configuration {project.configuration}")
    if args.dry_run:
        print(f"Dry run: would create {len(files)} files in {vscode}")
        return 0

    vscode.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        destination = vscode / name
        destination.write_text(json.dumps(data, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")
        print(f"Created {destination}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)

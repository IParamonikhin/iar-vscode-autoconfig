#!/usr/bin/env python3
"""Build a VSIX package without requiring Node.js or vsce."""

from __future__ import annotations

import json
import shutil
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def main() -> None:
    package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    publisher = package["publisher"]
    name = package["name"]
    version = package["version"]
    output = ROOT.parent / f"{publisher}.{name}-{version}.vsix"

    with tempfile.TemporaryDirectory(prefix="iar-vsix-") as temporary:
        stage = Path(temporary)
        extension = stage / "extension"
        extension.mkdir()
        for filename in ("package.json", "extension.js", "new_iar_vscode_config.py"):
            shutil.copy2(ROOT / filename, extension / filename)

        types = ET.Element("Types", xmlns="http://schemas.openxmlformats.org/package/2006/content-types")
        for extension_name, content_type in (
            ("json", "application/json"),
            ("js", "application/javascript"),
            ("py", "text/x-python"),
            ("vsixmanifest", "text/xml"),
        ):
            ET.SubElement(types, "Default", Extension=extension_name, ContentType=content_type)
        ET.ElementTree(types).write(stage / "[Content_Types].xml", encoding="utf-8", xml_declaration=True)

        namespace = "http://schemas.microsoft.com/developer/vsx-schema/2011"
        manifest = ET.Element("PackageManifest", Version="2.0.0", xmlns=namespace)
        metadata = ET.SubElement(manifest, "Metadata")
        ET.SubElement(
            metadata,
            "Identity",
            Language="en-US",
            Id=name,
            Version=version,
            Publisher=publisher,
        )
        ET.SubElement(metadata, "DisplayName").text = package["displayName"]
        ET.SubElement(metadata, "Description").text = package["description"]
        ET.SubElement(metadata, "Categories").text = ",".join(package.get("categories", ["Other"]))
        properties = ET.SubElement(metadata, "Properties")
        ET.SubElement(
            properties,
            "Property",
            Id="Microsoft.VisualStudio.Code.Engine",
            Value=package["engines"]["vscode"],
        )
        installation = ET.SubElement(manifest, "Installation")
        ET.SubElement(installation, "InstallationTarget", Id="Microsoft.VisualStudio.Code")
        ET.SubElement(manifest, "Dependencies")
        assets = ET.SubElement(manifest, "Assets")
        ET.SubElement(
            assets,
            "Asset",
            Type="Microsoft.VisualStudio.Code.Manifest",
            Path="extension/package.json",
            Addressable="true",
        )
        ET.ElementTree(manifest).write(stage / "extension.vsixmanifest", encoding="utf-8", xml_declaration=True)

        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for file in sorted(stage.rglob("*")):
                if file.is_file():
                    archive.write(file, file.relative_to(stage).as_posix())

    print(output)


if __name__ == "__main__":
    main()

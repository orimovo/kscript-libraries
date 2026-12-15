"""Build the offline VSIX from reviewed files, without npm or VS Code."""
import argparse
import json
from pathlib import Path
from xml.sax.saxutils import escape
from zipfile import ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parent
FILES = ("package.json", "extension.js", "lsp.js",
         "language-configuration.json", "syntaxes/kscript.tmLanguage.json")


def files():
    source = ROOT / "vscode"
    metadata = json.loads((source / "package.json").read_text(encoding="utf-8"))
    library = json.loads((ROOT / "kscript.json").read_text(encoding="utf-8"))
    if library["version"] != metadata["version"]:
        raise ValueError("KScript and VS Code package versions must match")
    # VS Code requires the two Open Packaging Convention descriptors.
    yield "[Content_Types].xml", """<?xml version="1.0" encoding="utf-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="vsixmanifest" ContentType="text/xml"/>
  <Default Extension="json" ContentType="application/json"/>
  <Default Extension="js" ContentType="application/javascript"/>
  <Default Extension="md" ContentType="text/markdown"/>
  <Default Extension="txt" ContentType="text/plain"/>
</Types>
"""
    attr = {k: escape(v, {'"': '&quot;'}) for k, v in metadata.items() if isinstance(v, str)}
    yield "extension.vsixmanifest", f"""<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011">
  <Metadata>
    <Identity Language="en-US" Id="{attr['name']}" Publisher="{attr['publisher']}" Version="{attr['version']}"/>
    <DisplayName>{attr['displayName']}</DisplayName>
    <Description xml:space="preserve">{attr['description']}</Description>
    <Categories>{', '.join(metadata['categories'])}</Categories>
    <Properties>
      <Property Id="Microsoft.VisualStudio.Code.Engine" Value="{metadata['engines']['vscode']}"/>
      <Property Id="Microsoft.VisualStudio.Code.ExtensionKind" Value="workspace"/>
    </Properties>
  </Metadata>
  <Installation><InstallationTarget Id="Microsoft.VisualStudio.Code"/></Installation>
  <Dependencies/>
  <Assets>
    <Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true"/>
    <Asset Type="Microsoft.VisualStudio.Services.Content.Details" Path="extension/README.md" Addressable="true"/>
    <Asset Type="Microsoft.VisualStudio.Services.Content.License" Path="extension/LICENSE.txt" Addressable="true"/>
  </Assets>
</PackageManifest>
"""
    for name in FILES:
        yield "extension/" + name, (source / name).read_text(encoding="utf-8")
    yield "extension/README.md", (ROOT / "README.md").read_text(encoding="utf-8")
    yield "extension/LICENSE.txt", (ROOT / "LICENSE").read_text(encoding="utf-8")


def build(output):
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "w") as archive:
        # Stored entries and fixed metadata keep bytes identical across OS and zlib versions.
        for name, content in files():
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, content.encode("utf-8"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    build(parser.parse_args().output)

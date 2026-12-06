"""Build shareable Infomaniak and Windows packages for the sync preview."""
import argparse
from hashlib import sha256
from pathlib import Path, PurePosixPath
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
SERVER_FILES = (
    "README.md",
    "private/.htaccess",
    "private/config.example.php",
    "private/database.php",
    "private/install.php",
    "private/schema.sql",
    "private/shared_data.php",
    "private/trial.php",
    "public/.htaccess",
    "public/.user.ini",
    "public/sync.php",
)
NODE_FILES = ("README.md", "package.json", "server.mjs", "store.mjs")
LAUNCHER = r"""@echo off
cd /d "%~dp0"
start "" "%~dp0AST-Verwaltung.exe" --data-dir "%LOCALAPPDATA%\AST-Sync-Vorschau-%~1"
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--windows", type=Path, help="local PyInstaller onedir build")
    parser.add_argument("--node", action="store_true", help="package the Node.js server")
    args = parser.parse_args()
    if args.windows and not (args.windows / "AST-Verwaltung.exe").is_file():
        parser.error("Windows build not found")
    args.output.mkdir(parents=True, exist_ok=True)

    if args.node:
        server = args.output / "AST-Infomaniak-Node-Sync.zip"
        with ZipFile(server, "w", ZIP_DEFLATED) as archive:
            for name in NODE_FILES:
                archive.write(ROOT / "sync_node" / name, name)
    else:
        server = args.output / "AST-Infomaniak-Sync.zip"
        with ZipFile(server, "w", ZIP_DEFLATED) as archive:
            for name in SERVER_FILES:
                archive.write(ROOT / "server_sync" / name, PurePosixPath("server_sync", name))
    packages = [server]

    if args.windows:
        desktop = args.output / "AST-Verwaltung-Sync-Vorschau-Windows.zip"
        with ZipFile(desktop, "w", ZIP_DEFLATED) as archive:
            for file in sorted(args.windows.rglob("*")):
                relative = file.relative_to(args.windows)
                if file.is_file() and (relative == Path("AST-Verwaltung.exe")
                                       or relative.parts[0] == "_internal"):
                    archive.write(file, PurePosixPath("AST-Sync-Vorschau", *relative.parts))
            for workplace in ("A", "B"):
                archive.writestr(f"AST-Sync-Vorschau/Testplatz {workplace}.bat",
                                 LAUNCHER.replace("%~1", workplace).replace("\n", "\r\n"))
        packages.append(desktop)

    checksums = []
    for path in packages:
        with ZipFile(path) as archive:
            if archive.testzip() is not None:
                raise SystemExit(f"Defektes Archiv: {path}")
        with path.open("rb") as source:
            digest = sha256()
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
        checksums.append(f"{digest.hexdigest()}  {path.name}")
        print(path)
    (args.output / "SHA256SUMS.txt").write_text("\n".join(checksums) + "\n", encoding="ascii")


if __name__ == "__main__":
    main()

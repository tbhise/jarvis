"""Produce a release build: dashboard -> icon -> version resource -> exe.

    python build.py                # everything
    python build.py --skip-dashboard   # reuse dashboard/dist as it stands

Deliberately a script rather than a document full of steps: the four stages
have to happen in this order (the exe bundles the dashboard, and the version
resource has to exist before PyInstaller reads the spec), and a README that
says so is a README that eventually lies.

The installer is a separate, later step - see installer.iss.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from core.branding import (  # noqa: E402
    COPYRIGHT,
    DESCRIPTION,
    PRODUCT_NAME,
    PUBLISHER,
    VERSION,
    VERSION_TUPLE,
    write_ico,
)

VERSION_FILE = _PROJECT_ROOT / "version_info.txt"
DIST_DIR = _PROJECT_ROOT / "dist" / PRODUCT_NAME

# The Windows VERSIONINFO resource - what right-click -> Properties -> Details
# shows, and what the installer's version check reads.
_VERSION_TEMPLATE = """\
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={version_tuple},
    prodvers={version_tuple},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '040904B0',
        [StringStruct('CompanyName', {publisher!r}),
         StringStruct('FileDescription', {description!r}),
         StringStruct('FileVersion', {version!r}),
         StringStruct('InternalName', {product!r}),
         StringStruct('LegalCopyright', {copyright!r}),
         StringStruct('OriginalFilename', {filename!r}),
         StringStruct('ProductName', {product!r}),
         StringStruct('ProductVersion', {version!r})])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def _run(command: list[str], *, cwd: Path | None = None) -> None:
    printable = " ".join(command)
    print(f"\n>>> {printable}")
    # shell=False throughout: every argument here is code-controlled.
    result = subprocess.run(command, cwd=cwd, shell=False)  # noqa: S603
    if result.returncode != 0:
        raise SystemExit(f"Failed ({result.returncode}): {printable}")


def write_version_info(target: Path = VERSION_FILE) -> Path:
    """Generate the VERSIONINFO resource from core/branding.py."""
    target.write_text(
        _VERSION_TEMPLATE.format(
            version_tuple=VERSION_TUPLE,
            version=VERSION,
            product=PRODUCT_NAME,
            publisher=PUBLISHER,
            description=DESCRIPTION,
            copyright=COPYRIGHT,
            filename=f"{PRODUCT_NAME}.exe",
        ),
        encoding="utf-8",
    )
    print(f"Version resource -> {target} ({VERSION})")
    return target


def build_dashboard() -> None:
    """`npm ci` when there is a lockfile to honour, else `npm install`."""
    dashboard = _PROJECT_ROOT / "dashboard"
    npm = shutil.which("npm")
    if npm is None:
        raise SystemExit("npm was not found on PATH - install Node.js first.")

    install = "ci" if (dashboard / "package-lock.json").is_file() else "install"
    _run([npm, install], cwd=dashboard)
    _run([npm, "run", "build"], cwd=dashboard)

    if not (dashboard / "dist" / "index.html").is_file():
        raise SystemExit("Dashboard build produced no dist/index.html.")


def build_exe(*, clean: bool) -> None:
    command = [sys.executable, "-m", "PyInstaller", "Friday.spec", "--noconfirm"]
    if clean:
        command.append("--clean")
    _run(command, cwd=_PROJECT_ROOT)


def verify() -> None:
    """Fail loudly here rather than at the user's first launch."""
    exe = DIST_DIR / f"{PRODUCT_NAME}.exe"
    problems: list[str] = []

    if not exe.is_file():
        problems.append(f"missing {exe}")
    # _internal is PyInstaller 6+; older versions put data beside the exe.
    roots = [DIST_DIR / "_internal", DIST_DIR]
    for required in ("config", "dashboard/dist/index.html"):
        if not any((root / required).exists() for root in roots):
            problems.append(f"missing bundled {required}")

    if problems:
        raise SystemExit("Build looks incomplete:\n  - " + "\n  - ".join(problems))

    size_mb = sum(f.stat().st_size for f in DIST_DIR.rglob("*") if f.is_file()) / 1e6
    print(f"\nBuilt {exe}")
    print(f"Bundle size: {size_mb:.0f} MB")
    print(f"\n  RUN THIS:  {exe}")
    # PyInstaller leaves an intermediate Friday.exe in build/ that has no
    # _internal/ beside it, so launching that one dies with "Failed to load
    # Python DLL ... python313.dll". Easy to pick by mistake; say so here.
    print(f"  NOT:       {_PROJECT_ROOT / 'build' / PRODUCT_NAME / f'{PRODUCT_NAME}.exe'}")
    print("             (build/ is PyInstaller scratch - not a runnable app)")
    print("\nNext: compile installer.iss with Inno Setup to produce FridaySetup.exe")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=f"Build {PRODUCT_NAME} {VERSION}.")
    parser.add_argument(
        "--skip-dashboard", action="store_true", help="Reuse dashboard/dist as it stands."
    )
    parser.add_argument(
        "--clean", action="store_true", help="Discard PyInstaller's cached build."
    )
    args = parser.parse_args(argv)

    print(f"Building {PRODUCT_NAME} {VERSION}")

    if not args.skip_dashboard:
        build_dashboard()

    write_ico()
    write_version_info()
    build_exe(clean=args.clean)
    verify()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

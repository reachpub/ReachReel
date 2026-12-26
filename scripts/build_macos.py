"""Build a local Apple Silicon Studio app and drag-to-install disk image."""
from __future__ import annotations

import argparse
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "ReachReel"
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]


def run(*args: str | Path, capture: bool = False) -> str:
    result = subprocess.run(args, cwd=ROOT, check=True, stdout=subprocess.PIPE if capture else None,
                            text=True, encoding="utf-8", errors="replace", timeout=900)
    return result.stdout or ""


def resolve_library(binary: Path, dependency: str) -> Path:
    if dependency.startswith("@rpath/"):
        paths = re.findall(r"^\s+path (.+?) \(offset", run("otool", "-l", binary, capture=True), re.MULTILINE)
        for path in paths:
            candidate = Path(path.replace("@loader_path", str(binary.parent))) / Path(dependency).name
            if candidate.is_file():
                return candidate
    elif dependency.startswith("@loader_path/"):
        return binary.parent / dependency.removeprefix("@loader_path/")
    elif dependency.startswith("/"):
        return Path(dependency)
    raise ValueError(f"Unresolved library reference: {dependency}")


def bundle_ffmpeg(source: Path, dest: Path) -> None:
    """Relocate Homebrew's full FFmpeg and its transitive dylibs into one directory."""
    dest.mkdir()
    pending = deque([source / "ffmpeg", source / "ffprobe"])
    included: dict[str, Path] = {}
    while pending:
        binary = pending.popleft()
        target = dest / binary.name
        if binary.name in included:
            if included[binary.name] != binary.resolve():
                raise ValueError(f"Conflicting library names: {binary.name}")
            continue
        included[binary.name] = binary.resolve()
        shutil.copyfile(binary, target)
        target.chmod(0o755)
        changes = []
        for line in run("otool", "-L", binary, capture=True).splitlines()[1:]:
            dependency = line.strip().split(" (", 1)[0]
            if dependency.startswith(("/usr/lib/", "/System/Library/")):
                continue
            if dependency == "@rpath/" + binary.name:
                continue
            lib = resolve_library(binary, dependency)
            if lib.resolve() != binary.resolve():
                if dependency != "@loader_path/" + lib.name:
                    changes.extend(["-change", dependency, "@loader_path/" + lib.name])
                pending.append(lib)
        if binary.suffix == ".dylib":
            changes.extend(["-id", "@loader_path/" + binary.name])
        if changes:
            run("install_name_tool", *changes, target)
        run("codesign", "--force", "--sign", "-", target)
    filters = run(dest / "ffmpeg", "-hide_banner", "-filters", capture=True)
    if "subtitles" not in filters:
        raise ValueError("The bundled FFmpeg needs libass.")
    run(dest / "ffprobe", "-version", capture=True)


def bundle_python(dest: Path, scratch: Path, offline: bool) -> None:
    base = Path(sys.base_prefix)
    if sys.version_info[:2] != (3, 12) or not (base / "bin/python3.12").is_file():
        raise ValueError("Use a standalone CPython 3.12 environment.")
    ignored = shutil.ignore_patterns("__pycache__", "*.pyc", "site-packages", "include", "test", "tests")
    shutil.copytree(base / "lib/python3.12", dest / "lib/python3.12", symlinks=True, ignore=ignored)
    (dest / "bin").mkdir()
    executable = dest / "bin/python3.12"
    shutil.copy2(base / "bin/python3.12", executable)
    for lib in (base / "lib").glob("libpython3.12*.dylib"):
        shutil.copy2(lib, dest / "lib" / lib.name)
    packages = dest / "lib/python3.12/site-packages"
    requirements = scratch / "requirements.txt"
    flags = ["--offline"] if offline else []
    run("uv", "build", "--wheel", *flags, "--out-dir", scratch)
    run("uv", "export", "--frozen", "--no-dev", "--no-emit-project", "--no-hashes", *flags,
        "--output-file", requirements)
    wheel, = scratch.glob("reachreel-*.whl")
    run("uv", "pip", "install", "--no-deps", "--target", packages, "--python", sys.executable,
        *flags, "-r", requirements, wheel)
    for path in packages.glob("*.pth"):
        if "editable" in path.name:
            raise ValueError(f"Editable project found in the runtime: {path.name}")
    run(executable, "-I", "-B", "-c", "import reachreel.server.desktop, cv2, mlx.core, numpy, apcore_kit")


def application_icon(dest: Path, scratch: Path) -> None:
    iconset = scratch / "ReachReel.iconset"
    iconset.mkdir()
    png = scratch / "logo.png"
    run("sips", "-s", "format", "png", "-z", "1024", "1024", ROOT / "docs/assets/logo.svg", "--out", png)
    for size in (16, 32, 128, 256, 512):
        for scale, suffix in ((1, ""), (2, "@2x")):
            pixels = str(size * scale)
            run("sips", "-z", pixels, pixels, png, "--out", iconset / f"icon_{size}x{size}{suffix}.png",
                capture=True)
    run("iconutil", "-c", "icns", iconset, "-o", dest / "ReachReel.icns")


def build(output: Path, ffmpeg: Path, offline: bool) -> None:
    app = output / f"{NAME}.app"
    contents = app / "Contents"
    resources = contents / "Resources"
    binary = contents / "MacOS" / NAME
    binary.parent.mkdir(parents=True)
    resources.mkdir()
    info = {
        "CFBundleExecutable": NAME, "CFBundleIconFile": "ReachReel.icns", "CFBundleName": NAME, "CFBundleDisplayName": "ReachReel Studio",
        "CFBundleIdentifier": "com.reachpub.reachreel", "CFBundleVersion": VERSION,
        "CFBundleShortVersionString": VERSION, "CFBundlePackageType": "APPL", "LSMinimumSystemVersion": "14.0",
        "LSMultipleInstancesProhibited": True, "NSHighResolutionCapable": True,
        "NSMicrophoneUsageDescription": (
            "ReachReel Studio uses the microphone to record your voice sample locally for voice cloning."
        ),
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
    }
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    run("swiftc", "-target", "arm64-apple-macos14.0", "-O", "-o", binary, ROOT / "desktop/macos/ReachReel.swift")
    with tempfile.TemporaryDirectory(dir=output) as scratch:
        application_icon(resources, Path(scratch))
        bundle_python(resources / "python", Path(scratch), offline)
    bundle_ffmpeg(ffmpeg, resources / "bin")
    for path in ("LICENSE", "NOTICE"):
        shutil.copyfile(ROOT / path, resources / path)
    run("xattr", "-cr", app)
    run("codesign", "--force", "--sign", "-", app)
    run("codesign", "--verify", "--deep", "--strict", app)


def create_image(output: Path) -> None:
    image = output / f"ReachReel-{VERSION}-macOS-arm64.dmg"
    run("codesign", "--verify", "--deep", "--strict", output / f"{NAME}.app")
    with tempfile.TemporaryDirectory(dir=output) as scratch:
        folder = Path(scratch)
        run("ditto", output / f"{NAME}.app", folder / f"{NAME}.app")
        (folder / "Applications").symlink_to("/Applications")
        run("hdiutil", "create", "-volname", "ReachReel Studio", "-srcfolder", folder,
            "-format", "UDZO", "-ov", image)
    run("hdiutil", "verify", image)
    print(image)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--ffmpeg", type=Path, default=Path("/opt/homebrew/opt/ffmpeg-full/bin"))
    parser.add_argument("--offline", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--image-only", action="store_true", help="Package the existing built application.")
    mode.add_argument("--app-only", action="store_true")
    args = parser.parse_args()
    if sys.platform != "darwin" or platform.machine() != "arm64":
        parser.error("Building this package requires an Apple Silicon Mac.")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if not args.image_only:
        build(output, args.ffmpeg, args.offline)
    if not args.app_only:
        create_image(output)


if __name__ == "__main__":
    main()

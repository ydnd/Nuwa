"""Build the single, per-user Windows installer from the current desktop build."""
import ast
import hashlib
import importlib.metadata as metadata
from pathlib import Path, PureWindowsPath
import re
import subprocess
import sys
import tempfile
import tomllib
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / ".lab"
NSIS = "nsis-3.13"
URL = f"https://downloads.sourceforge.net/project/nsis/NSIS%203/3.13/{NSIS}.zip"
CHECKSUM = "ba63dffc4410ee89193e1cb5a41989991bd77c61068da17e3156d136b7b0b3d8"
OUTPUT = ROOT / "results" / "release" / "Nuwa-Setup-x64.exe"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def compiler():
    archive = LAB / (NSIS + ".zip")
    if not archive.exists():
        print("Downloading the pinned NSIS compiler", flush=True)
        with urllib.request.urlopen(URL, timeout=90) as response:
            data = response.read(8 * 1024 * 1024)
        if hashlib.sha256(data).hexdigest() != CHECKSUM:
            raise ValueError("Unexpected compiler archive. See the offline setup instructions.")
        archive.write_bytes(data)
    if digest(archive) != CHECKSUM:
        raise ValueError("NSIS archive checksum mismatch")
    with zipfile.ZipFile(archive) as z:
        for name in z.namelist():
            if name.split("/")[1] in {"Bin", "Include", "Stubs", "Contrib", "Plugins", "COPYING"}:
                z.extract(name, LAB)
    return LAB / NSIS / "Bin" / "makensis.exe"


def checked_name(name):
    path = PureWindowsPath(name)
    if (not path.name or path.anchor or ".." in path.parts or
            any(c in str(path) for c in '$"*:<>?|\r\n')):
        raise ValueError(f"Unsafe setup path: {name!r}")
    return path


def is_notice(name):
    lower = name.casefold()
    if lower.startswith("haarcascade_license_plate_") and lower.endswith(".xml"):
        return False
    return any(label in lower for label in ("license", "licence", "notice", "copying", "copyright"))


def pdfium_notices(dist, bundled_dll):
    """Keep the wheel's native notices, including files such as icu.txt."""
    import base64
    files = list(dist.files or ())
    libraries = [p for p in files if p.as_posix() == "pypdfium2_raw/pdfium.dll"]
    if len(libraries) != 1 or digest(bundled_dll) != digest(Path(dist.locate_file(libraries[0]))):
        raise ValueError("Cannot match bundled PDFium to the installed wheel")
    notices = {}
    for item in files:
        names = item.parts
        if len(names) < 3 or not names[0].endswith(".dist-info") or names[1] != "licenses":
            continue
        target = checked_name("/".join(names[2:]))
        source = Path(dist.locate_file(item))
        if target in notices or source.is_symlink() or not source.is_file():
            raise ValueError("Missing or duplicate pypdfium2 notice")
        record = item.hash
        if not record or record.mode != "sha256":
            raise ValueError("Missing pypdfium2 notice checksum")
        encoded = base64.urlsafe_b64encode(bytes.fromhex(digest(source))).rstrip(b"=").decode("ascii")
        if encoded != record.value:
            raise ValueError("pypdfium2 notice differs from wheel RECORD")
        notices[target] = source
    required = {"LICENSES/Apache-2.0.txt", "LICENSES/BSD-3-Clause.txt",
                "data/windows_x64/BUILD_LICENSES/pdfium.txt",
                "data/windows_x64/BUILD_LICENSES/pdfium-binaries.txt"}
    if not required.issubset({p.as_posix() for p in notices}):
        raise ValueError("Missing PDFium licenses for Windows x64")
    return notices


GEOS_VERSION = "3.14.1"
GEOS_SOURCE = f"geos-{GEOS_VERSION}.tar.bz2"
GEOS_SHA256 = "3c20919cda9a505db07b5216baa980bacdaa0702da715b43f176fb07eff7e716"


def video_plugin(name):
    return bool(re.fullmatch(r"opencv_videoio_ffmpeg[\w-]*\.dll", name, re.I))


def geos_dist_paths():
    from shapely import geos_version_string
    if geos_version_string != GEOS_VERSION:
        raise ValueError("GEOS source version mismatch. Use the pinned Windows release wheel.")
    return [p for p in metadata.distribution("shapely").files or ()
            if p.name.lower().startswith("geos") and p.suffix.lower() == ".dll"]


def verify_release_files(files):
    """Check actual payloads, including the installed output on a clean runner."""
    def require(name, expected=None):
        p = files.get(PureWindowsPath(name))
        if p is None or not p.is_file() or (expected and digest(p) != expected):
            raise ValueError(f"Missing or mismatched release component: {name}")
        return p

    for path in files:
        if path.name.casefold() == "directml.dll" or video_plugin(path.name):
            raise ValueError(f"Unexpected runtime in CPU distribution: {path.name}")
    core = "PaperWordEngine/_internal/"
    binary = require(core + "pypdfium2_raw/pdfium.dll")
    pdfium = pdfium_notices(metadata.distribution("pypdfium2"), binary)
    for name, original in pdfium.items():
        require(PureWindowsPath("ThirdParty/pypdfium2") / name, digest(original))
    require("ThirdParty/shapely/" + GEOS_SOURCE, GEOS_SHA256)
    geos = geos_dist_paths()
    if len(geos) < 2:
        raise ValueError("Cannot identify the GEOS and GEOS C libraries")
    for item in geos:
        require(core + item.as_posix(), digest(Path(metadata.distribution("shapely").locate_file(item))))
    ort = metadata.distribution("onnxruntime")
    runtime = "onnxruntime/capi/onnxruntime.dll"
    require(core + runtime, digest(Path(ort.locate_file(runtime))))
    require("ThirdParty/onnxruntime/Privacy.md", digest(Path(ort.locate_file("onnxruntime/Privacy.md"))))
    for name in ("ComponentNotices.txt", "RapidAI-LICENSE.txt"):
        require("ThirdParty/" + name, digest(ROOT / "desktop" / name))
    for name in ("privacy.md", "code-signing.md"):
        require("docs/" + name, digest(ROOT / "docs" / name))
    for name in ("LICENSE.txt", "THIRD_PARTY.md", "ThirdParty/inventory.txt", "ThirdParty/Python-LICENSE.txt",
                 "ThirdParty/NSIS.txt", "女娲.exe", "PaperWordUI.dll", "PaperWordEngine/PaperWordEngine.exe"):
        require(name)
    for package, label in [("shapely", "LICENSE_GEOS"), ("onnxruntime", "ThirdPartyNotices.txt"),
                           ("onnxruntime", "LICENSE"), ("opencv-python", "LICENSE-3RD-PARTY.txt")]:
        if not any(k.parent == PureWindowsPath("ThirdParty", package)
                   and k.name.casefold().endswith("-" + label.casefold()) for k in files):
            raise ValueError(f"Missing {package} notice {label}")
    print(f"Verified {len(pdfium)} PDFium notices, CPU runtime, policies and GEOS {GEOS_VERSION}")


def check_installed(folder):
    base = Path(folder).resolve(strict=True)
    verify_release_files({PureWindowsPath(p.relative_to(base)): p
                          for p in base.rglob("*") if p.is_file()})


def payload(app, work):
    from paperword import languages, scanmath16, vision
    files = {}
    def put(dest, src, expected=None):
        key = checked_name(dest)
        if key in files or not src.is_file() or src.is_symlink():
            raise ValueError(f"Missing, linked or duplicate file: {src}")
        if expected and digest(src) != expected:
            raise ValueError(f"Checksum mismatch: {src.name}")
        files[key] = src.resolve()

    for filename in ("女娲.exe", "PaperWordUI.dll"):
        put(filename, app / filename)
    put("使用说明.txt", ROOT / "desktop/使用说明.txt")
    put("LICENSE.txt", ROOT / "LICENSE")
    put("THIRD_PARTY.md", ROOT / "THIRD_PARTY.md")
    # The frozen runtime manifest is authoritative. Never glob a working directory.
    toc = LAB / "pw18build/PaperWordEngine/COLLECT-00.toc"
    entries = ast.literal_eval(toc.read_text(encoding="utf8"))[0]
    engine = app / "PaperWordEngine"
    for name, _, kind in entries:
        path = checked_name(name)
        if video_plugin(path.name):
            continue  # Nuwa uses still images only.
        if path.suffix.lower() in (".pdf", ".doc", ".docx", ".paperword", ".ps1", ".xlsx", ".lnk"):
            if path.as_posix() != "docx/templates/default.docx":
                raise ValueError(f"Unexpected document in runtime: {name}")
        dest = Path("PaperWordEngine")
        if kind != "EXECUTABLE":
            dest /= "_internal"
        put(dest / name, app / dest / name)
    if PureWindowsPath("PaperWordEngine/PaperWordEngine.exe") not in files:
        raise ValueError("The engine has not been built")
    pdfium = engine / "_internal/pypdfium2_raw/pdfium.dll"
    if PureWindowsPath(pdfium.relative_to(app)) not in files:
        raise ValueError("Expected the PDFium runtime in the frozen application")
    for dest, source in pdfium_notices(metadata.distribution("pypdfium2"), pdfium).items():
        put(PureWindowsPath("ThirdParty/pypdfium2") / dest, source)
    models = engine / "_internal/models"
    for name, sha in languages.MODELS.values():
        put((models / name).relative_to(app), models / name, sha)
    for name, sha in [
        ("PP-OCRv6_rec_tiny.onnx", "e16e242de5937ad92609223f19bc2aff3727ee40b095f996907c24749bad251b"),
        ("en_PP-OCRv5_rec_mobile.onnx", "c3461add59bb4323ecba96a492ab75e06dda42467c9e3d0c18db5d1d21924be8"),
    ]:
        if (models / name).exists():
            put((models / name).relative_to(app), models / name, sha)
    for folder in (vision.LAYOUT, vision.MATH):
        if (models / folder).is_dir():
            for name, sha in vision.FILES.items():
                if (name == "inference.onnx") == (folder == vision.LAYOUT):
                    path = models / folder / name
                    put(path.relative_to(app), path, sha)
    base = scanmath16.directory()
    if not base.exists():
        base = app / "FormulaModels"
    if base.is_dir():
        for name, sha in scanmath16.HASHES.items():
            put(Path("FormulaModels") / name, base / name, sha)
    put("ThirdParty/RapidAI-LICENSE.txt", ROOT / "desktop/RapidAI-LICENSE.txt")
    put("ThirdParty/Python-LICENSE.txt", Path(sys.base_prefix) / "LICENSE.txt")
    put("ThirdParty/NSIS.txt", LAB / NSIS / "COPYING")
    for name in ("code-signing.md", "privacy.md"):
        put("docs/" + name, ROOT / "docs" / name)
    put("ThirdParty/ComponentNotices.txt", ROOT / "desktop/ComponentNotices.txt")
    put("ThirdParty/onnxruntime/Privacy.md",
        Path(metadata.distribution("onnxruntime").locate_file("onnxruntime/Privacy.md")))
    put("ThirdParty/shapely/" + GEOS_SOURCE, LAB / GEOS_SOURCE, GEOS_SHA256)
    info = ["Build environment (includes development tools)"]
    for dist in sorted(metadata.distributions(), key=lambda p: p.name.lower()):
        info.append(f"{dist.name} {dist.version}")
        if dist.name.casefold() == "pypdfium2":
            continue  # Verified against the packaged DLL above.
        for i, item in enumerate(dist.files or ()):
            if ".." in item.parts or item.suffix.lower() in (".py", ".pyc", ".pyd"):
                continue
            if is_notice(item.name):
                source = Path(dist.locate_file(item))
                if source.is_file():
                    put(f"ThirdParty/{dist.name}/{i}-{item.name}", source)
    info.append("\nModel files (SHA-256)")
    for name, source in files.items():
        if source.suffix == ".onnx" or source.name == "tokenizer.json":
            info.append(f"{digest(source)}  {name}")
    inventory = work / "inventory.txt"
    inventory.write_text("\n".join(info), encoding="utf-8-sig")
    put("ThirdParty/inventory.txt", inventory)
    verify_release_files(files)
    return files


def instructions(files, work):
    install, remove, dirs = [], [], set()
    folder = None
    for dest, src in sorted(files.items(), key=lambda t: (str(t[0].parent), str(t[0]))):
        if dest.parent != folder:
            folder = dest.parent
            suffix = "" if not folder.parts else "\\" + str(folder)
            install.append(f'SetOutPath "$INSTDIR{suffix}"')
        escaped = str(src).replace("$", "$$")
        install.append(f'File "/oname={dest.name}" "{escaped}"')
        remove.append(f'Delete "$INSTDIR\\{dest}"')
        dirs.update(p for p in dest.parents if p.parts)
    for folder in sorted(dirs, key=lambda p: (-len(p.parts), str(p))):
        remove.append(f'RMDir "$INSTDIR\\{folder}"')
    for name, lines in (("install", install), ("remove", remove)):
        (work / (name + ".nsh")).write_text("\n".join(lines)+"\n", encoding="utf-8-sig")


def version_labels(version):
    """Map the package version to the product label and numeric Windows resource."""
    match = re.fullmatch(r"(\d+\.\d+\.\d+)(?:b([1-9]\d*))?", version)
    if not match:
        raise ValueError("Expected a release or beta version")
    base, beta = match.groups()
    if beta is None:
        return f"v{base}", f"{base}.65535"
    if int(beta) >= 65535:
        raise ValueError("Beta build number exceeds the Windows version range")
    suffix = "" if beta == "1" else f" {beta}"
    return f"v{base} beta{suffix}", f"{base}.{beta}"


def main():
    app = ROOT / "results/windows-x64"
    if (ROOT / "results/phase18/windows-x64").is_dir():
        app = ROOT / "results/phase18/windows-x64"
    if not (app / "女娲.exe").is_file():
        raise SystemExit("Build the Windows desktop app with -Setup -Languages first.")
    version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf8"))["project"]["version"]
    version, numeric = version_labels(version)
    # Refuse stale application builds even when running this module directly.
    from ctypes import windll, byref, c_uint, c_void_p, create_string_buffer, cast, POINTER, c_uint32
    binary = str(app / "女娲.exe")
    size = windll.version.GetFileVersionInfoSizeW(binary, None)
    data = create_string_buffer(size)
    ptr, length = c_void_p(), c_uint()
    if (not size or not windll.version.GetFileVersionInfoW(binary, 0, size, data)
        or not windll.version.VerQueryValueW(data, "\\", byref(ptr), byref(length)) or length.value < 16):
        raise ValueError("Cannot read the desktop version.")
    ms, ls = cast(ptr, POINTER(c_uint32))[2:4]
    if (ms >> 16, ms & 65535, ls >> 16, ls & 65535) != tuple(map(int, numeric.split("."))):
        raise ValueError("Desktop version differs from pyproject.toml. Rebuild the desktop app first.")
    from desktop.release_assets import prepare, geos_source
    prepare(geos_source())
    exe = compiler()
    OUTPUT.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=LAB) as temp:
        work = Path(temp).resolve()
        files = payload(app, work)
        instructions(files, work)
        size = sum((p.stat().st_size + 4095)//4096 * 4 for p in files.values()) + 1024
        print(f"Bundling {len(files)} files ({size//1024} MiB)", flush=True)
        defines = dict(WORK=work, ICO=LAB/"PaperWord.ico", VERSION=version,
                       NUMERIC=numeric, SIZE=size)
        # Inherit the release directory's permissions. The temp directory is private.
        part = OUTPUT.with_suffix(".partial")
        defines["OUTPUT"] = part
        try:
            subprocess.run([str(exe), "/V2", "/NOCONFIG", "/INPUTCHARSET", "UTF8",
                            *(f"/D{k}={v}" for k,v in defines.items()),
                            str(ROOT / "desktop/nuwa.nsi")], check=True, cwd=ROOT)
            part.replace(OUTPUT)
        finally:
            part.unlink(missing_ok=True)
    print(OUTPUT, OUTPUT.stat().st_size, "bytes")
    print("SHA256", digest(OUTPUT))


if __name__ == "__main__":
    main()

"""Verify the inputs for the full offline Windows distribution."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import time

from desktop.make_setup import CHECKSUM, LAB, NSIS, URL, GEOS_SOURCE, GEOS_SHA256, digest
from paperword import languages, scanmath16, vision

EXTRA = {
    "en_PP-OCRv5_rec_mobile.onnx": "c3461add59bb4323ecba96a492ab75e06dda42467c9e3d0c18db5d1d21924be8",
    "PP-OCRv6_rec_tiny.onnx": "e16e242de5937ad92609223f19bc2aff3727ee40b095f996907c24749bad251b",
}


def geos_source():
    return LAB / GEOS_SOURCE, GEOS_SHA256, ("https://download.osgeo.org/geos/" + GEOS_SOURCE,)


def inputs():
    yield geos_source()
    archive = LAB / (NSIS + ".zip")
    yield archive, CHECKSUM, (URL, URL.replace("downloads.", "master.dl."))
    models = LAB / "models"
    for name, checksum in [*languages.MODELS.values(), *EXTRA.items()]:
        base = languages.BASE.replace("PP-OCRv5/", "PP-OCRv6/") if "OCRv6" in name else languages.BASE
        yield models / name, checksum, (base + name, base.replace("www.modelscope.cn", "modelscope.cn") + name)
    for name, checksum in scanmath16.HASHES.items():
        url = "https://github.com/RapidAI/RapidLaTeXOCR/releases/download/v0.0.0/" + name
        yield LAB / "formula16" / name, checksum, (url,)
    sources = {
        vision.LAYOUT: "PaddlePaddle/PP-DocLayoutV4_onnx/resolve/beb3488e0d7f3a3610d5dc9c2277de8fbdf40d1c/",
        vision.MATH: "strangelab/pix2text-mfr-1.5-onnx-cache/resolve/7b65184e1789147506b8e18e1ccad7ccaaed7cc3/",
    }
    for name, checksum in vision.FILES.items():
        folder = vision.LAYOUT if name == "inference.onnx" else vision.MATH
        url = "https://huggingface.co/" + sources[folder] + name
        yield models / folder / name, checksum, (url, url + "?download=true")


def prepare(item):
    dest, expected, urls = item
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        if dest.is_symlink() or not dest.is_file() or digest(dest) != expected:
            raise ValueError(f"Unexpected existing input: {dest.name}")
        return
    with TemporaryDirectory(dir=dest.parent) as tmp:
        part = Path(tmp) / "download"
        for attempt in range(4):
            if attempt:
                time.sleep(2 ** attempt)
            result = subprocess.run([
                "curl.exe", "-q", "--silent", "--fail", "--location", "--proto", "=https",
                "--proto-redir", "=https", "--connect-timeout", "20", "--max-time", "180",
                "--max-filesize", str(200 * 1024 * 1024), "--output", str(part), urls[attempt % len(urls)]
            ])
            if result.returncode == 0 and digest(part) == expected:
                part.replace(dest)
                print("Verified", dest.name, flush=True)
                return
        raise RuntimeError(f"Download or SHA-256 verification failed for {dest.name}")


if __name__ == "__main__":
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(prepare, inputs()))
    except Exception as error:
        detail = str(error) if isinstance(error, (RuntimeError, ValueError)) else type(error).__name__
        print(f"::error title=Release inputs::{detail}")
        raise

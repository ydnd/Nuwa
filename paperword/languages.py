"""Optional local PP-OCR recognition profiles. Downloads require an explicit setup command."""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

# RapidAI/RapidOCR, ONNX PP-OCRv5 mobile. The ch dictionary also covers Japanese.
MODELS = {
    "ja": ("ch_PP-OCRv5_rec_mobile.onnx", "5825fc7ebf84ae7a412be049820b4d86d77620f204a041697b0494669b1742c5"),
    "ru": ("eslav_PP-OCRv5_rec_mobile.onnx", "08705d6721849b1347d26187f15a5e362c431963a2a62bfff4feac578c489aab"),
    "ko": ("korean_PP-OCRv5_rec_mobile.onnx", "cd6e2ea50f6943ca7271eb8c56a877a5a90720b7047fe9c41a2e541a25773c9b"),
}
FONTS = {"zh": "宋体", "ja": "Meiryo", "ru": "Arial", "ko": "Malgun Gothic"}
BASE = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/rec/"


def validate(language, recognizer=None, fast_recognizer=None):
    if language != "auto" and language not in FONTS:
        raise ValueError("无效的 OCR 语言 (auto, zh, ja, ru, ko)")
    if language != "zh" and (recognizer or fast_recognizer):
        raise ValueError("自动或日、俄、韩识别不可与自定义识别器、快速草稿或智能加速同时使用")


@lru_cache(maxsize=8)
def _digest(path, size, mtime_ns):
    return sha256(path.read_bytes()).hexdigest()


def profile(language, directory=None):
    if language == "zh":
        return None
    if directory is None:
        from .vision import root
        directory = root()
    name, expected = MODELS[language]
    path = Path(directory) / name
    if not path.is_file():
        raise FileNotFoundError(f"缺少 OCR 模型 {name}，请安装 {language} 语言包")
    stat = path.stat()
    if _digest(path, stat.st_size, stat.st_mtime_ns) != expected:
        raise ValueError(f"OCR 模型校验失败 {name}")
    return path


def install(language, directory):
    """Developer setup only. Never replace a model with an incomplete download."""
    import tempfile
    import urllib.request
    name, expected = MODELS[language]
    directory.mkdir(parents=True, exist_ok=True)
    try:
        return profile(language, directory)
    except (FileNotFoundError, ValueError):
        pass
    with urllib.request.urlopen(BASE + name, timeout=90) as response:
        data = response.read(32 * 1024 * 1024)
    if sha256(data).hexdigest() != expected:
        raise ValueError(f"OCR 模型下载校验失败 {name}")
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        part = Path(tmp) / name
        part.write_bytes(data)
        part.replace(directory / name)
    return profile(language, directory)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Install optional OCR models for local builds")
    parser.add_argument("--install", choices=list(MODELS), nargs="+", required=True)
    for code in parser.parse_args().install:
        print(install(code, Path(__file__).resolve().parents[1] / ".lab" / "models"))

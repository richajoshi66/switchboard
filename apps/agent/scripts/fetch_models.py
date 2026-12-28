"""Download the speech models and the LiveKit server into ``.models/`` (about 0.63 GB).

From ``apps/agent``::

    uv run python scripts/fetch_models.py          # downloads what is missing, checks the rest

Every file is pinned to a version and to the SHA-256 in ``models.lock.json``. A file
that does not match is deleted and the script fails.
"""

import hashlib
import json
import sys
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / ".models"
LOCK = ROOT / "models.lock.json"
WHISPER = (
    "https://huggingface.co/Systran/faster-whisper-small/resolve/"
    "536b0662742c02347bc0e980a01041f333bce120"
)
KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
FILES = {
    "whisper-small/model.bin": f"{WHISPER}/model.bin",
    "whisper-small/config.json": f"{WHISPER}/config.json",
    "whisper-small/tokenizer.json": f"{WHISPER}/tokenizer.json",
    "whisper-small/vocabulary.txt": f"{WHISPER}/vocabulary.txt",
    "kokoro/kokoro-v1.0.int8.onnx": f"{KOKORO}/kokoro-v1.0.int8.onnx",
    "kokoro/voices-v1.0.bin": f"{KOKORO}/voices-v1.0.bin",
    "livekit/livekit-client.js": (
        "https://cdn.jsdelivr.net/npm/livekit-client@2.26.3/dist/livekit-client.umd.js"
    ),
}
if sys.platform == "win32":
    FILES["livekit/livekit.zip"] = (
        "https://github.com/livekit/livekit/releases/download/v1.14.1/"
        "livekit_1.14.1_windows_amd64.zip"
    )


def digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def fetch(name: str, url: str, expected: str | None) -> tuple[str, str]:
    path = MODELS / name
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_name(path.name + ".part")
        with urllib.request.urlopen(url, timeout=60) as source, partial.open("wb") as target:  # noqa: S310
            while chunk := source.read(1 << 20):
                target.write(chunk)
        partial.replace(path)
    found = digest(path)
    if expected is not None and found != expected:
        path.unlink()
        raise SystemExit(f"{name}: checksum {found} does not match models.lock.json; deleted")
    print(f"{path.stat().st_size / 1e6:7.1f} MB  {name}", flush=True)
    return name, found


def main() -> None:
    lock: dict[str, str] = json.loads(LOCK.read_text(encoding="utf-8")) if LOCK.exists() else {}
    unpinned = FILES.keys() - lock.keys()
    if unpinned and "--pin" not in sys.argv:
        raise SystemExit(f"no checksum for {sorted(unpinned)}; review them and run with --pin")
    with ThreadPoolExecutor(4) as pool:
        found = dict(
            pool.map(lambda item: fetch(item[0], item[1], lock.get(item[0])), FILES.items())
        )
    if unpinned:
        text = json.dumps(dict(sorted({**lock, **found}.items())), indent=2) + "\n"
        LOCK.write_text(text, encoding="utf-8", newline="\n")
    archive = MODELS / "livekit" / "livekit.zip"
    if archive.exists():
        with zipfile.ZipFile(archive) as opened:
            opened.extract("livekit-server.exe", archive.parent)


if __name__ == "__main__":
    main()

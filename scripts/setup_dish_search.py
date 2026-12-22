"""Download and validate the pinned BGE Chinese ONNX model for local dish search."""
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

MODEL_DIR = Path(__file__).resolve().parents[1] / "runtime/models/bge-small-zh-v1.5"
BASE = "https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/75c43b069aac4d136ba6bc1122f995fedcfd2781/"
FILES = {
    "onnx/model.onnx": "69a0b846f4f116b5e6aabf9546ea6754d02264f3211a13a1bd69b31b8040749a",
    "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
}


def checksum(stream, destination=None):
    digest = sha256()
    while data := stream.read(1024 * 1024):
        digest.update(data)
        if destination is not None:
            destination.write(data)
    return digest.hexdigest()


def setup():
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    for key, expected in FILES.items():
        target = MODEL_DIR / Path(key).name
        if target.exists():
            with target.open("rb") as existing:
                if checksum(existing) == expected:
                    print("Verified", target.name)
                    continue
        print("Downloading", target.name)
        with NamedTemporaryFile(dir=MODEL_DIR, delete=False) as output:
            temp = Path(output.name)
        try:
            with urlopen(BASE + key, timeout=120) as response, temp.open("wb") as output:
                if checksum(response, output) != expected:
                    raise ValueError(f"Checksum mismatch for {target.name}")
            temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)


if __name__ == "__main__":
    setup()

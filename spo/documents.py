"""Recognise photos of documents. Optional: needs onnxruntime, pillow-heif and a model file (see fetch_model).

The model (CLIP) turns a picture into 512 numbers. spo compares them with those of descriptions such as "a photo of a
receipt", which scripts/build_documents.py has calculated in advance.
"""
import hashlib
import importlib.util
import io
import logging
import os
import urllib.request
import uuid
from importlib.resources import files
from pathlib import Path

from .metadata import extension

log = logging.getLogger("spo")
MODEL = "document-model.onnx"
# A fixed version, so that everybody gets the model the limits below were tested with.
MODEL_URL = ("https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/6b7c523703ae26e39be4b03774966f8571c7f523/"
             "onnx/vision_model_quantized.onnx")
MODEL_SHA256 = "583fd1110a514667812fee7d684952aaf82a99b959760c8d7dca7e0ab9839299"
INSTALL = "pip install onnxruntime pillow-heif"
TYPES = {"jpg", "jpeg", "heic", "heif", "png", "webp", "bmp", "tif", "tiff"}
MAX_PIXELS = 120_000_000  # larger pictures need too much memory; they count as photos
DESCRIPTIONS = 11  # the first ones in descriptions.bin describe documents, the others anything else


class NotReady(Exception):
    """The check can't work. The job must not run then, or it would move the documents."""


def looks_like_document(model: float, paper: float, lines: float) -> bool:
    """model: how sure the model is. paper: share of light, colourless area. lines: share of fine lines on it."""
    return model >= 0.65 or model >= 0.5 and paper > 0.4 and lines > 0.04


def check_ready(state_dir: Path):
    missing = [name for name in ("numpy", "onnxruntime", "PIL", "pillow_heif") if not importlib.util.find_spec(name)]
    if missing:
        raise NotReady(f"exclude_documents needs more packages ({', '.join(missing)} not found): {INSTALL}")
    if not (state_dir / MODEL).is_file():
        raise NotReady(f"exclude_documents needs a model file, download it with: get-model (not found: {state_dir / MODEL})")


def fetch_model(state_dir: Path, url: str = MODEL_URL) -> Path:
    path = state_dir / MODEL
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == MODEL_SHA256:
        return path
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    part, digest = state_dir / f"{MODEL}.{uuid.uuid4().hex}.tmp", hashlib.sha256()
    try:
        with urllib.request.urlopen(url, timeout=60) as response, open(part, "xb") as f:
            while chunk := response.read(1 << 20):
                digest.update(chunk)
                f.write(chunk)
        if digest.hexdigest() != MODEL_SHA256:
            raise NotReady("the downloaded model is not the expected file, it was deleted")
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)
    return path


def paper_and_lines(image) -> tuple[float, float]:
    import numpy as np
    x = np.asarray(image, dtype=np.float32)
    paper = (x.max(axis=2) > 130) & (x.max(axis=2) - x.min(axis=2) < 45)
    gray = x.mean(axis=2)
    edges = np.abs(np.diff(gray, axis=1))[:-1] + np.abs(np.diff(gray, axis=0))[:, :-1] > 40
    near = paper[:-1, :-1]
    return float(paper.mean()), float(edges[near].mean()) if near.any() else 0.0


def small_picture(data: bytes):
    """At most 512 x 512, or None when the picture is too large to open."""
    import pillow_heif
    from PIL import Image, ImageOps
    pillow_heif.register_heif_opener()
    Image.MAX_IMAGE_PIXELS = None  # checked here instead
    with Image.open(io.BytesIO(data)) as image:
        if image.width * image.height > MAX_PIXELS:
            return None
        image.draft("RGB", (1024, 1024))  # JPEG only: much faster, because it isn't decoded at full size
        image = ImageOps.exif_transpose(image).convert("RGB")
    image.thumbnail((512, 512))
    return image


class _Model:
    def __init__(self, path: Path):
        # onnxruntime sends usage data to Microsoft and stores a device ID, unless this is set before it is loaded.
        os.environ["ORT_DISABLE_TELEMETRY"] = "1"
        import onnxruntime
        import numpy as np
        if hashlib.sha256(path.read_bytes()).hexdigest() != MODEL_SHA256:
            raise NotReady(f"the model file is damaged, delete it and use get-model again: {path}")
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 1  # leave the other cores to the rest of the NAS
        self._session = onnxruntime.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
        self._words = np.frombuffer(files(__package__).joinpath("descriptions.bin").read_bytes(), "<f4").reshape(-1, 512)

    def __call__(self, image) -> float:
        import numpy as np
        from PIL import Image
        # Squeezed instead of cropped, so that the edges of a page count too.
        x = np.asarray(image.resize((224, 224), Image.Resampling.BICUBIC), dtype=np.float32) / 255
        x = (x - [0.48145466, 0.4578275, 0.40821073]) / [0.26862954, 0.26130258, 0.27577711]
        vector = self._session.run(["image_embeds"], {"pixel_values": x.transpose(2, 0, 1)[None].astype(np.float32)})[0][0]
        match = 100 * (self._words @ (vector / np.linalg.norm(vector)))
        chance = np.exp(match - match.max())
        return float(chance[:DESCRIPTIONS].sum() / chance.sum())


class Documents:
    """Tells whether a photo shows a document. Every photo is looked at only once; the state remembers the result."""

    def __init__(self, state):
        self._state, self._model = state, None
        check_ready(state.dir)

    def __call__(self, path: Path, size: int, mtime_ns: int) -> bool:
        """Raises OSError when the picture can't be opened."""
        if extension(path.name) not in TYPES:
            return False
        look = self._state.look(path, size, mtime_ns)
        if look is None:
            look = self._look(path)
            self._state.keep_look(path, size, mtime_ns, look)
            if looks_like_document(*look):
                log.info("looks like a document, stays in the source: %s", path)
        return looks_like_document(*look)

    def _look(self, path: Path) -> tuple[float, float, float]:
        self._model = self._model or _Model(self._state.dir / MODEL)
        data = path.read_bytes()
        try:
            image = small_picture(data)
        except Exception as e:  # the libraries raise all kinds of errors for broken pictures
            raise OSError(None, f"the picture can't be opened ({type(e).__name__})") from None
        if image is None:
            log.warning("too large to check for documents, treated as a photo: %s", path)
            return 0.0, 0.0, 0.0
        return self._model(image), *paper_and_lines(image)

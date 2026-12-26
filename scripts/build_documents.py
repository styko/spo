"""Calculate spo/descriptions.bin from the texts below. Only needed when the texts or the model change.

  python3 scripts/build_documents.py <folder with text_model_quantized.onnx and tokenizer.json>

Both files are in https://huggingface.co/Xenova/clip-vit-base-patch32 (MIT). Needs: pip install onnxruntime "tokenizers<1"
After a change, test the limits in spo/documents.py again with real photos.
"""
import os
import sys
from pathlib import Path

import numpy as np

os.environ["ORT_DISABLE_TELEMETRY"] = "1"
import onnxruntime
from tokenizers import Tokenizer

DOCUMENTS = ["a photo of a document", "a photo of a page of printed text", "a photo of a receipt", "a photo of an invoice",
             "a photo of a letter", "a photo of a filled-in form", "a photo of handwritten notes", "a photo of an ID card",
             "a photo of a computer screen with text", "a screenshot of text", "a photo of a page in a book"]
OTHERS = ["a photo of a person", "a photo of a group of people", "a photo of a baby", "a selfie", "a photo of a landscape",
          "a photo of mountains with snow", "a photo of the sea", "a photo of a street", "a photo of a building",
          "a photo of a room", "a photo of food", "a photo of an animal", "a photo of a car", "a photo of a plant",
          "a photo of a toy", "a photo of an object", "a photo of a sign", "a photo of a white wall", "a photo of the sky",
          "a photo at night", "a blurry photo"]

folder = Path(sys.argv[1])
tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
model = onnxruntime.InferenceSession(str(folder / "text_model_quantized.onnx"), providers=["CPUExecutionProvider"])
rows = []
for text in DOCUMENTS + OTHERS:
    ids = np.array([tokenizer.encode(text).ids], dtype=np.int64)
    vector = model.run(["text_embeds"], {i.name: ids if i.name == "input_ids" else np.ones_like(ids) for i in model.get_inputs()})[0][0]
    rows.append(vector / np.linalg.norm(vector))
out = Path(__file__).resolve().parent.parent / "spo/descriptions.bin"
out.write_bytes(np.array(rows, dtype="<f4").tobytes())
print(f"{len(DOCUMENTS)} documents, {len(OTHERS)} others, {out.stat().st_size} bytes")

"""Local SigLIP 384 image and text embeddings."""
import os
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image

MODEL = "google/siglip-so400m-patch14-384"


class SiglipEmbedder:
    def __init__(self):
        import torch
        from huggingface_hub import try_to_load_from_cache
        from transformers import AutoModel, AutoProcessor

        self.torch = torch
        self.device = "cuda" if torch.cuda.is_available() else (
            "mps" if torch.backends.mps.is_available() else "cpu")
        dtype = torch.float32
        if self.device == "cuda":
            dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        elif self.device == "mps":
            dtype = torch.float16
        else:
            torch.set_num_threads(min(4, os.cpu_count() or 1))
        self.dtype = dtype
        cached = try_to_load_from_cache(MODEL, "model.safetensors")
        model_path = str(Path(cached).parent) if isinstance(cached, str) else MODEL
        offline = os.getenv("AFTERIMAGE_OFFLINE") == "1"
        self.processor = AutoProcessor.from_pretrained(model_path, use_fast=False, local_files_only=offline)
        self.model = AutoModel.from_pretrained(model_path, torch_dtype=dtype, use_safetensors=True,
                                               local_files_only=offline).to(self.device).eval()
        self.lock = threading.Lock()

    def _embed(self, method, **kwargs):
        with self.lock, self.torch.inference_mode():
            inputs = self.processor(return_tensors="pt", **kwargs)
            inputs = {name: value.to(device=self.device, dtype=self.dtype if value.is_floating_point() else value.dtype)
                      for name, value in inputs.items()}
            values = getattr(self.model, method)(**inputs)
            if not self.torch.is_tensor(values):
                values = values.pooler_output
            vectors = self.torch.nn.functional.normalize(values.float(), dim=-1).cpu().numpy()
            if not np.isfinite(vectors).all() or (np.linalg.norm(vectors, axis=1) < .99).any():
                raise ValueError("The SigLIP checkpoint returned an invalid embedding.")
            return vectors.tolist()

    def embed_images(self, images):
        return self._embed("get_image_features", images=[image.convert("RGB") for image in images])

    def embed_image(self, image: Image.Image) -> list[float]:
        return self.embed_images([image])[0]

    def embed_text(self, query: str) -> list[float]:
        if not query.strip():
            raise ValueError("Enter a search query.")
        return self._embed("get_text_features", text=[query], padding="max_length", max_length=64,
                           truncation=True)[0]


_model_lock = threading.Lock()


@lru_cache(maxsize=1)
def _load():
    return SiglipEmbedder()


def get_embedder():
    with _model_lock:
        return _load()


def embed_image(image: Image.Image) -> list[float]:
    return get_embedder().embed_image(image)


def embed_text(query: str) -> list[float]:
    return get_embedder().embed_text(query)

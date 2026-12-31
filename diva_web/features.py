"""Offline patch encoders. No slide content or search request ever leaves the host."""

from pathlib import Path

import numpy as np


def distillpath(path, device="cpu"):
    """DIVA's DistillPath-IS16-HOpt0, pooled patch tokens per field.

    Use a local directory with config.json and model.safetensors. No remote
    model code or online inference. This module can run in a separate ML env.
    """
    import timm
    import torch

    root = Path(path).resolve(strict=True)
    if not (root / "model.safetensors").is_file():
        raise ValueError("Missing DistillPath safetensors")
    model = timm.create_model("local-dir:" + str(root), pretrained=True, num_classes=0).eval()
    if model.num_features != 384 or model.patch_embed.patch_size != (16, 16):
        raise ValueError("Expected DistillPath ViT-S/16")
    model = model.to(device)
    mean, std = [
        torch.tensor(model.pretrained_cfg[k], device=device).view(1, 3, 1, 1) for k in ("mean", "std")
    ]

    @torch.inference_mode()
    def encode(images):
        if images.dtype != np.uint8 or images.shape[1:] != (224, 224, 3):
            raise ValueError("Expected RGB uint8 224 x 224 fields")
        x = torch.from_numpy(np.ascontiguousarray(images)).to(device).permute(0, 3, 1, 2).float() / 255
        with torch.autocast(device_type="cuda", enabled=str(device).startswith("cuda")):
            tokens = model.forward_features((x - mean) / std)
        result = tokens[:, model.num_prefix_tokens :].float().mean(1)
        if not torch.isfinite(result).all():
            raise ValueError("Non-finite embedding")
        return result.cpu().numpy()

    return encode

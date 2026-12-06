"""Project a saved 20K LAM asset into the official ARKit WebRender layout."""
import io
from PIL import Image
import hashlib
import json
import struct
import zipfile
from pathlib import Path

import numpy as np


TEMPLATE_HASH = "f2ef565af6c23b75f2ede7d4aacf06cc29b909f7de31d5b611dac8a8ebfd85b3"


def render_bundle(directory):
    asset = directory / "asset.avatar"
    reference = Path(__file__).with_name("lam_web_rig.zip")
    output = io.BytesIO()
    with zipfile.ZipFile(asset) as archive:
        composition = json.loads(archive.read("manifest.json")).get("composition")
        body = archive.read("body.png") if composition else None
        mask = archive.read("neck-mask.png") if "neck-mask.png" in archive.namelist() else None
        data = archive.read("avatar.safetensors")
    size = struct.unpack_from("<Q", data)[0]
    header = json.loads(data[8:8 + size])

    def tensor(key, columns):
        item = header[key]
        start, end = item["data_offsets"]
        if item["dtype"] != "F32" or end - start != 20018 * columns * 4:
            raise ValueError(f"Unsupported LAM 20K tensor {key}")
        values = np.frombuffer(data[8 + size + start:8 + size + end], "<f4").reshape(20018, columns)
        if not np.isfinite(values).all():
            raise ValueError(f"Invalid tensor {key}")
        return values

    with zipfile.ZipFile(reference) as archive:
        skin = archive.read("p2-1/skin.glb")
        animation = archive.read("p2-1/animation.glb")
        reference_ply = archive.read("p2-1/offset.ply")
    if hashlib.sha256(skin).hexdigest() != TEMPLATE_HASH:
        raise ValueError("Unrecognized ARKit template geometry")
    chunk_size = struct.unpack_from("<I", skin, 12)[0]
    gltf = json.loads(skin[20:20 + chunk_size])
    binary = bytearray(skin[28 + chunk_size:])
    primitive = gltf["meshes"][0]["primitives"][0]
    accessor = gltf["accessors"][primitive["attributes"]["POSITION"]]
    view = gltf["bufferViews"][accessor["bufferView"]]
    positions = np.frombuffer(binary, "<f4", count=20018 * 3,
                              offset=view.get("byteOffset", 0) + accessor.get("byteOffset", 0)).reshape(-1, 3)
    offsets = tensor("offset", 3)
    canonical = tensor("xyz", 3) - offsets
    # Preserve the reference rig's placement while using the asset's own neutral geometry.
    origin = positions.mean(axis=0) - canonical.mean(axis=0)
    positions[:] = canonical + origin
    accessor.update(min=positions.min(axis=0).tolist(), max=positions.max(axis=0).tolist())
    document = json.dumps(gltf, separators=(",", ":")).encode()
    document += b" " * (-len(document) % 4)
    skin = (struct.pack("<4sIII4s", b"glTF", 2, 28 + len(document) + len(binary), len(document), b"JSON")
            + document + struct.pack("<I4s", len(binary), b"BIN\0") + binary)
    opacity = np.clip(tensor("opacity", 1), .001, .999)
    points = np.column_stack((offsets, np.zeros_like(offsets), tensor("shs", 3),
                              np.log(opacity / (1 - opacity)), np.log(np.maximum(tensor("scaling", 3), 1e-30)),
                              tensor("rotation", 4))).astype("<f4")
    ply_header = reference_ply.split(b"end_header\n", 1)[0] + b"end_header\n"
    with zipfile.ZipFile(output, "w", zipfile.ZIP_STORED) as out:
        out.writestr("avatar/", b"")
        out.writestr("avatar/skin.glb", skin)
        out.writestr("avatar/animation.glb", animation)
        out.writestr("avatar/vertex_order.json", json.dumps(np.argsort(positions[:, 1], kind="stable").tolist()))
        out.writestr("avatar/offset.ply", ply_header + points.tobytes())
        layout = {"origin": origin.tolist(), "composition": composition}
        if body:
            from .preview_image import preview_crop
            with Image.open(directory / "preview.png") as poster:
                layout["crop"] = preview_crop(directory, poster) or (0, 0, *poster.size)
            out.writestr("avatar/body.png", body)
            if mask:
                with Image.open(io.BytesIO(mask)) as image:
                    alpha = image.convert("L").point(lambda value: 255 - value)
                    rgba = Image.new("RGBA", alpha.size, "white")
                    rgba.putalpha(alpha)
                    png = io.BytesIO()
                    rgba.save(png, "PNG")
                    out.writestr("avatar/head-mask.png", png.getvalue())
        out.writestr("avatar/layout.json", json.dumps(layout))
    return output.getvalue()

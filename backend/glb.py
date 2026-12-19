"""Self-contained, unlit glTF 2.0 texture export. Original PLY is unchanged."""

import json
import struct

import cv2


def to_glb(mesh):
    binary = bytearray()
    views = []

    def append(data):
        views.append({"buffer": 0, "byteOffset": len(binary), "byteLength": len(data)})
        binary.extend(data)
        binary.extend(b"\0" * (-len(binary) % 4))

    xyz = mesh.vertices[:, :3]
    append(xyz.astype("<f4", copy=False).tobytes())
    append(mesh.vertices[:, 3:].astype("<f4", copy=False).tobytes())
    append(mesh.faces.astype("<u4", copy=False).tobytes())
    views[0]["target"] = views[1]["target"] = 34962
    views[2]["target"] = 34963
    ok, jpeg = cv2.imencode(
        ".jpg", mesh.atlas[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, 96]
    )
    if not ok:
        raise ValueError("Atlas encoding failed")
    append(jpeg.tobytes())
    record = {
        "asset": {"version": "2.0", "generator": "LiveScan"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "extensionsUsed": ["KHR_materials_unlit"],
        "meshes": [
            {
                "primitives": [
                    {
                        "attributes": {"POSITION": 0, "TEXCOORD_0": 1},
                        "indices": 2,
                        "material": 0,
                    }
                ]
            }
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": len(xyz),
                "type": "VEC3",
                "min": xyz.min(0).tolist(),
                "max": xyz.max(0).tolist(),
            },
            {"bufferView": 1, "componentType": 5126, "count": len(xyz), "type": "VEC2"},
            {
                "bufferView": 2,
                "componentType": 5125,
                "count": mesh.faces.size,
                "type": "SCALAR",
            },
        ],
        "materials": [
            {
                "extensions": {"KHR_materials_unlit": {}},
                "pbrMetallicRoughness": {
                    "metallicFactor": 0,
                    "baseColorTexture": {"index": 0},
                },
            }
        ],
        "textures": [{"source": 0, "sampler": 0}],
        "samplers": [
            {"magFilter": 9729, "minFilter": 9729, "wrapS": 33071, "wrapT": 33071}
        ],
        "images": [{"bufferView": 3, "mimeType": "image/jpeg"}],
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": views,
    }
    header = json.dumps(record, separators=(",", ":"), allow_nan=False).encode()
    header += b" " * (-len(header) % 4)
    return (
        struct.pack(
            "<4sIII4s", b"glTF", 2, 28 + len(header) + len(binary), len(header), b"JSON"
        )
        + header
        + struct.pack("<I4s", len(binary), b"BIN\0")
        + binary
    )

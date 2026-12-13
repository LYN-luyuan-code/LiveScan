"""Binary PLY, Gaussian Splatting convention with degree-zero spherical harmonics."""

import numpy as np


def to_ply(points):
    fields = [
        "x",
        "y",
        "z",
        "nx",
        "ny",
        "nz",
        "f_dc_0",
        "f_dc_1",
        "f_dc_2",
        "opacity",
        "scale_0",
        "scale_1",
        "scale_2",
        "rot_0",
        "rot_1",
        "rot_2",
        "rot_3",
    ]
    header = [
        "ply",
        "format binary_little_endian 1.0",
        "comment RGS1 ARCore Y-up metres",
        f"element vertex {len(points)}",
    ]
    header.extend("property float " + name for name in fields)
    data = np.zeros((len(points), len(fields)), dtype="<f4")
    data[:, :3] = points[:, :3]
    data[:, 6:9] = (points[:, 3:6] - 0.5) / 0.28209479177387814
    alpha = np.minimum(0.96, 0.82 + 0.07 * points[:, 7])
    data[:, 9] = np.log(alpha / (1 - alpha))
    data[:, 10:13] = np.log(points[:, 6:7])
    normals = points[:, 8:11].copy()
    length = np.linalg.norm(normals, axis=1)
    normals /= np.maximum(1e-6, length[:, None])
    data[:, 3:6] = normals
    data[:, 12] += 0.5 * np.log(np.maximum(0.09, 1 - 0.91 * length**2))
    # Orient local Z to the normal. Either sign yields the same ellipsoid.
    normals[normals[:, 2] < 0] *= -1
    data[:, 13] = 1 + normals[:, 2]
    data[:, 14] = -normals[:, 1]
    data[:, 15] = normals[:, 0]
    data[:, 13:] /= np.linalg.norm(data[:, 13:], axis=1, keepdims=True)
    return ("\n".join(header) + "\nend_header\n").encode("ascii") + data.tobytes()

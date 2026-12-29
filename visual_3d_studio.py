"""Build a bounded, read-only 3D preview from authorized STL or 3MF bytes."""
import numpy as np

from mesh_repair import _read_meshes

_MAX_TRIANGLES = 3200
_SUPPORT_ANGLE = np.sqrt(.5)


def preview(raw, extension):
    meshes = _read_meshes(raw, extension)
    bounds = np.stack([mesh.bounds for mesh in meshes])
    low, high = bounds[:, 0].min(axis=0), bounds[:, 1].max(axis=0)
    dimensions = high - low
    anchor = (low + high) / 2
    anchor[2] = low[2]
    total = sum(len(mesh.faces) for mesh in meshes)
    samples = np.linspace(0, total - 1, min(total, _MAX_TRIANGLES), dtype=np.int64)
    triangles = []
    offset = risky_area = total_area = 0
    for mesh in meshes:
        faces = mesh.triangles
        areas = mesh.area_faces
        # Ignore triangles already touching the plate. This is a surface estimate,
        # independent of the bounded set of triangles sent to the browser.
        support = (mesh.face_normals[:, 2] < -_SUPPORT_ANGLE) & (faces[:, :, 2].min(axis=1) > low[2] + .2)
        risky_area += float(areas[support].sum())
        total_area += float(areas.sum())
        count = len(faces)
        local = samples[(samples >= offset) & (samples < offset + count)] - offset
        triangles.extend(np.round(faces[local] - anchor, 5).reshape((-1, 9)).tolist())
        offset += count
    return {"dimensions": dimensions.tolist(), "triangles": triangles, "triangleCount": total,
            "overhangPercent": round(100 * risky_area / total_area, 1) if total_area else None,
            "orientationVerified": all(mesh.is_winding_consistent and mesh.is_volume for mesh in meshes)}

"""Inspect uploaded STL or 3MF geometry and prepare a verified STL copy."""
from io import BytesIO
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile

from lxml import etree
import networkx as nx
import numpy as np
import trimesh
from trimesh.exchange.threemf import root_model_path

from desk import SIZES, check


_EXTENSIONS = {".stl", ".3mf"}
_MAX_FACES = 120_000
_MAX_INSTANCES = 512
_MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
_MAX_COMPONENT_DEPTH = 32
_COMPONENT_PATH = "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}path"
_INVALID = "Could not read supported STL or 3MF mesh geometry."


def _name(raw):
    value = raw.replace("\\", "/").lstrip("/")
    check(value and ":" not in value and not {"..", "."}.intersection(value.split("/")),
          "Use a 3MF archive with internal, relative part references.")
    return PurePosixPath(value).as_posix().lower()


def _object_id(value):
    check(isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 10, _INVALID)
    number = int(value)
    check(0 < number <= 2**31-1, _INVALID)
    return number


def _reference(part, elem):
    return (_name(elem.get(_COMPONENT_PATH, part)), _object_id(elem.get("objectid")))


def _bounded_3mf(raw):
    """Bound expanded archive data and instance multiplication before loading."""
    with ZipFile(BytesIO(raw)) as source:
        items = source.infolist()
        check(len(items) <= 256 and sum(info.file_size for info in items) <= _MAX_ARCHIVE_BYTES
              and not any(info.flag_bits & 1 for info in items),
              "The 3MF archive exceeds the local geometry budget or is encrypted.")
        names = {}
        for info in items:
            if info.is_dir():
                continue
            name = _name(info.filename)
            check(name not in names, "The 3MF archive contains duplicate part names.")
            names[name] = info
        objects, build, models = {}, {}, {}
        parser = etree.XMLParser(resolve_entities=False, no_network=True, remove_comments=True)
        relationships = {}
        if "_rels/.rels" in names:
            rels = source.read(names["_rels/.rels"])
            check(b"<!DOCTYPE" not in rels.replace(b"\0", b"").upper(), _INVALID)
            relationships["_rels/.rels"] = BytesIO(rels)
        root = _name(root_model_path(relationships))
        check(root.endswith(".model") and root in names, _INVALID)
        face_total = 0
        for part, info in names.items():
            if not part.endswith(".model"):
                continue
            content = source.read(info)
            check(b"<!DOCTYPE" not in content.replace(b"\0", b"").upper(), _INVALID)
            model = etree.fromstring(content, parser)
            check(etree.QName(model).localname == "model", _INVALID)
            models[part] = model.get("unit", "millimeter")
            for item in model.iter("{*}object"):
                key = (part, _object_id(item.get("id")))
                check(key not in objects and len(objects) < 2048, "Too many or duplicate 3MF objects.")
                faces = sum(1 for _ in item.iter("{*}triangle"))
                face_total += faces
                check(face_total <= _MAX_FACES, "The 3MF triangle count exceeds the inspection limit.")
                refs = [_reference(part, child) for child in item.iter("{*}component")]
                check(len(refs) <= _MAX_INSTANCES, "The 3MF component list exceeds the inspection limit.")
                objects[key] = (faces, refs)
            build[part] = [_reference(part, child) for entry in model.iter("{*}build")
                           for child in entry.iterchildren("{*}item")]
    roots = build[root]
    check(roots and len(roots) <= _MAX_INSTANCES and all(ref in objects for ref in roots),
          "The 3MF build is empty, too large, or references a missing object.")
    graph = nx.DiGraph()
    graph.add_nodes_from(objects)
    for parent, (_, refs) in objects.items():
        check(all(ref in objects for ref in refs), "The 3MF references a missing component.")
        graph.add_edges_from((parent, ref) for ref in refs)
    check(nx.is_directed_acyclic_graph(graph), "The 3MF component graph contains a cycle.")
    weights = {}
    for key in reversed(list(nx.topological_sort(graph))):
        faces, refs = objects[key]
        expanded = faces + sum(weights[ref][0] for ref in refs)
        instances = max(1, sum(weights[ref][1] for ref in refs))
        depth = 1 + max((weights[ref][2] for ref in refs), default=0)
        check(expanded <= _MAX_FACES and instances <= _MAX_INSTANCES and depth <= _MAX_COMPONENT_DEPTH,
              "The expanded 3MF component graph exceeds the inspection limit.")
        weights[key] = expanded, instances, depth
    check(sum(weights[key][0] for key in roots) <= _MAX_FACES
          and sum(weights[key][1] for key in roots) <= _MAX_INSTANCES,
          "The expanded 3MF build exceeds the inspection limit.")
    return models[root]


def _read_meshes(raw, extension):
    check(extension in _EXTENSIONS and type(raw) is bytes and 0 < len(raw) <= SIZES,
          "Attach one STL or 3MF file up to 8 MB.")
    try:
        units = _bounded_3mf(raw) if extension == ".3mf" else "millimeter"
        scale = trimesh.units.unit_conversion(units, "millimeter")
        scene = trimesh.load_scene(BytesIO(raw), file_type=extension[1:], allow_remote=False,
                                   process=False, postprocess=False)
        meshes = []
        face_count = 0
        for key in scene.graph.nodes_geometry:
            transform, name = scene.graph[key]
            mesh = scene.geometry[name].copy()
            check(isinstance(mesh, trimesh.Trimesh) and np.isfinite(mesh.vertices).all()
                  and np.isfinite(transform).all() and len(mesh.faces),
                  "The file contains empty or nonfinite mesh geometry.")
            face_count += len(mesh.faces)
            check(face_count <= _MAX_FACES and len(meshes) < _MAX_INSTANCES,
                  "The expanded mesh exceeds the inspection limit.")
            mesh.apply_transform(transform).apply_scale(scale)
            check(np.isfinite(mesh.vertices).all() and np.max(np.abs(mesh.vertices)) < 1e7,
                  "The mesh coordinates exceed the millimeter inspection range.")
            mesh.merge_vertices()
            meshes.append(mesh)
        check(meshes, "The file contains no mesh geometry.")
        return meshes
    except (BadZipFile, KeyError, IndexError, TypeError, OSError, OverflowError, etree.LxmlError) as exc:
        raise ValueError(_INVALID) from exc


def _statistics(meshes):
    bounds = np.stack([mesh.bounds for mesh in meshes])
    dimensions = np.max(bounds[:, 1], axis=0) - np.min(bounds[:, 0], axis=0)
    boundary = non_manifold = degenerate = 0
    for mesh in meshes:
        counts = np.bincount(mesh.edges_unique_inverse)
        boundary += int(np.count_nonzero(counts == 1))
        non_manifold += int(np.count_nonzero(counts > 2))
        degenerate += int(np.count_nonzero(~mesh.nondegenerate_faces()))
    return dict(dimensions=dimensions, faces=sum(len(mesh.faces) for mesh in meshes),
                boundary=boundary, non_manifold=non_manifold, degenerate=degenerate,
                consistent=all(mesh.is_winding_consistent for mesh in meshes),
                volumes=all(mesh.is_volume for mesh in meshes))


def _describe(stats):
    dims = " × ".join(f"{value:.3f}" for value in stats["dimensions"])
    return (f"Bounds: {dims} mm. {stats['faces']:,} triangles, {stats['boundary']:,} boundary edges, "
            f"{stats['non_manifold']:,} non-manifold edges, and {stats['degenerate']:,} degenerate triangles. "
            f"Winding consistent: {'yes' if stats['consistent'] else 'no'}. "
            f"Closed, outward-oriented volumes: {'yes' if stats['volumes'] else 'no'}.")


def inspect_or_repair(raw, extension, *, repair=False):
    meshes = _read_meshes(raw, extension)
    initial = _statistics(meshes)
    if not repair:
        return _describe(initial), None
    for mesh in meshes:
        mesh.update_faces(mesh.unique_faces() & mesh.nondegenerate_faces())
        check(len(mesh.faces), "Removing degenerate faces left no repairable surface.")
        mesh.remove_unreferenced_vertices()
        trimesh.repair.fix_normals(mesh, multibody=True)
        if not mesh.is_watertight:
            trimesh.repair.fill_holes(mesh)
            trimesh.repair.fix_normals(mesh, multibody=True)
    after = _statistics(meshes)
    check(not (after["boundary"] or after["non_manifold"] or after["degenerate"]) and after["volumes"],
          "The mesh still has an open boundary, a non-manifold edge, or ambiguous orientation. "
          "Repair it in a mesh editor and inspect the new copy.")
    repaired = trimesh.util.concatenate(meshes).export(file_type="stl")
    readback = _statistics(_read_meshes(repaired, ".stl"))
    check(readback["faces"] == after["faces"] and readback["volumes"] and not readback["boundary"]
          and not readback["non_manifold"] and not readback["degenerate"]
          and np.allclose(readback["dimensions"], after["dimensions"], atol=.005),
          "The repaired STL did not preserve the verified manifold geometry.")
    return "Before: " + _describe(initial) + "\n\nAfter: " + _describe(readback), repaired

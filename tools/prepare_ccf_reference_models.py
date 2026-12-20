#!/usr/bin/env python3
"""Decimate HuBMAP CCF / HRA v1.2 reference organs into dashboard GLBs.

Source meshes are the Visible Human male and female objects from
https://github.com/hubmapconsortium/ccf-releases/tree/main/v1.2/models
(CC BY 4.0). Run with Blender:

  blender --background --python tools/prepare_ccf_reference_models.py

Outputs, per sex, under src/body_language/web/static/models/:
  body.glb      skin shell, <= 15_000 tris, morph targets Fat_Mass / Visceral_Abdomen / Muscle_Mass
  heart.glb     <= 5_000 tris
  pancreas.glb  <= 4_000 tris
  viscera.glb   lungs, liver, bowel, colon, kidneys, spleen (context organs)
"""

from __future__ import annotations

import json
import struct
import sys
import urllib.request
from pathlib import Path

import bpy
import mathutils

SOURCE_BASE = "https://raw.githubusercontent.com/hubmapconsortium/ccf-releases/main/v1.2/models"
CACHE_DIR = Path("/tmp/ccf-src")
COPYRIGHT = (
    "HuBMAP CCF 3D Reference Object Library v1.2 (CC BY 4.0). "
    "Browne, Schlehlein, Herr II, Quardokus, Bueckle, Börner. "
    "Visible Human male/female data: National Library of Medicine. "
    "Decimated for the Blue Labs Body Language dashboard."
)

# glTF node name -> (cache key, triangle budget)
PARTS: dict[str, tuple[str, int]] = {
    "body": ("skin", 14500),
    "heart": ("heart", 4200),
    "pancreas": ("pancreas", 3200),
}
VISCERA: tuple[tuple[str, str, int], ...] = (
    ("lung", "lung", 5200),
    ("liver", "liver", 2400),
    ("bowel", "bowel", 3600),
    ("colon", "colon", 2800),
    ("kidney_l", "kidney_l", 1400),
    ("kidney_r", "kidney_r", 1400),
    ("spleen", "spleen", 900),
)
FILES: dict[str, dict[str, str]] = {
    "male": {
        "skin": "VH_M_Skin.glb",
        "heart": "VH_M_Heart.glb",
        "pancreas": "VH_M_Pancreas.glb",
        "lung": "VH_M_Lung.glb",
        "liver": "VH_M_Liver.glb",
        "bowel": "VH_M_Small_Intestine.glb",
        "colon": "SBU_M_Intestine_Large.glb",
        "kidney_l": "VH_M_Kidney_L.glb",
        "kidney_r": "VH_M_Kidney_R.glb",
        "spleen": "VH_M_Spleen.glb",
    },
    "female": {
        "skin": "VH_F_Skin.glb",
        "heart": "VH_F_Heart.glb",
        "pancreas": "VH_F_Pancreas.glb",
        "lung": "VH_F_Lung.glb",
        "liver": "VH_F_Liver.glb",
        "bowel": "VH_F_Small_Intestine.glb",
        "colon": "SBU_F_Intestine_Large.glb",
        "kidney_l": "VH_F_Kidney_L.glb",
        "kidney_r": "VH_F_Kidney_R.glb",
        "spleen": "VH_F_Spleen.glb",
    },
}

# Blender is Z-up. glTF import maps glTF +Y to Blender +Z and glTF +Z (anterior) to Blender -Y.
ANTERIOR = mathutils.Vector((0.0, -1.0, 0.0))
MORPH_NAMES = ("Fat_Mass", "Visceral_Abdomen", "Muscle_Mass")


def project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def output_dir() -> Path:
    return project_root() / "src" / "body_language" / "web" / "static" / "models"


def ensure_source(sex: str, key: str) -> Path:
    dest = CACHE_DIR / sex / f"{key}.glb"
    if dest.exists() and dest.stat().st_size > 1000:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = f"{SOURCE_BASE}/{FILES[sex][key]}"
    print(f"Downloading {url}")
    urllib.request.urlretrieve(url, dest)
    return dest


def reset_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def mesh_objects() -> list[bpy.types.Object]:
    return [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]


def delete_non_meshes() -> None:
    for obj in list(bpy.data.objects):
        if obj.type != "MESH":
            bpy.data.objects.remove(obj, do_unlink=True)


def flatten_selection() -> None:
    bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)


def join_imported(name: str) -> bpy.types.Object:
    meshes = mesh_objects()
    if not meshes:
        raise RuntimeError(f"No mesh in imported scene for {name}")
    bpy.ops.object.select_all(action="DESELECT")
    for obj in meshes:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    flatten_selection()
    if len(mesh_objects()) > 1:
        bpy.ops.object.join()
    obj = bpy.context.view_layer.objects.active
    obj.name = name
    obj.data.name = name
    delete_non_meshes()
    return obj


def remesh_even(obj: bpy.types.Object, voxel: float = 0.011) -> int:
    """Redistribute triangles over the whole skin so thin limbs survive the later decimation."""
    modifier = obj.modifiers.new("Remesh", "REMESH")
    modifier.mode = "VOXEL"
    modifier.voxel_size = voxel
    modifier.use_smooth_shade = True
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier=modifier.name)
    count = len(obj.data.polygons)
    print(f"  remesh {obj.name}: {count} tris")
    return count


def decimate_to(obj: bpy.types.Object, target_tris: int) -> int:
    current = len(obj.data.polygons)
    guard = 0
    while current > target_tris and guard < 5:
        ratio = max(0.001, min(1.0, (target_tris / current) * 0.97))
        modifier = obj.modifiers.new("Decimate", "DECIMATE")
        modifier.decimate_type = "COLLAPSE"
        modifier.ratio = ratio
        modifier.use_collapse_triangulate = True
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.modifier_apply(modifier=modifier.name)
        current = len(obj.data.polygons)
        guard += 1
        print(f"  {obj.name}: {current} tris (target {target_tris})")
    if current > target_tris:
        raise RuntimeError(f"{obj.name} still has {current} tris, budget is {target_tris}")
    return current


def smooth(obj: bpy.types.Object) -> None:
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.ops.object.shade_smooth()
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.remove_doubles(threshold=0.0003)
    bpy.ops.object.mode_set(mode="OBJECT")


def _smoothstep(edge0: float, edge1: float, value: float) -> float:
    if edge0 == edge1:
        return 1.0 if value >= edge1 else 0.0
    t = min(1.0, max(0.0, (value - edge0) / (edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


def add_body_morphs(obj: bpy.types.Object) -> None:
    """Regional shape keys so height/BMI telemetry still deforms the real skin shell."""
    mesh = obj.data
    z_values = [vertex.co.z for vertex in mesh.vertices]
    z_min = min(z_values)
    z_max = max(z_values)
    span = max(z_max - z_min, 1e-6)

    if mesh.shape_keys is None:
        obj.shape_key_add(name="Basis", from_mix=False)

    keys = {name: obj.shape_key_add(name=name, from_mix=False) for name in MORPH_NAMES}
    for vertex in mesh.vertices:
        height = (vertex.co.z - z_min) / span
        normal = vertex.normal
        axial = abs(vertex.co.x)
        head = _smoothstep(0.80, 0.90, height)
        feet = 1.0 - _smoothstep(0.03, 0.10, height)
        hands = (
            _smoothstep(0.34, 0.48, axial)
            * _smoothstep(0.28, 0.42, height)
            * (1.0 - _smoothstep(0.55, 0.70, height))
        )
        core = max(0.0, 1.0 - max(head, feet, hands * 0.85))
        fat_weight = core * (0.45 + 0.55 * (1.0 - _smoothstep(0.18, 0.42, axial)))

        abdomen = _smoothstep(0.46, 0.52, height) * (1.0 - _smoothstep(0.60, 0.68, height))
        midline = 1.0 - min(1.0, axial / 0.20)
        facing = max(0.0, normal.dot(ANTERIOR))
        visceral_weight = abdomen * midline * (0.30 + 0.70 * facing)

        shoulder = _smoothstep(0.68, 0.74, height) * (1.0 - _smoothstep(0.82, 0.88, height))
        shoulder *= _smoothstep(0.10, 0.18, axial) * (1.0 - _smoothstep(0.32, 0.42, axial))
        chest = _smoothstep(0.60, 0.66, height) * (1.0 - _smoothstep(0.74, 0.80, height))
        chest *= 1.0 - min(1.0, axial / 0.18)
        chest *= 0.35 + 0.65 * facing
        thigh = _smoothstep(0.18, 0.26, height) * (1.0 - _smoothstep(0.40, 0.48, height))
        thigh *= _smoothstep(0.05, 0.10, axial) * (1.0 - _smoothstep(0.20, 0.28, axial))
        muscle_weight = max(shoulder, chest, thigh * 0.85)

        base = vertex.co
        keys["Fat_Mass"].data[vertex.index].co = base + normal * (0.030 * fat_weight)
        keys["Visceral_Abdomen"].data[vertex.index].co = base + ANTERIOR * (0.048 * visceral_weight)
        keys["Muscle_Mass"].data[vertex.index].co = base + normal * (0.022 * muscle_weight)


def export_glb(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.export_scene.gltf(
        filepath=str(path),
        export_format="GLB",
        export_materials="NONE",
        export_morph=True,
        export_morph_normal=False,
        export_morph_tangent=False,
        export_morph_animation=False,
        export_animations=False,
        export_skins=False,
        export_yup=True,
        export_apply=False,
        export_normals=True,
    )
    stamp_copyright(path)


def stamp_copyright(path: Path) -> None:
    data = path.read_bytes()
    _magic, version, _length = struct.unpack_from("<III", data, 0)
    if version != 2:
        raise RuntimeError(f"{path} is not glTF 2.0")
    json_len, json_type = struct.unpack_from("<II", data, 12)
    if json_type != 0x4E4F534A:
        raise RuntimeError(f"{path} is missing a JSON chunk")
    gltf = json.loads(data[20 : 20 + json_len].decode("utf-8"))
    gltf.setdefault("asset", {})["copyright"] = COPYRIGHT
    gltf["asset"]["generator"] = "Blue Labs CCF reference prep (Blender decimate)"
    if path.name == "body.glb":
        mesh = gltf["meshes"][0]
        mesh["weights"] = [0.0, 0.0, 0.0]
        mesh.setdefault("extras", {})["targetNames"] = list(MORPH_NAMES)
        prim = mesh["primitives"][0]
        targets = prim.get("targets") or []
        if len(targets) != 3:
            raise RuntimeError(f"{path} exported {len(targets)} morph targets, expected 3")
    encoded = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    if len(encoded) % 4 != 0:
        encoded += b" " * (4 - (len(encoded) % 4))
    bin_chunk = data[20 + json_len :]
    total = 12 + 8 + len(encoded) + len(bin_chunk)
    header = struct.pack("<III", 0x46546C67, 2, total)
    path.write_bytes(header + struct.pack("<II", len(encoded), 0x4E4F534A) + encoded + bin_chunk)


def prepare_single(sex: str, part: str, key: str, budget: int, morphs: bool) -> bpy.types.Object:
    reset_scene()
    source = ensure_source(sex, key)
    print(f"Importing {sex}/{part} from {source.name}")
    bpy.ops.import_scene.gltf(filepath=str(source))
    obj = join_imported(f"{part}_{sex}")
    if morphs:
        remesh_even(obj)
    decimate_to(obj, budget)
    smooth(obj)
    if morphs:
        add_body_morphs(obj)
    return obj


def prepare_sex(sex: str, dest_root: Path, only: set[str] | None = None) -> None:
    sex_dir = dest_root / sex
    for part, (key, budget) in PARTS.items():
        if only and part not in only:
            continue
        prepare_single(sex, part, key, budget, morphs=(part == "body"))
        export_glb(sex_dir / f"{part}.glb")

    if only and "viscera" not in only:
        return
    reset_scene()
    for name, key, budget in VISCERA:
        source = ensure_source(sex, key)
        before = set(bpy.data.objects)
        print(f"Importing {sex}/{name} from {source.name}")
        bpy.ops.import_scene.gltf(filepath=str(source))
        imported = [
            obj for obj in bpy.context.scene.objects if obj not in before and obj.type == "MESH"
        ]
        if not imported:
            raise RuntimeError(f"No mesh imported for {sex}/{name}")
        bpy.ops.object.select_all(action="DESELECT")
        for obj in imported:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = imported[0]
        flatten_selection()
        if len(imported) > 1 and len([obj for obj in mesh_objects() if obj.select_get()]) > 1:
            bpy.ops.object.join()
        organ = bpy.context.view_layer.objects.active
        organ.name = name
        organ.data.name = name
        # Hide already-finished organs from this join by not selecting them.
        decimate_to(organ, budget)
        smooth(organ)
        organ.select_set(False)
    delete_non_meshes()
    export_glb(sex_dir / "viscera.glb")


def main() -> None:
    dest = output_dir()
    args = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    sexes = [arg for arg in args if arg in ("male", "female")] or ["male", "female"]
    only = {arg for arg in args if arg not in ("male", "female")} or None
    for sex in sexes:
        prepare_sex(sex, dest, only)
    print(f"Wrote CCF reference models to {dest}")


if __name__ == "__main__":
    main()

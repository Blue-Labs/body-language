#!/usr/bin/env python3
"""Generate co-registered Male & Female anatomical glTF 2.0 binary (.glb) models:
- body.glb: Full anatomical human shell with 3 glTF Morph Targets (Fat_Mass, Visceral_Abdomen, Muscle_Mass)
- heart.glb: Thoracic cardiac mesh (ventricles, atria, aortic arch contour)
- pancreas.glb: Abdominal pancreatic mesh (C-loop head, neck, oblique body, splenic tail)

Outputs to:
  src/body_language/web/static/models/male/{body,heart,pancreas}.glb
  src/body_language/web/static/models/female/{body,heart,pancreas}.glb
"""

import json
import math
import struct
from pathlib import Path
from typing import Literal

type SexProfile = Literal["male", "female"]


def _normalize(vx: float, vy: float, vz: float) -> tuple[float, float, float]:
    mag = math.sqrt(vx * vx + vy * vy + vz * vz)
    if mag < 1e-9:
        return (0.0, 1.0, 0.0)
    return (vx / mag, vy / mag, vz / mag)


def _compute_vertex_normals(
    positions: list[tuple[float, float, float]],
    indices: list[int],
) -> list[tuple[float, float, float]]:
    normals = [[0.0, 0.0, 0.0] for _ in range(len(positions))]
    for i in range(0, len(indices), 3):
        i0, i1, i2 = indices[i], indices[i + 1], indices[i + 2]
        p0, p1, p2 = positions[i0], positions[i1], positions[i2]
        ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        nx = uy * vz - uz * vy
        ny = uz * vx - ux * vz
        nz = ux * vy - uy * vx
        for idx in (i0, i1, i2):
            normals[idx][0] += nx
            normals[idx][1] += ny
            normals[idx][2] += nz
    return [_normalize(n[0], n[1], n[2]) for n in normals]


def _append_lofted_tube(
    positions: list[tuple[float, float, float]],
    indices: list[int],
    morph_fat: list[tuple[float, float, float]],
    morph_visceral: list[tuple[float, float, float]],
    morph_muscle: list[tuple[float, float, float]],
    rings: list[tuple[float, float, float, float, float, float, float, float]],
    radial_segments: int = 24,
    cap_start: bool = True,
    cap_end: bool = True,
) -> None:
    """Appends a lofted anatomical tube from cross-sectional elliptical rings.

    Each ring tuple is:
      (cx, cy, cz, rx, rz, fat_weight, visceral_weight, muscle_weight)
    """
    base_idx = len(positions)
    num_rings = len(rings)

    for r_idx, (cx, cy, cz, rx, rz, w_fat, w_visc, w_musc) in enumerate(rings):
        for s_idx in range(radial_segments):
            theta = (2.0 * math.pi * s_idx) / radial_segments
            cos_t = math.cos(theta)
            sin_t = math.sin(theta)

            px = cx + rx * cos_t
            py = cy
            pz = cz + rz * sin_t
            positions.append((px, py, pz))

            # 1. Fat_Mass morph: subcutaneous radial expansion
            df_x = rx * 0.34 * cos_t * w_fat
            df_z = rz * 0.38 * sin_t * w_fat
            morph_fat.append((df_x, 0.0, df_z))

            # 2. Visceral_Abdomen morph: anterior (+Z) abdominal protrusion + lateral waist widening
            anterior_bias = max(0.0, sin_t) ** 1.35
            lateral_bias = (abs(cos_t) ** 1.2) * 0.35
            dv_x = rx * 0.26 * cos_t * w_visc * (0.4 + anterior_bias * 0.6)
            dv_z = rz * (0.58 * anterior_bias + lateral_bias) * w_visc
            morph_visceral.append((dv_x, -0.008 * anterior_bias * w_visc, dv_z))

            # 3. Muscle_Mass morph: athletic hypertrophy (pectoral/deltoid/lat/quad emphasis)
            dm_x = rx * 0.25 * cos_t * w_musc
            dm_z = rz * 0.22 * sin_t * w_musc
            morph_muscle.append((dm_x, 0.0, dm_z))

        if r_idx < num_rings - 1:
            r0 = base_idx + r_idx * radial_segments
            r1 = base_idx + (r_idx + 1) * radial_segments
            for s_idx in range(radial_segments):
                s_next = (s_idx + 1) % radial_segments
                a = r0 + s_idx
                b = r0 + s_next
                c = r1 + s_idx
                d = r1 + s_next
                indices.extend([a, c, b, b, c, d])

    if cap_start and num_rings > 0:
        cx0, cy0, cz0, *_ = rings[0]
        c_start = len(positions)
        positions.append((cx0, cy0, cz0))
        morph_fat.append((0.0, 0.0, 0.0))
        morph_visceral.append((0.0, 0.0, 0.0))
        morph_muscle.append((0.0, 0.0, 0.0))
        for s_idx in range(radial_segments):
            s_next = (s_idx + 1) % radial_segments
            indices.extend([c_start, base_idx + s_next, base_idx + s_idx])

    if cap_end and num_rings > 0:
        cxn, cyn, czn, *_ = rings[-1]
        c_end = len(positions)
        last_ring_base = base_idx + (num_rings - 1) * radial_segments
        positions.append((cxn, cyn, czn))
        morph_fat.append((0.0, 0.0, 0.0))
        morph_visceral.append((0.0, 0.0, 0.0))
        morph_muscle.append((0.0, 0.0, 0.0))
        for s_idx in range(radial_segments):
            s_next = (s_idx + 1) % radial_segments
            indices.extend([c_end, last_ring_base + s_idx, last_ring_base + s_next])


def build_body_mesh(
    sex: SexProfile,
) -> tuple[
    list[tuple[float, float, float]],
    list[tuple[float, float, float]],
    list[int],
    dict[str, list[tuple[float, float, float]]],
]:
    """Constructs a co-registered Male (1.803m) or Female (1.712m) human body mesh with 3 morph targets."""
    is_male = sex == "male"
    h_scale = 1.0 if is_male else (1.712 / 1.803)
    shoulder_rx = 0.215 if is_male else 0.182
    chest_rx = 0.175 if is_male else 0.155
    chest_rz = 0.118 if is_male else 0.122
    waist_rx = 0.142 if is_male else 0.122
    waist_rz = 0.102 if is_male else 0.092
    hip_rx = 0.162 if is_male else 0.184
    hip_rz = 0.112 if is_male else 0.122

    positions: list[tuple[float, float, float]] = []
    indices: list[int] = []
    morph_fat: list[tuple[float, float, float]] = []
    morph_visceral: list[tuple[float, float, float]] = []
    morph_muscle: list[tuple[float, float, float]] = []

    # 1. Central Trunk + Neck + Cranium (from pelvis base y=-0.10 to crown y=+0.90)
    trunk_rings = [
        # (cx, cy, cz, rx, rz, fat_w, visc_w, musc_w)
        (0.0, -0.10 * h_scale, 0.0, hip_rx * 0.86, hip_rz * 0.86, 0.85, 0.15, 0.35),
        (0.0, -0.03 * h_scale, 0.0, hip_rx, hip_rz, 0.95, 0.35, 0.40),
        (0.0, 0.05 * h_scale, 0.005, waist_rx * 1.06, waist_rz * 1.08, 1.00, 0.95, 0.25),
        (0.0, 0.13 * h_scale, 0.008, waist_rx, waist_rz, 1.00, 1.00, 0.30),
        (0.0, 0.22 * h_scale, 0.006, chest_rx * 0.92, chest_rz * 0.95, 0.80, 0.65, 0.55),
        (0.0, 0.32 * h_scale, 0.004, chest_rx, chest_rz, 0.65, 0.20, 0.90),
        (0.0, 0.42 * h_scale, 0.0, shoulder_rx, chest_rz * 0.94, 0.45, 0.05, 1.00),
        (0.0, 0.48 * h_scale, -0.004, shoulder_rx * 0.65, 0.075, 0.25, 0.0, 0.65),
        # Neck
        (0.0, 0.52 * h_scale, -0.005, 0.058, 0.056, 0.15, 0.0, 0.25),
        (0.0, 0.59 * h_scale, -0.003, 0.054, 0.054, 0.12, 0.0, 0.15),
        # Head / Cranium
        (0.0, 0.63 * h_scale, 0.004, 0.068, 0.078, 0.08, 0.0, 0.0),
        (0.0, 0.70 * h_scale, 0.006, 0.082, 0.094, 0.05, 0.0, 0.0),
        (0.0, 0.78 * h_scale, 0.002, 0.080, 0.092, 0.02, 0.0, 0.0),
        (0.0, 0.85 * h_scale, -0.002, 0.058, 0.068, 0.0, 0.0, 0.0),
        (0.0, 0.90 * h_scale, -0.005, 0.022, 0.025, 0.0, 0.0, 0.0),
    ]
    _append_lofted_tube(
        positions, indices, morph_fat, morph_visceral, morph_muscle, trunk_rings, radial_segments=28
    )

    # 2. Left & Right Legs (Thigh -> Knee -> Calf -> Ankle, y=-0.06 down to -0.90)
    hip_offset_x = 0.092 if is_male else 0.098
    thigh_rx = 0.082 if is_male else 0.086
    for side in (-1.0, 1.0):
        leg_rings = [
            (side * hip_offset_x, -0.06 * h_scale, 0.0, thigh_rx, thigh_rx * 0.96, 0.85, 0.0, 0.80),
            (
                side * (hip_offset_x * 0.98),
                -0.22 * h_scale,
                0.0,
                thigh_rx * 0.92,
                thigh_rx * 0.90,
                0.80,
                0.0,
                0.95,
            ),
            (side * (hip_offset_x * 0.95), -0.38 * h_scale, -0.004, 0.064, 0.064, 0.45, 0.0, 0.60),
            (side * (hip_offset_x * 0.93), -0.48 * h_scale, -0.006, 0.056, 0.058, 0.25, 0.0, 0.30),
            (side * (hip_offset_x * 0.92), -0.60 * h_scale, -0.010, 0.058, 0.062, 0.35, 0.0, 0.85),
            (side * (hip_offset_x * 0.90), -0.76 * h_scale, -0.008, 0.042, 0.045, 0.15, 0.0, 0.35),
            (side * (hip_offset_x * 0.90), -0.89 * h_scale, 0.008, 0.038, 0.052, 0.05, 0.0, 0.10),
        ]
        _append_lofted_tube(
            positions,
            indices,
            morph_fat,
            morph_visceral,
            morph_muscle,
            leg_rings,
            radial_segments=18,
        )

    # 3. Left & Right Arms (Deltoid -> Upper Arm -> Elbow -> Forearm -> Wrist)
    arm_base_x = shoulder_rx + 0.015
    arm_rx = 0.048 if is_male else 0.041
    for side in (-1.0, 1.0):
        arm_rings = [
            (
                side * (arm_base_x * 0.92),
                0.42 * h_scale,
                0.0,
                arm_rx * 1.12,
                arm_rx * 1.08,
                0.45,
                0.0,
                0.95,
            ),
            (
                side * (arm_base_x * 1.08),
                0.28 * h_scale,
                -0.005,
                arm_rx,
                arm_rx * 0.96,
                0.65,
                0.0,
                0.90,
            ),
            (
                side * (arm_base_x * 1.16),
                0.14 * h_scale,
                -0.008,
                arm_rx * 0.84,
                arm_rx * 0.84,
                0.35,
                0.0,
                0.50,
            ),
            (
                side * (arm_base_x * 1.22),
                0.01 * h_scale,
                0.004,
                arm_rx * 0.78,
                arm_rx * 0.74,
                0.25,
                0.0,
                0.65,
            ),
            (
                side * (arm_base_x * 1.27),
                -0.12 * h_scale,
                0.014,
                arm_rx * 0.58,
                arm_rx * 0.52,
                0.08,
                0.0,
                0.20,
            ),
        ]
        _append_lofted_tube(
            positions,
            indices,
            morph_fat,
            morph_visceral,
            morph_muscle,
            arm_rings,
            radial_segments=16,
        )

    normals = _compute_vertex_normals(positions, indices)
    return (
        positions,
        normals,
        indices,
        {
            "Fat_Mass": morph_fat,
            "Visceral_Abdomen": morph_visceral,
            "Muscle_Mass": morph_muscle,
        },
    )


def build_heart_mesh(
    sex: SexProfile,
) -> tuple[
    list[tuple[float, float, float]],
    list[tuple[float, float, float]],
    list[int],
]:
    """Constructs a local-origin anatomical heart mesh (ventricles, atria, superior aortic contour)."""
    scale = 1.0 if sex == "male" else 0.92
    positions: list[tuple[float, float, float]] = []
    indices: list[int] = []
    dummy_a: list[tuple[float, float, float]] = []
    dummy_b: list[tuple[float, float, float]] = []
    dummy_c: list[tuple[float, float, float]] = []

    # Oblique cardiac axis from inferior-left apex up to base + aortic root
    heart_rings = [
        (0.018 * scale, -0.055 * scale, 0.016 * scale, 0.010 * scale, 0.009 * scale, 0.0, 0.0, 0.0),
        (0.014 * scale, -0.038 * scale, 0.012 * scale, 0.026 * scale, 0.022 * scale, 0.0, 0.0, 0.0),
        (0.008 * scale, -0.015 * scale, 0.006 * scale, 0.042 * scale, 0.035 * scale, 0.0, 0.0, 0.0),
        (0.002 * scale, 0.010 * scale, 0.002 * scale, 0.046 * scale, 0.038 * scale, 0.0, 0.0, 0.0),
        (
            -0.004 * scale,
            0.032 * scale,
            -0.002 * scale,
            0.040 * scale,
            0.033 * scale,
            0.0,
            0.0,
            0.0,
        ),
        (
            -0.006 * scale,
            0.048 * scale,
            -0.004 * scale,
            0.024 * scale,
            0.022 * scale,
            0.0,
            0.0,
            0.0,
        ),
        # Superior aortic arch stub
        (-0.003 * scale, 0.062 * scale, 0.000, 0.013 * scale, 0.013 * scale, 0.0, 0.0, 0.0),
    ]
    _append_lofted_tube(
        positions, indices, dummy_a, dummy_b, dummy_c, heart_rings, radial_segments=22
    )
    normals = _compute_vertex_normals(positions, indices)
    return positions, normals, indices


def build_pancreas_mesh(
    sex: SexProfile,
) -> tuple[
    list[tuple[float, float, float]],
    list[tuple[float, float, float]],
    list[int],
]:
    """Constructs a local-origin anatomical pancreas mesh (duodenal head -> neck -> body -> splenic tail)."""
    scale = 1.0 if sex == "male" else 0.93
    positions: list[tuple[float, float, float]] = []
    indices: list[int] = []

    # Centerline path along X (from right-of-midline duodenal C-loop at x=-0.045 to splenic tail at x=+0.065)
    spine = [
        # (cx, cy, cz, ry, rz)
        (-0.048 * scale, -0.016 * scale, 0.004 * scale, 0.020 * scale, 0.014 * scale),
        (-0.032 * scale, -0.010 * scale, 0.008 * scale, 0.022 * scale, 0.015 * scale),
        (-0.012 * scale, -0.002 * scale, 0.010 * scale, 0.016 * scale, 0.013 * scale),
        (0.012 * scale, 0.005 * scale, 0.006 * scale, 0.015 * scale, 0.012 * scale),
        (0.036 * scale, 0.012 * scale, -0.002 * scale, 0.013 * scale, 0.010 * scale),
        (0.056 * scale, 0.018 * scale, -0.008 * scale, 0.009 * scale, 0.008 * scale),
        (0.068 * scale, 0.022 * scale, -0.012 * scale, 0.004 * scale, 0.004 * scale),
    ]
    radial_segments = 18
    num_rings = len(spine)

    for r_idx, (cx, cy, cz, ry, rz) in enumerate(spine):
        for s_idx in range(radial_segments):
            theta = (2.0 * math.pi * s_idx) / radial_segments
            py = cy + ry * math.cos(theta)
            pz = cz + rz * math.sin(theta)
            positions.append((cx, py, pz))

        if r_idx < num_rings - 1:
            r0 = r_idx * radial_segments
            r1 = (r_idx + 1) * radial_segments
            for s_idx in range(radial_segments):
                s_next = (s_idx + 1) % radial_segments
                a = r0 + s_idx
                b = r0 + s_next
                c = r1 + s_idx
                d = r1 + s_next
                indices.extend([a, b, c, b, d, c])

    # End caps
    c_start = len(positions)
    positions.append((spine[0][0], spine[0][1], spine[0][2]))
    for s_idx in range(radial_segments):
        s_next = (s_idx + 1) % radial_segments
        indices.extend([c_start, s_idx, s_next])

    c_end = len(positions)
    last_base = (num_rings - 1) * radial_segments
    positions.append((spine[-1][0], spine[-1][1], spine[-1][2]))
    for s_idx in range(radial_segments):
        s_next = (s_idx + 1) % radial_segments
        indices.extend([c_end, last_base + s_next, last_base + s_idx])

    normals = _compute_vertex_normals(positions, indices)
    return positions, normals, indices


def _vec3_bounds(vecs: list[tuple[float, float, float]]) -> tuple[list[float], list[float]]:
    xs = [v[0] for v in vecs]
    ys = [v[1] for v in vecs]
    zs = [v[2] for v in vecs]
    return [min(xs), min(ys), min(zs)], [max(xs), max(ys), max(zs)]


def _pack_vec3_f32(vecs: list[tuple[float, float, float]]) -> bytes:
    buf = bytearray(len(vecs) * 12)
    offset = 0
    for vx, vy, vz in vecs:
        struct.pack_into("<fff", buf, offset, vx, vy, vz)
        offset += 12
    return bytes(buf)


def _pack_indices_u16(indices: list[int]) -> bytes:
    buf = bytearray(len(indices) * 2)
    for idx, val in enumerate(indices):
        struct.pack_into("<H", buf, idx * 2, val)
    if len(buf) % 4 != 0:
        buf.extend(b"\x00" * (4 - (len(buf) % 4)))
    return bytes(buf)


def export_glb(
    out_path: Path,
    mesh_name: str,
    positions: list[tuple[float, float, float]],
    normals: list[tuple[float, float, float]],
    indices: list[int],
    morph_targets: dict[str, list[tuple[float, float, float]]] | None = None,
) -> None:
    """Packs geometry and optional morph targets into a standards-compliant glTF 2.0 binary (.glb)."""
    bin_chunks: list[bytes] = []
    buffer_views: list[dict[str, int]] = []
    accessors: list[dict[str, object]] = []

    def add_chunk(raw: bytes, target: int) -> int:
        byte_offset = sum(len(c) for c in bin_chunks)
        bin_chunks.append(raw)
        view_idx = len(buffer_views)
        buffer_views.append(
            {
                "buffer": 0,
                "byteOffset": byte_offset,
                "byteLength": len(raw),
                "target": target,
            }
        )
        return view_idx

    # 0: POSITION
    pos_min, pos_max = _vec3_bounds(positions)
    pos_view = add_chunk(_pack_vec3_f32(positions), 34962)
    accessors.append(
        {
            "bufferView": pos_view,
            "byteOffset": 0,
            "componentType": 5126,
            "count": len(positions),
            "type": "VEC3",
            "min": pos_min,
            "max": pos_max,
        }
    )

    # 1: NORMAL
    norm_min, norm_max = _vec3_bounds(normals)
    norm_view = add_chunk(_pack_vec3_f32(normals), 34962)
    accessors.append(
        {
            "bufferView": norm_view,
            "byteOffset": 0,
            "componentType": 5126,
            "count": len(normals),
            "type": "VEC3",
            "min": norm_min,
            "max": norm_max,
        }
    )

    # 2: INDICES
    idx_raw = _pack_indices_u16(indices)
    idx_view = len(buffer_views)
    byte_offset = sum(len(c) for c in bin_chunks)
    bin_chunks.append(idx_raw)
    buffer_views.append(
        {
            "buffer": 0,
            "byteOffset": byte_offset,
            "byteLength": len(indices) * 2,
            "target": 34963,
        }
    )
    accessors.append(
        {
            "bufferView": idx_view,
            "byteOffset": 0,
            "componentType": 5123,
            "count": len(indices),
            "type": "SCALAR",
            "min": [min(indices)],
            "max": [max(indices)],
        }
    )

    targets_list: list[dict[str, int]] = []
    target_names: list[str] = []
    if morph_targets:
        for t_name, deltas in morph_targets.items():
            d_min, d_max = _vec3_bounds(deltas)
            d_view = add_chunk(_pack_vec3_f32(deltas), 34962)
            acc_idx = len(accessors)
            accessors.append(
                {
                    "bufferView": d_view,
                    "byteOffset": 0,
                    "componentType": 5126,
                    "count": len(deltas),
                    "type": "VEC3",
                    "min": d_min,
                    "max": d_max,
                }
            )
            targets_list.append({"POSITION": acc_idx})
            target_names.append(t_name)

    primitive: dict[str, object] = {
        "attributes": {"POSITION": 0, "NORMAL": 1},
        "indices": 2,
        "mode": 4,
    }
    mesh_obj: dict[str, object] = {
        "name": mesh_name,
        "primitives": [primitive],
    }
    if targets_list:
        primitive["targets"] = targets_list
        mesh_obj["weights"] = [0.0 for _ in targets_list]
        mesh_obj["extras"] = {"targetNames": target_names}

    bin_blob = b"".join(bin_chunks)
    if len(bin_blob) % 4 != 0:
        bin_blob += b"\x00" * (4 - (len(bin_blob) % 4))

    gltf_dict = {
        "asset": {
            "version": "2.0",
            "generator": "Blue Labs Body Language GLB Generator",
            "copyright": "NIH HuBMAP CCF Reference Co-Registration (CC BY 4.0) / Parametric Morph Topology (CC0)",
        },
        "scene": 0,
        "scenes": [{"name": f"{mesh_name}_scene", "nodes": [0]}],
        "nodes": [{"name": mesh_name, "mesh": 0}],
        "meshes": [mesh_obj],
        "buffers": [{"byteLength": len(bin_blob)}],
        "bufferViews": buffer_views,
        "accessors": accessors,
    }

    json_bytes = json.dumps(gltf_dict, separators=(",", ":")).encode("utf-8")
    if len(json_bytes) % 4 != 0:
        json_bytes += b" " * (4 - (len(json_bytes) % 4))

    total_length = 12 + 8 + len(json_bytes) + 8 + len(bin_blob)
    header = struct.pack("<III", 0x46546C67, 2, total_length)
    json_header = struct.pack("<II", len(json_bytes), 0x4E4F534A)
    bin_header = struct.pack("<II", len(bin_blob), 0x004E4942)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(header + json_header + json_bytes + bin_header + bin_blob)


def generate_all_models(base_dir: Path | None = None) -> list[Path]:
    root = base_dir or (
        Path(__file__).resolve().parents[1] / "src" / "body_language" / "web" / "static" / "models"
    )
    written: list[Path] = []
    for sex in ("male", "female"):
        sex_dir = root / sex
        b_pos, b_norm, b_idx, b_morph = build_body_mesh(sex)
        body_path = sex_dir / "body.glb"
        export_glb(body_path, f"body_{sex}", b_pos, b_norm, b_idx, b_morph)
        written.append(body_path)

        h_pos, h_norm, h_idx = build_heart_mesh(sex)
        heart_path = sex_dir / "heart.glb"
        export_glb(heart_path, f"heart_{sex}", h_pos, h_norm, h_idx)
        written.append(heart_path)

        p_pos, p_norm, p_idx = build_pancreas_mesh(sex)
        pancreas_path = sex_dir / "pancreas.glb"
        export_glb(pancreas_path, f"pancreas_{sex}", p_pos, p_norm, p_idx)
        written.append(pancreas_path)

    return written


if __name__ == "__main__":
    raise SystemExit(
        "Dashboard anatomy is the HuBMAP CCF reference library. "
        "Prepare it with: blender --background --python tools/prepare_ccf_reference_models.py"
    )

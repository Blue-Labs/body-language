# Blue Labs: Body Language — 3D Anatomical Digital Twin Specification

## 1. Objective
Upgrade `HolographicTwinController` in `src/body_language/web/static/js/three_twin.js` (Mode 1: `"twin"`, while preserving Mode 2 `"ribbon"` and Mode 3 `"geofence"`) from a single procedural wireframe icosahedron to an anatomically accurate, multi-mesh **3D Holographic Digital Twin** supporting **Male** and **Female** biological profiles.

The 3D Digital Twin consists of three distinct, co-registered anatomical layers per biological sex (`male` / `female`):
1. **Outer Body Shell (`/static/models/{sex}/body.glb`)**: Dynamically scales or morphs based on user **Height (`height_cm`)**, **Weight (`weight_kg`)**, **Body Fat % (`body_fat_pct`)**, **Visceral Fat (`visceral_fat_rating`)**, and **Muscle Mass (`muscle_mass_kg`)** from the Ablegrid `FI2016LB` BIA scale.
2. **Heart Mesh (`/static/models/{sex}/heart.glb`)**: Positioned inside the thoracic cavity; performs phase-continuous radial systolic/diastolic pulsation driven by live `heart_rate` (BPM) telemetry from the Galaxy Watch 9 / S26 Ultra.
3. **Pancreas Mesh (`/static/models/{sex}/pancreas.glb`)**: Positioned inside the abdominal cavity; modulates emissive color and pulse frequency based on live Dexcom G7 canonical `value_mg_dl` (`mg/dL`, independent of display unit `mg/dL` vs `mmol/L`) and `rate_of_change` (`mg/dL/min`).

---

## 2. Open-Access 3D Asset Sources, Co-Registration & Licensing

### A. Primary Co-Registered Medical Reference Source (`.glb`)
* **Source**: **NIH HuBMAP — Common Coordinate Framework (CCF) / Human Reference Atlas (HRA) 3D Reference Object Library**
* **Portal & Releases**:
  * `https://humanatlas.io/3d-reference-library`
  * `https://hubmapconsortium.github.io/ccf/pages/ccf-3d-reference-library.html`
  * `https://github.com/hubmapconsortium/ccf-releases` (`v1.2/models` and `v2.1`)
* **License**: Creative Commons Attribution 4.0 International (**CC BY 4.0**).
  * **Attribution Requirement**: Include a credit line in the 3D Viewport Tunables overlay (`#modal-tunables` or card footer): *"3D Reference Anatomy: NIH HuBMAP Common Coordinate Framework (CC BY 4.0)"*.
* **Reference Assets & Canonical Subject Dimensions**:
  * **Visible Human Male** ($H_{\text{ref,male}} = 180.3\text{ cm}$, $W_{\text{ref,male}} \approx 90.3\text{ kg}$): `VH_M_Skin.glb`, `VH_M_Heart.glb`, `VH_M_Pancreas.glb`.
  * **Visible Human Female** ($H_{\text{ref,female}} = 171.2\text{ cm}$, $W_{\text{ref,female}} \approx 75.0\text{ kg}$): `VH_F_Skin.glb`, `VH_F_Heart.glb`, `VH_F_Pancreas.glb`.
* **Co-Registration & Coordinate Normalization Rule**:
  * Within a single sex (`VH_M_*` or `VH_F_*`), HuBMAP CCF meshes share an identical spatial origin and coordinate system, so `VH_M_Heart.glb` and `VH_M_Pancreas.glb` register directly inside `VH_M_Skin.glb` (and likewise for `VH_F_*`).
  * However, the Male and Female CCF datasets have separate world-space bounding boxes and origins. When normalizing `body.glb` into the Three.js viewport (centering $(X, Z)$ at $0$ and mapping canonical height to scene meters), compute the baseline transform matrix $M_{\text{norm,sex}}$ from the unscaled `body.glb` bounding box (`THREE.Box3`) and apply that **exact same** $M_{\text{norm,sex}}$ baseline transform to `heart.glb` and `pancreas.glb` so internal organ registration is preserved.

### B. Parametric Male & Female Body Meshes (Morph-Target Path)
Non-uniform $(X, Z)$ scaling of a static skin mesh alters limb and head width alongside the torso. For localized body-composition morphing, use a base body mesh with **glTF Morph Targets (Blender Shape Keys)**:
* **Recommended Source (Public Domain)**: **MakeHuman Community / MPFB2 (MakeHuman Plugin for Blender)**
  * **URL**: `http://www.makehumancommunity.org/`
  * **License**: **CC0 (Public Domain)** for exported meshes.
  * **Workflow**: Generate low/mid-poly Male and Female meshes (`hm08` or `game_engine` topology) in Blender via MPFB2 with three shape keys exported into `mesh.morphTargetDictionary`:
    1. `Fat_Mass` (subcutaneous adiposity driven by `body_fat_pct`)
    2. `Visceral_Abdomen` (anterior abdominal wall expansion driven by `visceral_fat_rating`)
    3. `Muscle_Mass` (skeletal muscle hypertrophy driven by `muscle_mass_kg` / `lean_body_mass_kg`)
  * **Organ Anchor Placement**: Because MakeHuman meshes do not share the NIH HuBMAP CCF origin, when a MakeHuman `body.glb` is used, `heart.glb` and `pancreas.glb` must be parented to explicit anatomical anchor nodes (`thoracicHeartAnchor` at $\approx (0.04, 0.28, 0.05)\text{ m}$ relative to torso center, `abdominalPancreasAnchor` at $\approx (0.01, 0.08, 0.02)\text{ m}$) rather than relying on raw CCF world coordinates.
* **Note on SMPL / SMPL-X**: SMPL-family body models (`https://smpl.is.tue.mpg.de/`) carry a restrictive non-commercial research license and **must not** be bundled or redistributed on `bodylanguage.blue-labs.org`.

### C. Secondary Source for Clean Low-Poly Organ Shells
* **Source**: **Z-Anatomy & BodyParts3D (Database Center for Life Science)**
  * **URLs**: `https://github.com/Z-Anatomy/Models-of-human-anatomy` and `https://lifesciencedb.jp/bp3d/` (`FMA7088` Heart, `FMA7198` Pancreas)
  * **License**: **CC BY-SA 4.0** / **CC BY-SA 2.1**
  * **Isolation Rule**: Because CC BY-SA is share-alike, any organ mesh sourced from Z-Anatomy or BodyParts3D must remain an independent `.glb` file (`heart.glb`, `pancreas.glb`) and must not be merged into a single binary with CC0/CC-BY meshes.

### D. Geometry Budget & Runtime Material Override
* **Triangle Budget**: Decimate source meshes during asset preparation so total scene geometry stays within:
  * `body.glb`: $\le 15,000$ triangles
  * `heart.glb`: $\le 5,000$ triangles
  * `pancreas.glb`: $\le 4,000$ triangles
* **Holographic X-Ray Material Replacement**: Raw medical `.glb` files ship with opaque PBR materials that occlude internal organs, while raw `wireframe: true` on dense meshes turns into an illegible solid cloud. At load time, `HolographicTwinController` must traverse loaded `.glb` scenes and replace materials:
  * **Outer Body Shell**: Translucent holographic surface (`MeshPhysicalMaterial` or custom Fresnel `ShaderMaterial`, `transparent: true`, `opacity: 0.16`, `depthWrite: false`, `side: THREE.DoubleSide`) paired with a sparse wireframe/edge overlay (`opacity: 0.22`, `depthWrite: false`) so the internal Heart and Pancreas render with full depth clarity.
  * **Heart & Pancreas Meshes**: Emissive inner core (`MeshStandardMaterial` or `MeshBasicMaterial` with `transparent: true`, `opacity: 0.85`, `depthWrite: true`) + high-contrast wireframe overlay (`opacity: 0.92`).

---

## 3. File Organization, Import Map & Viewport Hydration

### A. Static Model Directory Layout
```text
src/body_language/web/static/models/
├── male/
│   ├── body.glb
│   ├── heart.glb
│   └── pancreas.glb
└── female/
    ├── body.glb
    ├── heart.glb
    └── pancreas.glb
```

### B. Import Map in `src/body_language/web/templates/base.html.j2`
Update the `<script type="importmap">` in `base.html.j2` so `three/addons/` resolves `GLTFLoader` (and `DRACOLoader` only if Draco compression is used) from the matching `three@0.172.0` CDN release:
```html
<script type="importmap">
{
  "imports": {
    "three": "https://cdn.jsdelivr.net/npm/three@0.172.0/build/three.module.js",
    "three/addons/": "https://cdn.jsdelivr.net/npm/three@0.172.0/examples/jsm/"
  }
}
</script>
```

### C. Viewport Container Data Attributes in `src/body_language/web/templates/dashboard.html.j2`
`HolographicTwinController` mounts into `#three-twin-viewport` (which dynamically creates its `<canvas>`). Pass initial numeric biometric state on `#three-twin-viewport` so initial render matches the user's profile and latest snapshot before the first WebSocket packet arrives:
```html
<div
  id="three-twin-viewport"
  data-biological-sex="{{ user_biological_sex | default('male') }}"
  data-height-cm="{{ user_height_cm | default(180.0) }}"
  data-weight-kg="{{ initial_weight_kg | default(82.5) }}"
  data-body-fat-pct="{{ initial_bf_pct | default(18.4) }}"
  data-visceral-fat="{{ initial_visceral_fat | default(8.5) }}"
  data-muscle-mass-kg="{{ initial_muscle_mass_kg | default(36.2) }}"
  data-glucose-mg-dl="{{ initial_glucose_mg_dl | default(104) }}"
  data-glucose-roc="{{ initial_glucose_roc | default(0.0) }}"
  data-heart-rate-bpm="{{ initial_hr_bpm | default(68.0) }}"
></div>
```

### D. Graceful Procedural Fallback
If `.glb` files are absent in `/static/models/{sex}/` or fail to fetch (e.g., offline or in unit test environments), `HolographicTwinController` must seamlessly construct a procedural multi-mesh anatomical fallback inside `this.twinGroup`:
* **Outer Torso Shell**: Translucent wireframe capsule/cylinder torso (`this.bodyMesh`) that responds to height/weight/BIA scaling.
* **Thoracic Heart**: Crimson pulsing icosahedron (`this.heartMesh`, positioned at thoracic left-of-midline) that responds to `heartRateBpm`.
* **Abdominal Pancreas**: Elongated ellipsoid/capsule (`this.pancreasMesh`, positioned in the upper abdomen) that responds to `glucoseMgDl` and `glucoseRateOfChange`.
* Maintain `this.coreMesh` as an alias to `this.heartMesh` (or root twin mesh) and `this.material` as an alias to the glucose-reactive material so existing consumers and unit tests remain backward-compatible.

---

## 4. Scene Graph Hierarchy, Biometric Scaling & Organ Kinematics

### 1. Scene Graph Decoupling (Preventing Non-Uniform Organ Distortion)
Applying a non-uniform scale $(S_{xz}, S_y, S_{xz})$ to a parent group distorts child organs and turns radial heart pulsation into an ellipsoid. `this.twinGroup` must separate the outer shell from the internal organ anchors:
```text
this.twinGroup (THREE.Group — visible when activeMode === "twin")
├── this.bodyShellGroup (THREE.Group — receives somatic scale (S_xz, S_y, S_xz) and morph targets)
│   └── this.bodyMesh (loaded body.glb or procedural torso capsule)
└── this.organRigGroup (THREE.Group — tracks vertical stature S_y only; local organ scales remain uniform)
    ├── this.heartAnchor (THREE.Group — thoracic position scaled by S_y)
    │   └── this.heartMesh (loaded heart.glb or procedural heart; uniform scale S_heart(t))
    └── this.pancreasAnchor (THREE.Group — abdominal position scaled by S_y)
        └── this.pancreasMesh (loaded pancreas.glb or procedural pancreas; glucose shader/color)
```

### 2. Biological Sex Selection (`biological_sex`)
* Read `biological_sex` (`"male"` or `"female"`) from `#three-twin-viewport` (`dataset.biologicalSex`) on init, and hot-swap assets if a `domain === "profile"` update changes `biological_sex`.
* Load `/static/models/{biological_sex}/{body,heart,pancreas}.glb`.

### 3. Height, Weight & BIA Composition Adjustment (Outer Body Shell)
* **Height Scaling ($Y$-axis)**:
  Normalize against the reference mesh stature ($H_{\text{ref}} = 180.3\text{ cm}$ for Visible Human Male / $175.0\text{ cm}$ for MakeHuman Male; $171.2\text{ cm}$ for Visible Human Female / $162.0\text{ cm}$ for MakeHuman Female):
  $$S_y = \operatorname{clamp}\left(\frac{\text{height\_cm}}{H_{\text{ref}}},\; 0.70,\; 1.35\right)$$
* **Weight & Body Composition Adjustment**:
  * **Case 1 — Morph-Target Body Mesh (`mesh.morphTargetInfluences` present)**:
    Apply `(S_y, S_y, S_y)` isometric stature scaling to `this.bodyShellGroup` and drive shape keys using sex-specific physiological ranges aligned with `src/body_language/ingestion/scale_bia.py`:
    * `Fat_Mass`:
      * Male: $\operatorname{clamp}\left(\frac{\text{body\_fat\_pct} - 6.0}{38.0 - 6.0},\; 0.0,\; 1.0\right)$
      * Female: $\operatorname{clamp}\left(\frac{\text{body\_fat\_pct} - 12.0}{45.0 - 12.0},\; 0.0,\; 1.0\right)$
    * `Visceral_Abdomen` (`scale_bia.py` outputs `1.0`–`30.0`):
      $$w_{\text{visceral}} = \operatorname{clamp}\left(\frac{\text{visceral\_fat\_rating} - 1.0}{29.0},\; 0.0,\; 1.0\right)$$
    * `Muscle_Mass` (normalized via Skeletal Muscle Mass Index $\text{SMMI} = \frac{\text{muscle\_mass\_kg}}{(\text{height\_cm}/100)^2}$):
      $$w_{\text{muscle}} = \operatorname{clamp}\left(\frac{\text{SMMI} - 6.5}{13.5 - 6.5},\; 0.0,\; 1.0\right)$$
  * **Case 2 — Static Body Mesh (e.g., NIH HuBMAP Skin or Procedural Fallback)**:
    Because body volume/mass scales as $W \propto S_y \cdot S_{xz}^2$ and $\text{BMI} = W / H^2 \propto S_{xz}^2 / S_y$, the cross-sectional scale factor $S_{xz}$ relative to reference $\text{BMI}_{\text{ref}} = 22.0$ is:
    $$S_{xz,\text{bmi}} = \sqrt{S_y \cdot \frac{\text{BMI}}{\text{BMI}_{\text{ref}}}}, \quad \text{where } \text{BMI} = \frac{\text{weight\_kg}}{(\text{height\_cm} / 100)^2}$$
    When `body_fat_pct` and `visceral_fat_rating` are also present, blend a subtle anterior-posterior ($Z$) visceral modifier so waist depth reflects central adiposity:
    $$S_x = \operatorname{clamp}(S_{xz,\text{bmi}},\; 0.72,\; 1.45), \quad S_z = \operatorname{clamp}\left(S_{xz,\text{bmi}} \cdot \left(1.0 + 0.08 \cdot \frac{\text{visceral\_fat\_rating} - 8.0}{22.0}\right),\; 0.72,\; 1.55\right)$$
    Apply `(S_x, S_y, S_z)` strictly to `this.bodyShellGroup`. Position `this.heartAnchor` and `this.pancreasAnchor` using `S_y` so internal organs stay anchored in the thorax/abdomen without non-uniform distortion.

### 4. Heart Mesh Pulsation (`heart.glb`)
* **Anchor**: Thoracic cavity (slightly left of midline, behind sternum).
* **Visual Material**: High-opacity emissive crimson/magenta (`0xff2a5f`) inner core + wireframe overlay.
* **Phase-Continuous Heartbeat Kinematics**:
  Driven by `this.heartRateBpm` (updated via WebSocket `domain === "heart_rate"` or `target_id === "watch-hr-current"`):
  * To prevent phase jumps when `heartRateBpm` changes dynamically, integrate phase $\phi \in [0, 1)$ incrementally using frame delta time $\Delta t$ (in seconds, clamped to $\le 0.1\text{ s}$):
    $$f = \frac{\operatorname{clamp}(\text{heartRateBpm},\; 35,\; 220)}{60.0}\text{ Hz}$$
    $$\phi_{k} = \left(\phi_{k-1} + \Delta t \cdot f\right) \bmod 1.0$$
  * **Two-Peak Systolic / Dicrotic Cardiac Waveform**:
    $$P(\phi) = \exp\left(-40(\phi - 0.15)^2\right) + 0.35\exp\left(-60(\phi - 0.32)^2\right)$$
  * **Uniform Radial Scale & Emissive Pulse**:
    $$S_{\text{heart}}(t) = 1.0 + 0.12 \cdot P(\phi)$$
    Apply `this.heartMesh.scale.setScalar(S_heart)` and modulate heart material opacity/emissive intensity by $0.70 + 0.30 \cdot P(\phi)$.

### 5. Pancreas Mesh Telemetry (`pancreas.glb`)
* **Anchor**: Upper abdomen (posterior to stomach, extending from duodenum toward spleen).
* **Glucose State & Rate-of-Change Mapping**:
  Driven by canonical Dexcom G7 readings in `mg/dL` (`this.glucoseMgDl`, always evaluated in `mg/dL` even when the user's UI preference is `mmol/L`) and `this.glucoseRateOfChange` (`mg/dL/min`):
  * **Hypoglycemic Alert ($< 70\text{ mg/dL}$)**: Rapid high-urgency amber-orange pulse (`0xff9100`, pulse frequency $2.2\text{ Hz}$).
  * **In-Range ($70\text{–}140\text{ mg/dL}$)**: Calm cyan/emerald glow (`0x00e5ff`, steady or slow $0.4\text{ Hz}$ shimmer).
  * **Elevated ($141\text{–}180\text{ mg/dL}$)**: Warm amber warning glow (`0xffb300`, $0.9\text{ Hz}$ pulse).
  * **Hyperglycemic Alert ($> 180\text{ mg/dL}$)**: High-contrast crimson-magenta alert pulse (`0xff3b5c`, $1.6\text{ Hz}$ pulse).
  * **Rate-of-Change Modulation**: Scale the pancreas glow pulse speed by $1.0 + 0.25 \cdot \min(4.0, |\text{rate\_of\_change}|)$ so rapid rises/drops ($\ge 2\text{ mg/dL/min}$) visually accelerate the pancreatic activity ring.

---

## 5. Backend & WebSocket Telemetry Contract

To ensure `HolographicTwinController` receives numeric biometric values both on initial SSR page load (`GET /`) and over live WebSocket fanout (`/ws/telemetry`):

1. **`DashboardSnapshot` (`src/body_language/db/repository.py`)**:
   * Store latest numeric values alongside formatted display strings:
     * `biological_sex: str = "male"`
     * `height_cm: float = 180.0`
     * `birth_date: date = date(1980, 1, 1)`
     * `scale_weight_kg: float = 82.46`
     * `scale_bf_pct: float = 18.4`
     * `scale_visceral_fat: float = 8.5`
     * `scale_muscle_mass_kg: float = 36.2`
     * `glucose_mg_dl: int = 104`
     * `glucose_rate_of_change: float = 0.0`
     * `watch_hr_bpm: float = 68.0`
   * Populate these fields from `UserModel`, `TelemetryScaleModel`, `TelemetryGlucoseModel`, and `TelemetryVitalModel` during `verify_and_seed_default_user()`, `refresh_snapshot_from_db()`, `record_scale_reading()`, and `record_vital()`.

2. **Scale Broadcast Contract (`_commit_and_broadcast_scale_reading` in `src/body_language/main.py`)**:
   * Build `BiometricProfile` from `repository.snapshot` (`height_cm`, `birth_date`, `biological_sex`) instead of hardcoded constants.
   * Attach numeric composition metrics in `packet.extra` on the `domain="scale"` `TelemetryPacket` (and parse numeric strings gracefully in `three_twin.js` if `domain === "scale_bf"` arrives):
     ```python
     extra={
         "weight_kg": bia.weight_kg,
         "bmi": bia.bmi,
         "body_fat_pct": bia.body_fat_pct,
         "visceral_fat_rating": bia.visceral_fat_rating,
         "muscle_mass_kg": bia.muscle_mass_kg,
         "lean_body_mass_kg": bia.lean_body_mass_kg,
         "bmr_kcal": bia.bmr_kcal,
     }
     ```

3. **Glucose Broadcast Contract**:
   * Whenever a `domain="glucose"` packet is broadcast, `packet.value` or `packet.extra["value_mg_dl"]` must carry the numeric `mg/dL` reading along with `packet.extra["rate_of_change"]` and `packet.extra["trend_arrow"]`.

4. **Profile Biometrics Update (`POST /api/v1/profile/preferences`)**:
   * Allow optional `biological_sex` (`"male" | "female"`) and `height_cm` (`50.0`–`260.0`) fields on `ProfilePreferencesUpdate`, update `repository.snapshot` (and `UserModel` when DB is connected), and broadcast a `TelemetryPacket(event_type="three_uniform_update", domain="profile", extra={"biological_sex": ..., "height_cm": ...})` so the 3D Twin updates live without requiring a page reload.

---

## 6. Agent Implementation Checklist
1. [x] **Update `base.html.j2` & `dashboard.html.j2`**:
   - Add `"three/addons/": "https://cdn.jsdelivr.net/npm/three@0.172.0/examples/jsm/"` to `<script type="importmap">` in `src/body_language/web/templates/base.html.j2`.
   - Pass `data-biological-sex`, `data-height-cm`, `data-weight-kg`, `data-body-fat-pct`, `data-visceral-fat`, `data-muscle-mass-kg`, `data-glucose-mg-dl`, `data-glucose-roc`, and `data-heart-rate-bpm` on `#three-twin-viewport` in `src/body_language/web/templates/dashboard.html.j2`.
   - Add the CC BY 4.0 attribution note for NIH HuBMAP CCF 3D Reference Library.
2. [x] **Hydrate Numeric Snapshot & WebSocket Payloads (`repository.py` & `main.py`)**:
   - Extend `DashboardSnapshot` in `src/body_language/db/repository.py` with numeric fields (`biological_sex`, `height_cm`, `scale_weight_kg`, `scale_bf_pct`, `scale_visceral_fat`, `scale_muscle_mass_kg`, `glucose_mg_dl`, `glucose_rate_of_change`, `watch_hr_bpm`) and pass them into the `GET /` template context in `src/body_language/main.py`.
   - Include structured numeric `extra` fields (`weight_kg`, `bmi`, `body_fat_pct`, `visceral_fat_rating`, `muscle_mass_kg`, `lean_body_mass_kg`) on the `domain="scale"` WebSocket broadcast in `_commit_and_broadcast_scale_reading`.
   - Support optional `biological_sex` and `height_cm` updates in `POST /api/v1/profile/preferences` and broadcast `domain="profile"`.
3. [x] **Prepare Static 3D Model Directories**:
   - Create `src/body_language/web/static/models/male/` and `src/body_language/web/static/models/female/` for `body.glb`, `heart.glb`, and `pancreas.glb`.
4. [x] **Upgrade `HolographicTwinController` in `src/body_language/web/static/js/three_twin.js`**:
   - Preserve all three modes (`"twin"`, `"ribbon"`, `"geofence"`) and existing public properties (`this.heartRateBpm`, `this.glucoseMgDl`, `this.coreMesh`, `this.material`).
   - Build the decoupled `this.bodyShellGroup` + `this.organRigGroup` hierarchy with procedural anatomical fallback (torso shell + thoracic heart + abdominal pancreas) that upgrades in-place when `/static/models/{sex}/{body,heart,pancreas}.glb` load via `GLTFLoader`.
   - Apply translucent holographic X-ray materials (`depthWrite: false` on outer shell) so internal organs remain unobstructed.
   - Implement phase-continuous systolic/dicrotic heart pulsation ($\Delta t$ phase accumulator) isolated to `this.heartMesh`.
   - Implement distinct hypoglycemic ($<70$), in-range ($70\text{–}140$), elevated ($141\text{–}180$), and hyperglycemic ($>180$) pancreas states with rate-of-change pulse modulation.
   - Implement height/weight/BIA somatic scaling and morph-target mapping on `onTelemetryPacket` for `domain` values `"scale"`, `"scale_bf"`, `"heart_rate"`, `"glucose"`, and `"profile"`.
5. [x] **Verify Tests & Architectural Rules**:
   - Run `poetry run pytest -v` and ensure all unit tests pass (including the AST top-of-file imports enforcement in `tests/test_phase5_persistence_snapshot_purge.py`).

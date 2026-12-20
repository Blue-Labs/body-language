// Three.js Multi-Mode Futuristic Medical Visualization Engine:
// Mode 1: Translucent anatomical twin (HuBMAP CCF skin, heart, pancreas, and viscera)
// Mode 2: 3D Chrono-Metabolic Ribbon (Time vs Glucose vs HR)
// Mode 3: 3D Extruded Geofence & Posture Telemetry Pillars
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";

export class HolographicTwinController {
  static clamp(val, min, max) {
    return Math.min(max, Math.max(min, val));
  }

  static replaceGroupChildren(group, child) {
    group.clear();
    group.add(child);
  }

  static parseNumeric(raw, fallback = null) {
    if (typeof raw === "number" && Number.isFinite(raw)) return raw;
    if (typeof raw === "string") {
      const cleaned = raw.replace(/[^0-9.+-]/g, "");
      const parsed = Number.parseFloat(cleaned);
      if (Number.isFinite(parsed)) return parsed;
    }
    return fallback;
  }

  constructor(mountSelector = "#three-twin-viewport") {
    this.container = document.querySelector(mountSelector);
    if (!this.container) return;

    const ds = this.container.dataset || {};
    this.biologicalSex = ds.biologicalSex === "female" ? "female" : "male";
    this.heightCm =
      HolographicTwinController.parseNumeric(ds.heightCm) ||
      (this.biologicalSex === "female" ? 171.2 : 180.3);
    this.weightKg = HolographicTwinController.parseNumeric(ds.weightKg, 82.46);
    this.bodyFatPct = HolographicTwinController.parseNumeric(ds.bodyFatPct, 18.4);
    this.visceralFatRating = HolographicTwinController.parseNumeric(ds.visceralFat, 8.5);
    this.muscleMassKg = HolographicTwinController.parseNumeric(ds.muscleMassKg, 36.2);

    this.heartRateBpm = HolographicTwinController.parseNumeric(ds.heartRateBpm, 68.0);
    this.targetHeartRateBpm = this.heartRateBpm;
    this.glucoseMgDl = HolographicTwinController.parseNumeric(ds.glucoseMgDl, 104.0);
    this.glucoseRateOfChange = HolographicTwinController.parseNumeric(ds.glucoseRoc, 0.0);

    this.activeMode = "twin"; // "twin" | "ribbon" | "geofence"
    this.cardiacPhase = 0.0;
    this.pancreasPhase = 0.0;
    this.respirationPhase = 0.0;
    this.lastFrameTimeSec = null;

    this.baseBodyHeightCm = this.biologicalSex === "female" ? 171.2 : 180.3;
    this.bodyMorphMeshes = [];
    this.loadedSex = null;
    this.organsCoRegistered = false;
    this.heartBeatCenter = new THREE.Vector3();
    this.pancreasBeatCenter = new THREE.Vector3();

    this.initScene();
  }

  initScene() {
    const width = this.container.clientWidth || 640;
    const height = this.container.clientHeight || 360;

    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(32, width / height, 0.05, 50);
    this.camera.position.set(0.95, 0.22, 3.15);
    this.camera.lookAt(0, 0.02, 0);

    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    this.renderer.setSize(width, height);
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.12;
    this.container.replaceChildren(this.renderer.domElement);

    const hemi = new THREE.HemisphereLight(0xd5e4ff, 0x1b2838, 0.95);
    const keyLight = new THREE.DirectionalLight(0xfff7f0, 1.65);
    keyLight.position.set(1.6, 2.6, 2.4);
    const fillLight = new THREE.DirectionalLight(0x9eb6e8, 0.55);
    fillLight.position.set(-2.1, 1.1, 1.8);
    const rimLight = new THREE.DirectionalLight(0xf2f7ff, 0.4);
    rimLight.position.set(-0.4, 1.6, -2.4);
    this.scene.add(hemi, keyLight, fillLight, rimLight);

    const grid = new THREE.GridHelper(6, 16, 0x6e8ca8, 0x243848);
    grid.position.y = -1.05;
    const gridMats = Array.isArray(grid.material) ? grid.material : [grid.material];
    for (const mat of gridMats) {
      mat.transparent = true;
      mat.opacity = 0.28;
    }
    this.scene.add(grid);

    // Group A: 3D Anatomical Holographic Biometric Twin
    // Decouples outer body shell scaling/morphing from internal organ anchors
    this.twinGroup = new THREE.Group();
    this.bodyShellGroup = new THREE.Group();
    this.organRigGroup = new THREE.Group();
    this.heartAnchor = new THREE.Group();
    this.pancreasAnchor = new THREE.Group();

    this.heartLight = new THREE.PointLight(0xff2438, 4.5, 0.62, 2);
    this.heartLight.position.set(0, 0, 0.04);
    this.heartAnchor.add(this.heartLight);
    this.organRigGroup.add(this.heartAnchor, this.pancreasAnchor);
    this.twinGroup.add(this.bodyShellGroup, this.organRigGroup);
    this.scene.add(this.twinGroup);

    // Glass skin over solid organs. Wireframe overlays turn the reference shell into a cage.
    this.bodySurfaceMaterial = new THREE.MeshPhysicalMaterial({
      color: 0xa9c7f5,
      emissive: 0x163056,
      emissiveIntensity: 0.18,
      roughness: 0.42,
      metalness: 0.0,
      clearcoat: 0.4,
      clearcoatRoughness: 0.38,
      transparent: true,
      opacity: 0.46,
      depthWrite: false,
      side: THREE.FrontSide,
      polygonOffset: true,
      polygonOffsetFactor: 1,
      polygonOffsetUnits: 1,
    });
    this.muscleMaterial = new THREE.MeshPhysicalMaterial({
      color: 0x4f78d0,
      roughness: 0.55,
      metalness: 0.0,
      transparent: true,
      opacity: 0.28,
      depthWrite: false,
      side: THREE.FrontSide,
    });

    this.heartCoreMaterial = new THREE.MeshStandardMaterial({
      color: 0xff2438,
      emissive: 0xff1028,
      emissiveIntensity: 0.85,
      roughness: 0.28,
      toneMapped: false,
    });
    this.pancreasCoreMaterial = new THREE.MeshStandardMaterial({
      color: 0x3dcfc4,
      emissive: 0x0e6e68,
      emissiveIntensity: 0.28,
      roughness: 0.48,
    });
    this.lungMaterial = new THREE.MeshStandardMaterial({
      color: 0xc5d0e2,
      roughness: 0.62,
    });
    this.liverMaterial = new THREE.MeshStandardMaterial({
      color: 0x7a3e49,
      roughness: 0.5,
    });
    this.bowelMaterial = new THREE.MeshStandardMaterial({
      color: 0x8fbf62,
      roughness: 0.58,
    });
    this.kidneyMaterial = new THREE.MeshStandardMaterial({
      color: 0xa35b78,
      roughness: 0.5,
    });
    this.spleenMaterial = new THREE.MeshStandardMaterial({
      color: 0x8a5a9a,
      roughness: 0.5,
    });
    this.material = this.pancreasCoreMaterial;

    // 1. Build immediate procedural anatomical fallback (never blank or crashing)
    this.buildProceduralAnatomyFallback();
    this.applyBiometricMorphAndScale();
    this.applyGlucoseState();

    // 2. Asynchronously upgrade to co-registered .glb anatomical meshes
    this.loadAnatomicalModels(this.biologicalSex);

    // Group B: 3D Chrono-Metabolic Ribbon (Time vs Glucose vs HR)
    this.ribbonGroup = new THREE.Group();
    this.ribbonGroup.visible = false;
    const curvePts = [
      new THREE.Vector3(-2.2, -0.3, 0.2),
      new THREE.Vector3(-1.1, 0.1, -0.3),
      new THREE.Vector3(0.0, 0.85, 0.4),
      new THREE.Vector3(1.1, 0.25, -0.1),
      new THREE.Vector3(2.2, -0.1, 0.0),
    ];
    const curve = new THREE.CatmullRomCurve3(curvePts);
    const tubeGeo = new THREE.TubeGeometry(curve, 64, 0.12, 12, false);
    const tubeMat = new THREE.MeshBasicMaterial({
      color: 0x00ffaa,
      wireframe: true,
      transparent: true,
      opacity: 0.82,
    });
    this.ribbonMesh = new THREE.Mesh(tubeGeo, tubeMat);
    this.ribbonGroup.add(this.ribbonMesh);
    this.scene.add(this.ribbonGroup);

    // Group C: 3D Extruded Geofence & Posture Telemetry Pillars
    this.geofenceGroup = new THREE.Group();
    this.geofenceGroup.visible = false;
    const pillarGeo = new THREE.BoxGeometry(0.65, 1.4, 0.65);
    const pillarMat = new THREE.MeshBasicMaterial({
      color: 0x38bdf8,
      wireframe: true,
    });
    this.geofenceMesh = new THREE.Mesh(pillarGeo, pillarMat);
    this.geofenceGroup.add(this.geofenceMesh);
    this.scene.add(this.geofenceGroup);

    window.addEventListener("resize", () => this.onResize());
    this.animate(0);
  }

  buildProceduralAnatomyFallback() {
    this.bodyMorphMeshes = [];

    // Outer Body Fallback: Holographic Torso + Head + Limbs Group
    const fallbackBody = new THREE.Group();
    const torsoGeo = new THREE.CapsuleGeometry(0.16, 0.52, 10, 20);
    torsoGeo.translate(0, 0.18, 0);
    const headGeo = new THREE.SphereGeometry(0.085, 16, 14);
    headGeo.translate(0, 0.68, 0);

    for (const geo of [torsoGeo, headGeo]) {
      const shell = new THREE.Mesh(geo, this.bodySurfaceMaterial);
      shell.renderOrder = 6;
      fallbackBody.add(shell);
    }
    this.bodyMesh = fallbackBody;
    HolographicTwinController.replaceGroupChildren(this.bodyShellGroup, this.bodyMesh);

    const heartGroup = new THREE.Group();
    const heartGeo = new THREE.IcosahedronGeometry(0.045, 2);
    const heartMesh = new THREE.Mesh(heartGeo, this.heartCoreMaterial);
    heartMesh.renderOrder = 2;
    heartGroup.add(heartMesh);
    this.heartMesh = heartGroup;
    this.coreMesh = this.heartMesh;
    HolographicTwinController.replaceGroupChildren(this.heartAnchor, this.heartMesh);

    const pancreasGroup = new THREE.Group();
    const pancreasGeo = new THREE.CapsuleGeometry(0.018, 0.085, 8, 14);
    pancreasGeo.rotateZ(Math.PI * 0.42);
    const pancreasMesh = new THREE.Mesh(pancreasGeo, this.pancreasCoreMaterial);
    pancreasMesh.renderOrder = 2;
    pancreasGroup.add(pancreasMesh);
    this.pancreasMesh = pancreasGroup;
    HolographicTwinController.replaceGroupChildren(this.pancreasAnchor, this.pancreasMesh);
    this.organsCoRegistered = false;
    this.heartBeatCenter.set(0, 0, 0);
    this.pancreasBeatCenter.set(0, 0, 0);
  }

  _loadGlb(loader, url) {
    return new Promise((resolve, reject) => {
      loader.load(url, (gltf) => resolve(gltf), undefined, (err) => reject(err));
    });
  }

  _bodyNormalization(gltfScene, sex) {
    const bbox = new THREE.Box3().setFromObject(gltfScene);
    const size = new THREE.Vector3();
    const center = new THREE.Vector3();
    bbox.getSize(size);
    bbox.getCenter(center);
    const canonicalHeightM = sex === "female" ? 1.712 : 1.803;
    const rawHeight = size.y > 0.001 ? size.y : canonicalHeightM;
    const unitScale = rawHeight > 3.0 ? canonicalHeightM / rawHeight : 1.0;
    this.baseBodyHeightCm = rawHeight * unitScale * 100.0;
    return { center, unitScale };
  }

  _mountCoRegistered(gltfScene, norm) {
    const wrapper = new THREE.Group();
    wrapper.add(gltfScene);
    wrapper.scale.setScalar(norm.unitScale);
    wrapper.position.set(
      -norm.center.x * norm.unitScale,
      -norm.center.y * norm.unitScale,
      -norm.center.z * norm.unitScale
    );
    return wrapper;
  }

  _localCenter(gltfScene, norm) {
    gltfScene.updateWorldMatrix(true, true);
    const box = new THREE.Box3().setFromObject(gltfScene);
    const center = new THREE.Vector3();
    box.getCenter(center);
    return center.sub(norm.center).multiplyScalar(norm.unitScale);
  }

  _pulseAbout(group, center, scale) {
    if (!group || !center) return;
    group.scale.setScalar(scale);
    group.position.copy(center).multiplyScalar(1 - scale);
  }

  _paintMeshes(root, material, renderOrder) {
    root.traverse((child) => {
      if (!child.isMesh) return;
      child.material = material;
      child.renderOrder = renderOrder;
    });
  }

  _visceraMaterial(name) {
    const label = (name || "").toLowerCase();
    if (label.includes("lung")) return this.lungMaterial;
    if (label.includes("liver")) return this.liverMaterial;
    if (label.includes("kidney")) return this.kidneyMaterial;
    if (label.includes("spleen")) return this.spleenMaterial;
    return this.bowelMaterial;
  }

  _paintViscera(root) {
    root.traverse((child) => {
      if (!child.isMesh) return;
      const label = `${child.name} ${child.parent ? child.parent.name : ""}`;
      child.material = this._visceraMaterial(label);
      child.renderOrder = 2;
    });
  }

  _addMuscleShell(root, morphMeshes) {
    const skins = [];
    root.traverse((child) => {
      if (child.isMesh) skins.push(child);
    });
    for (const skin of skins) {
      skin.material = this.bodySurfaceMaterial;
      skin.renderOrder = 6;
      if (skin.morphTargetInfluences && skin.morphTargetDictionary) {
        morphMeshes.push(skin);
      }
      const muscle = new THREE.Mesh(skin.geometry.clone(), this.muscleMaterial);
      muscle.name = "muscle-shell";
      muscle.renderOrder = 4;
      muscle.morphTargetDictionary = skin.morphTargetDictionary;
      muscle.morphTargetInfluences = skin.morphTargetInfluences
        ? skin.morphTargetInfluences.slice()
        : undefined;
      const position = muscle.geometry.attributes.position;
      const normal = muscle.geometry.attributes.normal;
      if (position && normal) {
        for (let i = 0; i < position.count; i += 1) {
          position.setXYZ(
            i,
            position.getX(i) - normal.getX(i) * 0.006,
            position.getY(i) - normal.getY(i) * 0.006,
            position.getZ(i) - normal.getZ(i) * 0.006
          );
        }
        position.needsUpdate = true;
      }
      skin.add(muscle);
      if (muscle.morphTargetInfluences && muscle.morphTargetDictionary) {
        morphMeshes.push(muscle);
      }
    }
  }

  async loadAnatomicalModels(sex = "male") {
    const normalizedSex = sex === "female" ? "female" : "male";
    const loader = new GLTFLoader();
    const basePath = `/static/models/${normalizedSex}`;

    try {
      const [bodyGltf, heartGltf, pancreasGltf, visceraGltf] = await Promise.all([
        this._loadGlb(loader, `${basePath}/body.glb`),
        this._loadGlb(loader, `${basePath}/heart.glb`),
        this._loadGlb(loader, `${basePath}/pancreas.glb`),
        this._loadGlb(loader, `${basePath}/viscera.glb`).catch(() => null),
      ]);

      const norm = this._bodyNormalization(bodyGltf.scene, normalizedSex);
      const morphMeshes = [];
      this._addMuscleShell(bodyGltf.scene, morphMeshes);
      const bodyWrapper = this._mountCoRegistered(bodyGltf.scene, norm);

      this._paintMeshes(heartGltf.scene, this.heartCoreMaterial, 2);
      this._paintMeshes(pancreasGltf.scene, this.pancreasCoreMaterial, 2);
      this.heartBeatCenter.copy(this._localCenter(heartGltf.scene, norm));
      this.pancreasBeatCenter.copy(this._localCenter(pancreasGltf.scene, norm));
      const heartPivot = new THREE.Group();
      const pancreasPivot = new THREE.Group();
      heartPivot.add(this._mountCoRegistered(heartGltf.scene, norm));
      pancreasPivot.add(this._mountCoRegistered(pancreasGltf.scene, norm));

      let visceraPivot = null;
      if (visceraGltf) {
        this._paintViscera(visceraGltf.scene);
        visceraPivot = this._mountCoRegistered(visceraGltf.scene, norm);
      }

      this.bodyMorphMeshes = morphMeshes;
      this.bodyMesh = bodyWrapper;
      this.heartMesh = heartPivot;
      this.coreMesh = this.heartMesh;
      this.pancreasMesh = pancreasPivot;
      this.loadedSex = normalizedSex;
      this.organsCoRegistered = true;

      HolographicTwinController.replaceGroupChildren(this.bodyShellGroup, this.bodyMesh);
      HolographicTwinController.replaceGroupChildren(this.heartAnchor, this.heartMesh);
      HolographicTwinController.replaceGroupChildren(this.pancreasAnchor, this.pancreasMesh);
      if (this.visceraAnchor) {
        this.organRigGroup.remove(this.visceraAnchor);
      }
      if (visceraPivot) {
        this.visceraAnchor = visceraPivot;
        this.organRigGroup.add(this.visceraAnchor);
      }

      this.applyBiometricMorphAndScale();
      this.applyGlucoseState();
    } catch {
      // Retain procedural multi-mesh anatomical fallback when offline or in headless tests
    }
  }

  applyBiometricMorphAndScale() {
    if (!this.bodyShellGroup || !this.organRigGroup) return;

    const isFemale = this.biologicalSex === "female";
    const refHeightCm = this.baseBodyHeightCm || (isFemale ? 171.2 : 180.3);
    const sy = HolographicTwinController.clamp(this.heightCm / refHeightCm, 0.7, 1.35);

    const heightM = Math.max(0.5, this.heightCm / 100.0);
    const bmi = this.weightKg / (heightM * heightM);
    const bmiRef = 22.0;

    if (this.bodyMorphMeshes && this.bodyMorphMeshes.length > 0) {
      // Case 1: Parametric Body Mesh with glTF Morph Targets (Fat_Mass, Visceral_Abdomen, Muscle_Mass)
      const bfMin = isFemale ? 12.0 : 6.0;
      const bfMax = isFemale ? 45.0 : 38.0;
      const wFat = HolographicTwinController.clamp(
        (this.bodyFatPct - bfMin) / (bfMax - bfMin),
        0.0,
        1.0
      );
      const wVisceral = HolographicTwinController.clamp(
        (this.visceralFatRating - 1.0) / 29.0,
        0.0,
        1.0
      );
      const smmi = this.muscleMassKg / (heightM * heightM);
      const wMuscle = HolographicTwinController.clamp(
        (smmi - 6.5) / (13.5 - 6.5),
        0.0,
        1.0
      );

      for (const mesh of this.bodyMorphMeshes) {
        const dict = mesh.morphTargetDictionary;
        const influences = mesh.morphTargetInfluences;
        if (!dict || !influences) continue;
        if ("Fat_Mass" in dict) influences[dict.Fat_Mass] = wFat;
        if ("Visceral_Abdomen" in dict) influences[dict.Visceral_Abdomen] = wVisceral;
        if ("Muscle_Mass" in dict) influences[dict.Muscle_Mass] = wMuscle;
      }

      // Apply stature scaling S_y with mild somatic frame factor for overall mass
      const frameFactor = HolographicTwinController.clamp(
        Math.sqrt(bmi / bmiRef),
        0.85,
        1.22
      );
      this.bodyShellGroup.scale.set(sy * frameFactor, sy, sy * frameFactor);
    } else {
      // Case 2: Static Body Mesh (e.g. NIH HuBMAP Skin or Procedural Fallback)
      // Volumetric BMI cross-sectional scaling: S_xz = sqrt(S_y * (BMI / BMI_ref))
      const sxzBmi = Math.sqrt(sy * (bmi / bmiRef));
      const visceralMod = 1.0 + 0.08 * ((this.visceralFatRating - 8.0) / 22.0);
      const sx = HolographicTwinController.clamp(sxzBmi, 0.72, 1.45);
      const sz = HolographicTwinController.clamp(sxzBmi * visceralMod, 0.72, 1.55);
      this.bodyShellGroup.scale.set(sx, sy, sz);
    }

    this.organRigGroup.scale.copy(this.bodyShellGroup.scale);
    if (!this.organsCoRegistered) {
      const sexScale = isFemale ? 0.95 : 1.0;
      this.heartAnchor.position.set(0.028 * sexScale, 0.29 * sexScale, 0.028);
      this.pancreasAnchor.position.set(-0.008 * sexScale, 0.11 * sexScale, 0.014);
    } else {
      this.heartAnchor.position.set(0, 0, 0);
      this.pancreasAnchor.position.set(0, 0, 0);
    }
  }

  applyGlucoseState() {
    if (!this.pancreasCoreMaterial) return;

    let hexColor = 0x3dcfc4; // In-Range (70–140 mg/dL): Calm teal
    let emissiveHex = 0x0e6e68;
    if (this.glucoseMgDl > 180) {
      // Hyperglycemic Alert (> 180 mg/dL): High-contrast crimson-magenta
      hexColor = 0xff3b5c;
      emissiveHex = 0xd50032;
    } else if (this.glucoseMgDl < 70) {
      // Hypoglycemic Alert (< 70 mg/dL): High-urgency amber-orange
      hexColor = 0xff9100;
      emissiveHex = 0xff6d00;
    } else if (this.glucoseMgDl > 140) {
      // Elevated (141–180 mg/dL): Warm amber warning
      hexColor = 0xffb300;
      emissiveHex = 0xff8f00;
    }

    this.pancreasCoreMaterial.color.setHex(hexColor);
    this.pancreasCoreMaterial.emissive.setHex(emissiveHex);
  }

  setMode(mode) {
    this.activeMode = mode;
    if (!this.twinGroup) return;
    this.twinGroup.visible = mode === "twin";
    this.ribbonGroup.visible = mode === "ribbon";
    this.geofenceGroup.visible = mode === "geofence";
  }

  onResize() {
    if (!this.container || !this.renderer) return;
    const w = this.container.clientWidth || 640;
    const h = this.container.clientHeight || 360;
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
  }

  onTelemetryPacket(packet) {
    if (!packet) return;
    const extra = packet.extra || {};

    // 1. Heart Rate Telemetry (Galaxy Watch 9 / S26 Ultra -> Thoracic Heart Pulsation)
    if (packet.domain === "heart_rate" || packet.target_id === "watch-hr-current") {
      const bpm = HolographicTwinController.parseNumeric(packet.value);
      if (bpm !== null && bpm > 0) {
        this.heartRateBpm = bpm;
        this.targetHeartRateBpm = bpm;
      }
    }

    // 2. Dexcom G7 Glucose Telemetry (-> Abdominal Pancreas Glow & Pulse)
    if (packet.domain === "glucose" || packet.target_id === "glucose-current") {
      let mgDl = HolographicTwinController.parseNumeric(
        extra.value_mg_dl !== undefined ? extra.value_mg_dl : packet.value
      );
      if (mgDl !== null) {
        if (packet.unit === "mmol/L" && extra.value_mg_dl === undefined) {
          mgDl = mgDl * 18.0182;
        }
        this.glucoseMgDl = mgDl;
      }
      const roc = HolographicTwinController.parseNumeric(extra.rate_of_change);
      if (roc !== null) {
        this.glucoseRateOfChange = roc;
      }
      this.applyGlucoseState();
    }

    // 3. Ablegrid FI2016LB BIA Scale Telemetry (-> Outer Body Shell Morphs & Somatic Scale)
    if (
      packet.domain === "scale" ||
      packet.domain === "scale_bf" ||
      packet.domain === "scale_bmr"
    ) {
      if (typeof extra.weight_kg === "number") {
        this.weightKg = extra.weight_kg;
      } else if (packet.domain === "scale") {
        const val = HolographicTwinController.parseNumeric(packet.value);
        if (val !== null) {
          this.weightKg = packet.unit === "kg" ? val : val / 2.20462;
        }
      }

      if (typeof extra.body_fat_pct === "number") {
        this.bodyFatPct = extra.body_fat_pct;
      } else if (packet.domain === "scale_bf") {
        const bf = HolographicTwinController.parseNumeric(packet.value);
        if (bf !== null) this.bodyFatPct = bf;
      }

      if (typeof extra.visceral_fat_rating === "number") {
        this.visceralFatRating = extra.visceral_fat_rating;
      }
      if (typeof extra.muscle_mass_kg === "number") {
        this.muscleMassKg = extra.muscle_mass_kg;
      }
      if (typeof extra.height_cm === "number") {
        this.heightCm = extra.height_cm;
      }
      this.applyBiometricMorphAndScale();
    }

    // 4. Profile Biometrics Update (Biological Sex & Height)
    if (packet.domain === "profile") {
      const nextSex = extra.biological_sex || packet.value?.biological_sex;
      const nextHeight = HolographicTwinController.parseNumeric(
        extra.height_cm !== undefined ? extra.height_cm : packet.value?.height_cm
      );
      if (nextHeight !== null && nextHeight > 50) {
        this.heightCm = nextHeight;
      }
      if (
        (nextSex === "male" || nextSex === "female") &&
        nextSex !== this.biologicalSex
      ) {
        this.biologicalSex = nextSex;
        this.loadAnatomicalModels(this.biologicalSex);
      }
      this.applyBiometricMorphAndScale();
    }
  }

  animate(timestamp) {
    requestAnimationFrame((t) => this.animate(t));
    if (!this.heartMesh) return;

    const nowSec = (timestamp || 0) * 0.001;
    const dt =
      this.lastFrameTimeSec === null
        ? 1 / 60
        : HolographicTwinController.clamp(nowSec - this.lastFrameTimeSec, 0.001, 0.1);
    this.lastFrameTimeSec = nowSec;

    // 1. Phase-Continuous Systolic / Dicrotic Cardiac Waveform isolated strictly to Heart Mesh
    const bpm = HolographicTwinController.clamp(this.heartRateBpm, 35.0, 220.0);
    const pulseHz = bpm / 60.0;
    this.cardiacPhase = (this.cardiacPhase + dt * pulseHz) % 1.0;

    const phi = this.cardiacPhase;
    const systolicPeak = Math.exp(-40.0 * Math.pow(phi - 0.15, 2));
    const dicroticNotch = 0.35 * Math.exp(-60.0 * Math.pow(phi - 0.32, 2));
    const cardiacPulse = systolicPeak + dicroticNotch;

    const heartScale = 1.0 + 0.08 * cardiacPulse;
    this._pulseAbout(this.heartMesh, this.heartBeatCenter, heartScale);
    if (this.heartCoreMaterial) {
      this.heartCoreMaterial.emissiveIntensity = 0.85 + 1.15 * cardiacPulse;
    }
    if (this.heartLight) {
      this.heartLight.intensity = 3.2 + 7.0 * cardiacPulse;
    }

    // 2. Pancreas Glucose State & Rate-of-Change Shimmer / Alert Pulse
    let basePancreasHz = 0.4;
    if (this.glucoseMgDl < 70) {
      basePancreasHz = 2.2;
    } else if (this.glucoseMgDl > 180) {
      basePancreasHz = 1.6;
    } else if (this.glucoseMgDl > 140) {
      basePancreasHz = 0.9;
    }
    const rocMultiplier =
      1.0 + 0.25 * Math.min(4.0, Math.abs(this.glucoseRateOfChange || 0.0));
    this.pancreasPhase =
      (this.pancreasPhase + dt * basePancreasHz * rocMultiplier) % 1.0;
    const pancreasWave = 0.5 + 0.5 * Math.sin(this.pancreasPhase * Math.PI * 2.0);
    if (this.pancreasCoreMaterial) {
      this.pancreasCoreMaterial.emissiveIntensity = 0.2 + 0.45 * pancreasWave;
    }
    if (this.pancreasMesh) {
      this._pulseAbout(this.pancreasMesh, this.pancreasBeatCenter, 1.0 + 0.03 * pancreasWave);
    }

    // 3. Gentle Holographic Turntable Rotation (~14 breaths/min subtle chest poise)
    this.respirationPhase = (this.respirationPhase + dt * (14.0 / 60.0)) % 1.0;
    this.twinGroup.rotation.y = -0.55 + Math.sin(nowSec * 0.22) * 0.12;
    this.ribbonGroup.rotation.y = Math.sin(nowSec * 0.4) * 0.35;
    this.geofenceGroup.rotation.y += dt * 0.18;

    this.renderer.render(this.scene, this.camera);
  }
}

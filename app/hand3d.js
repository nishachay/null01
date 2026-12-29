// Daktil — Studio-Lit Anatomical 3D Hand & Accurate v0.1 Ring Hardware (Three.js r169, offline)
import * as THREE from '/vendor/three.module.min.js';

/**
 * Gently tapered anatomical phalanx (wider at base knuckle, natural taper toward tip).
 * Aligned along -Z axis starting at z=0.
 */
function makeTaperedPhalanx(len, rBase, rTip, segs = 24) {
  const pts = [];
  const capSteps = 6;
  // Base hemisphere (z=0 .. +rBase*0.42)
  for (let i = 0; i <= capSteps; i++) {
    const a = (i / capSteps) * (Math.PI / 2);
    pts.push(new THREE.Vector2(Math.max(0.002, Math.sin(a) * rBase), -Math.cos(a) * rBase * 0.42));
  }
  // Smooth organic shaft with subtle mid-waist taper
  const bodySteps = 10;
  for (let i = 1; i <= bodySteps; i++) {
    const t = i / bodySteps;
    const y = t * len;
    const r = rBase + (rTip - rBase) * t + Math.sin(t * Math.PI) * (-rBase * 0.045);
    pts.push(new THREE.Vector2(r, y));
  }
  // Tip hemisphere
  for (let i = 1; i <= capSteps; i++) {
    const a = (i / capSteps) * (Math.PI / 2);
    pts.push(new THREE.Vector2(Math.max(0.002, Math.cos(a) * rTip), len + Math.sin(a) * rTip * 0.72));
  }
  const geo = new THREE.LatheGeometry(pts, segs);
  geo.rotateX(-Math.PI / 2); // Extends from z=0 toward -Z
  return geo;
}

/**
 * Sculpted flat-back anatomical palm silhouette (wrist narrows, knuckles fan cleanly).
 */
function makePalmGeo() {
  const s = new THREE.Shape();
  // X = across hand (left=thumb side -X, right=pinky side +X), Y = wrist (+Y) -> knuckles (-Y)
  s.moveTo(-0.62, 0.92);
  s.quadraticCurveTo(-0.88, 0.42, -0.94, -0.05);  // thumb web flare
  s.quadraticCurveTo(-0.92, -0.58, -0.76, -0.82); // index knuckle edge
  s.quadraticCurveTo(-0.22, -0.96, 0.24, -0.90);  // middle/ring knuckle arch
  s.quadraticCurveTo(0.76, -0.80, 0.92, -0.52);   // pinky knuckle drop
  s.quadraticCurveTo(0.98, 0.08, 0.76, 0.56);     // outer palm heel
  s.quadraticCurveTo(0.64, 0.88, 0.56, 0.92);     // wrist side
  s.quadraticCurveTo(0.0, 1.00, -0.62, 0.92);
  const geo = new THREE.ExtrudeGeometry(s, {
    depth: 0.30,
    bevelEnabled: true,
    bevelThickness: 0.19,
    bevelSize: 0.13,
    bevelSegments: 8,
    curveSegments: 28,
  });
  geo.center();
  geo.rotateX(Math.PI / 2); // Lies horizontally in XZ plane; Y = thickness
  return geo;
}

/**
 * Anatomical curved fingernail plate that hugs the dorsal surface of a tapered fingertip
 * (no flat floating boxes or poking corners). Aligned along -Z starting at z=0.
 */
function makeCurvedNail(rTip, rBase, len, arc = 1.28) {
  const segU = 18;
  const segV = 10;
  const positions = [];
  const indices = [];
  const thickness = 0.014;

    // Build top & bottom curved dome grids wrapped tightly to the finger cylinder
  for (let side = 0; side < 2; side++) {
    const rOff = side === 0 ? 0.009 : -0.010; // subtle natural ridge, zero floating gap
    for (let iv = 0; iv <= segV; iv++) {
      const v = iv / segV; // 0 = cuticle (rear), 1 = free edge (front)
      // Natural rounded-square fingernail shape (soft cuticle, gently flat-curved tip)
      const wProfile = v < 0.35
        ? Math.sin((v / 0.35) * (Math.PI / 2))
        : (v > 0.80 ? Math.cos(((v - 0.80) / 0.20) * (Math.PI / 2)) : 1.0);
      const halfArc = (arc * 0.5) * (0.42 + 0.58 * wProfile);
      const z = -v * len;
      const rCenter = rBase + (rTip - rBase) * v + rOff;
      // Gentle downward roll right at the very front nail edge
      const arch = v > 0.82 ? -Math.pow((v - 0.82) / 0.18, 2) * 0.018 : Math.sin(v * Math.PI) * 0.005;
      for (let iu = 0; iu <= segU; iu++) {
        const u = iu / segU;
        const a = -halfArc + u * halfArc * 2; // centered at +Y (theta = 0)
        const r = rCenter + arch * (1 - Math.abs(u * 2 - 1) * 0.4);
        positions.push(Math.sin(a) * r, Math.cos(a) * r, z);
      }
    }
  }

  const row = segU + 1;
  const layer = (segV + 1) * row;
  // Top face (outward dorsal normals)
  for (let iv = 0; iv < segV; iv++) {
    for (let iu = 0; iu < segU; iu++) {
      const a = iv * row + iu;
      const b = a + 1;
      const c = a + row;
      const d = c + 1;
      indices.push(a, b, c, b, d, c);
    }
  }
  // Bottom face (inward embedded normals)
  for (let iv = 0; iv < segV; iv++) {
    for (let iu = 0; iu < segU; iu++) {
      const a = layer + iv * row + iu;
      const b = a + 1;
      const c = a + row;
      const d = c + 1;
      indices.push(a, c, b, b, c, d);
    }
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  geo.setIndex(indices);
  geo.computeVertexNormals();
  return geo;
}

/**
 * Rounded chamfered rectangular enclosure (accurate silhouette of the real Daktil v0.1 top module).
 */
function makeRoundedBox(w, h, d, r = 0.045) {
  const hw = w * 0.5 - r;
  const hd = d * 0.5 - r;
  const s = new THREE.Shape();
  s.moveTo(-hw, -hd - r);
  s.lineTo(hw, -hd - r);
  s.quadraticCurveTo(hw + r, -hd - r, hw + r, -hd);
  s.lineTo(hw + r, hd);
  s.quadraticCurveTo(hw + r, hd + r, hw, hd + r);
  s.lineTo(-hw, hd + r);
  s.quadraticCurveTo(-hw - r, hd + r, -hw - r, hd);
  s.lineTo(-hw - r, -hd);
  s.quadraticCurveTo(-hw - r, -hd - r, -hw, -hd - r);
  const geo = new THREE.ExtrudeGeometry(s, {
    depth: Math.max(0.02, h - r * 1.4),
    bevelEnabled: true,
    bevelThickness: r * 0.7,
    bevelSize: r * 0.5,
    bevelSegments: 4,
  });
  geo.center();
  geo.rotateX(Math.PI / 2);
  return geo;
}

/**
 * Tight flat-edge chamfered band hugging the proximal phalanx.
 */
function makeChamferedBand(innerR, outerR, width, chamfer = 0.016) {
  const hw = width * 0.5;
  const pts = [
    new THREE.Vector2(innerR, -hw + chamfer),
    new THREE.Vector2(innerR + chamfer, -hw),
    new THREE.Vector2(outerR - chamfer, -hw),
    new THREE.Vector2(outerR, -hw + chamfer),
    new THREE.Vector2(outerR, hw - chamfer),
    new THREE.Vector2(outerR - chamfer, hw),
    new THREE.Vector2(innerR + chamfer, hw),
    new THREE.Vector2(innerR, hw - chamfer),
    new THREE.Vector2(innerR, -hw + chamfer),
  ];
  const geo = new THREE.LatheGeometry(pts, 64);
  geo.rotateX(Math.PI / 2);
  return geo;
}

function makeChevron(size = 0.14, thick = 0.032) {
  const s = new THREE.Shape();
  s.moveTo(-size, -size * 0.45);
  s.lineTo(0, size * 0.55);
  s.lineTo(size, -size * 0.45);
  s.lineTo(size - thick, -size * 0.45 - thick * 0.7);
  s.lineTo(0, size * 0.55 - thick * 1.45);
  s.lineTo(-size + thick, -size * 0.45 - thick * 0.7);
  s.closePath();
  const geo = new THREE.ExtrudeGeometry(s, { depth: 0.02, bevelEnabled: false });
  geo.center();
  return geo;
}

export class Daktil3D {
  constructor(container) {
    this.el = container;
    this.gesture = 'aim';
    this.liveMode = false;
    this.leftHand = true;
    this.pulseAmt = 0;
    this.pulseColor = new THREE.Color(0x30d158);
    this.livePose = { rollDeg: 0, elevDeg: 0, yawDeg: 0, handshake: false, voice: false, tapProb: 0 };

    // Smart per-gesture teaching camera (smoothly lerps; user drag always wins!)
    this.userOrbited = false;
    this.yaw = 0.98;
    this.pitch = 0.30;
    this.dist = 10.6;
    this.targetYaw = 0.98;
    this.targetPitch = 0.30;
    this.targetDist = 10.6;
    this.dragging = false;
    this.lastX = 0;
    this.lastY = 0;

    this.scene = new THREE.Scene();

    const w = Math.max(320, container.clientWidth);
    const h = Math.max(240, container.clientHeight);
    this.camera = new THREE.PerspectiveCamera(32, w / h, 0.1, 60);

    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance' });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.setSize(w, h);
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.18;
    this.renderer.setClearColor(0x000000, 0);
    container.appendChild(this.renderer.domElement);

    // 3-point warm-key / cool-rim studio lighting
    this.scene.add(new THREE.HemisphereLight(0xf7f5f2, 0x16161a, 1.05));

    const key = new THREE.DirectionalLight(0xfff0df, 2.35);
    key.position.set(5.2, 8.5, 6.0);
    this.scene.add(key);

    const rim = new THREE.DirectionalLight(0xdbeafe, 1.65);
    rim.position.set(-5.8, 4.4, -4.8);
    this.scene.add(rim);

    const glint = new THREE.DirectionalLight(0xffffff, 0.90);
    glint.position.set(2.2, 6.2, -2.2);
    this.scene.add(glint);

    const fill = new THREE.PointLight(0xffffff, 0.48, 16);
    fill.position.set(-2.4, -2.4, 4.2);
    this.scene.add(fill);

    // Whisper-subtle matte stage ring underneath
    const disc = new THREE.Mesh(
      new THREE.RingGeometry(2.05, 2.08, 72),
      new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.05, side: THREE.DoubleSide }),
    );
    disc.rotation.x = -Math.PI / 2;
    disc.position.y = -1.95;
    this.scene.add(disc);

    // Realistic warm-sand matte skin & nail materials
    this.skinMat = new THREE.MeshPhysicalMaterial({
      color: 0xc99c7a,
      roughness: 0.64,
      metalness: 0.0,
      clearcoat: 0.05,
      clearcoatRoughness: 0.88,
      sheen: 0.28,
      sheenRoughness: 0.72,
      sheenColor: new THREE.Color(0xffe2cc),
    });
    this.skinShadowMat = new THREE.MeshPhysicalMaterial({
      color: 0xb98b6a,
      roughness: 0.68,
      metalness: 0.0,
      sheen: 0.18,
      sheenRoughness: 0.8,
      sheenColor: new THREE.Color(0xffdec4),
    });
    this.nailMat = new THREE.MeshPhysicalMaterial({
      color: 0xcfa089, // natural subtle pinkish-beige that won't blow out under key light
      roughness: 0.36,
      metalness: 0.0,
      clearcoat: 0.38,
      clearcoatRoughness: 0.32,
    });
    this.cuffMat = new THREE.MeshStandardMaterial({
      color: 0x151519,
      roughness: 0.84,
      metalness: 0.06,
    });
    this.cuffTrimMat = new THREE.MeshStandardMaterial({
      color: 0x34343c,
      roughness: 0.30,
      metalness: 0.82,
    });

    // Accurate Daktil v0.1 enclosure materials (matte obsidian wrap + machined shell + metallic slide switch)
    this.ringBandMat = new THREE.MeshStandardMaterial({
      color: 0x16161a,
      roughness: 0.42,
      metalness: 0.35,
    });
    this.shellMat = new THREE.MeshPhysicalMaterial({
      color: 0x1d1d22,
      roughness: 0.30,
      metalness: 0.68,
      clearcoat: 0.40,
      clearcoatRoughness: 0.24,
    });
    this.bezelMat = new THREE.MeshStandardMaterial({
      color: 0x5c5c66,
      roughness: 0.24,
      metalness: 0.92,
    });
    this.switchMat = new THREE.MeshStandardMaterial({
      color: 0xb7a16e, // subtle brushed brass/gold metallic toggle like real XIAO inline switch
      roughness: 0.28,
      metalness: 0.88,
    });
    this.ledMat = new THREE.MeshBasicMaterial({ color: 0xd4d4d8 });

    // Hand rig
    this.root = new THREE.Group();
    this.root.position.y = -0.26;
    this.scene.add(this.root);

    this.wristPivot = new THREE.Group();
    this.wristPivot.position.set(0, 0, 0.35);
    this.root.add(this.wristPivot);

    // Tailored charcoal sleeve cuff
    const sleeve = new THREE.Mesh(new THREE.CylinderGeometry(0.64, 0.72, 1.38, 28), this.cuffMat);
    sleeve.rotation.x = Math.PI / 2;
    sleeve.position.set(0, -0.06, 2.02);
    sleeve.scale.set(1.22, 1.0, 0.72);
    this.wristPivot.add(sleeve);

    const cuffTrim = new THREE.Mesh(new THREE.TorusGeometry(0.65, 0.026, 14, 42), this.cuffTrimMat);
    cuffTrim.position.set(0, -0.06, 1.34);
    cuffTrim.scale.set(1.22, 0.72, 1.0);
    this.wristPivot.add(cuffTrim);

    const cuffBackRim = new THREE.Mesh(new THREE.TorusGeometry(0.70, 0.04, 14, 42), this.cuffMat);
    cuffBackRim.position.set(0, -0.06, 2.70);
    cuffBackRim.scale.set(1.22, 0.72, 1.0);
    this.wristPivot.add(cuffBackRim);

    // Sculpted wrist connector
    const wrist = new THREE.Mesh(makeTaperedPhalanx(0.72, 0.56, 0.62, 24), this.skinMat);
    wrist.position.set(0, -0.04, 1.44);
    wrist.scale.set(1.22, 0.66, 1.0);
    this.wristPivot.add(wrist);

    // Sculpted flat-back anatomical palm
    const palm = new THREE.Mesh(makePalmGeo(), this.skinMat);
    palm.position.set(0.02, -0.02, 0.08);
    this.wristPivot.add(palm);

    // Fleshy thenar muscle mound under thumb base (eliminates blocky mannequin gap!)
    const thenar = new THREE.Mesh(new THREE.SphereGeometry(0.50, 22, 18), this.skinMat);
    thenar.position.set(-0.56, -0.18, 0.28);
    thenar.scale.set(0.95, 0.62, 1.25);
    this.wristPivot.add(thenar);

    // Subtle dorsal knuckle ridge domes for index/middle/ring/pinky
    [-0.58, -0.08, 0.38, 0.78].forEach((kx, i) => {
      const kd = new THREE.Mesh(new THREE.SphereGeometry(0.215 - i * 0.015, 16, 12), this.skinMat);
      kd.position.set(kx, 0.08, -0.78 + Math.abs(i - 1) * 0.04);
      kd.scale.set(1.05, 0.72, 0.92);
      this.wristPivot.add(kd);
    });

    // Helper: realistic tapered 3-phalanx finger with subtle knuckle swell & curved nail
    const makeFinger = (l1, l2, l3, r, x, z) => {
      const base = new THREE.Group();
      base.position.set(x, 0.03, z);

      const s1 = new THREE.Mesh(makeTaperedPhalanx(l1, r, r * 0.91, 22), this.skinMat);
      base.add(s1);

      const k1 = new THREE.Mesh(new THREE.SphereGeometry(r * 0.93, 14, 12), this.skinShadowMat);
      k1.position.set(0, 0.015, -l1);
      k1.scale.set(1.0, 0.88, 0.88);
      base.add(k1);

      const j2 = new THREE.Group();
      j2.position.z = -l1;
      base.add(j2);

      const s2 = new THREE.Mesh(makeTaperedPhalanx(l2, r * 0.90, r * 0.80, 20), this.skinMat);
      j2.add(s2);

      const k2 = new THREE.Mesh(new THREE.SphereGeometry(r * 0.82, 12, 10), this.skinShadowMat);
      k2.position.set(0, 0.01, -l2);
      k2.scale.set(1.0, 0.86, 0.86);
      j2.add(k2);

      const j3 = new THREE.Group();
      j3.position.z = -l2;
      j2.add(j3);

      const s3 = new THREE.Mesh(makeTaperedPhalanx(l3, r * 0.79, r * 0.62, 18), this.skinMat);
      j3.add(s3);

      // Anatomical curved nail matching exact shaft taper, positioned strictly on distal tip
      const nailStartT = 0.44;
      const nailLen = l3 * 0.62;
      const rAtStart = r * 0.79 + (r * 0.62 - r * 0.79) * nailStartT;
      const rAtEnd = r * 0.61;
      const nail = new THREE.Mesh(makeCurvedNail(rAtEnd, rAtStart, nailLen, 1.12), this.nailMat);
      nail.position.set(0, 0.002, -l3 * nailStartT);
      nail.rotation.x = 0.0;
      j3.add(nail);

      return { base, j2, j3 };
    };

    // Extended index finger wearing real Daktil v0.1 ring
    this.indexF = makeFinger(0.98, 0.74, 0.56, 0.232, -0.58, -0.78);
    this.wristPivot.add(this.indexF.base);

    // Relaxed curled middle, ring, pinky fingers (matches user's real grip photo!)
    this.midF = makeFinger(1.02, 0.74, 0.54, 0.222, -0.08, -0.84);
    this.ringF = makeFinger(0.92, 0.66, 0.50, 0.208, 0.38, -0.78);
    this.pinkyF = makeFinger(0.72, 0.52, 0.40, 0.172, 0.78, -0.62);
    [this.midF, this.ringF, this.pinkyF].forEach((f, idx) => {
      f.base.rotation.x = -0.88 - idx * 0.08;
      f.j2.rotation.x = -1.02 - idx * 0.06;
      f.j3.rotation.x = -0.52;
      this.wristPivot.add(f.base);
    });

    // Natural articulated thumb rooted in thenar mound
    this.thumbPivot = new THREE.Group();
    this.thumbPivot.position.set(-0.84, -0.24, 0.16);
    this.wristPivot.add(this.thumbPivot);

    const tBase = new THREE.Mesh(makeTaperedPhalanx(0.78, 0.265, 0.235, 22), this.skinMat);
    this.thumbPivot.add(tBase);

    const tKnuckle = new THREE.Mesh(new THREE.SphereGeometry(0.235, 14, 12), this.skinShadowMat);
    tKnuckle.position.set(0, 0, -0.78);
    this.thumbPivot.add(tKnuckle);

    this.thumbTipPivot = new THREE.Group();
    this.thumbTipPivot.position.set(0, 0, -0.78);
    this.thumbPivot.add(this.thumbTipPivot);

    const tTip = new THREE.Mesh(makeTaperedPhalanx(0.62, 0.23, 0.175, 20), this.skinMat);
    this.thumbTipPivot.add(tTip);

    // Anatomical thumb nail positioned strictly on distal half of outer-dorsal face
    const tNail = new THREE.Mesh(makeCurvedNail(0.172, 0.205, 0.36, 1.16), this.nailMat);
    tNail.position.set(0, 0.002, -0.28);
    tNail.rotation.z = 0.78;
    this.thumbTipPivot.add(tNail);

    // === ACCURATE Daktil v0.1 Ring Enclosure (matches real physical photo proportions!) ===
    this.ringGroup = new THREE.Group();
    this.ringGroup.position.set(0, 0.0, -0.48);
    this.indexF.base.add(this.ringGroup);

    // Snug matte-black strap band around proximal phalanx (slightly wider like your real strap!)
    const band = new THREE.Mesh(makeChamferedBand(0.228, 0.292, 0.44, 0.020), this.ringBandMat);
    this.ringGroup.add(band);

    // Subtle machined rim highlights on front/back of band
    [-0.20, 0.20].forEach((zOff) => {
      const edge = new THREE.Mesh(new THREE.TorusGeometry(0.290, 0.005, 8, 64), this.bezelMat);
      edge.position.z = zOff;
      this.ringGroup.add(edge);
    });

    // Clean sleek rectangular top hardware deck (matches XIAO + 502030 LiPo elongated silhouette along finger!)
    const topDeck = new THREE.Mesh(makeRoundedBox(0.56, 0.22, 0.88, 0.048), this.shellMat);
    topDeck.position.set(0, 0.37, -0.02);
    this.ringGroup.add(topDeck);

    // Subtle chamfer frame trim line around the top deck perimeter
    const deckRim = new THREE.Mesh(makeRoundedBox(0.58, 0.028, 0.90, 0.048), this.bezelMat);
    deckRim.position.set(0, 0.285, -0.02);
    this.ringGroup.add(deckRim);

    // Flush dark glass indicator window centered on top deck
    const windowStrip = new THREE.Mesh(makeRoundedBox(0.18, 0.016, 0.56, 0.02), this.ringBandMat);
    windowStrip.position.set(0, 0.482, -0.02);
    this.ringGroup.add(windowStrip);

    // Tiny pinpoint status LED
    const led = new THREE.Mesh(new THREE.SphereGeometry(0.024, 12, 10), this.ledMat);
    led.scale.set(1.0, 0.48, 1.0);
    led.position.set(0, 0.492, -0.10);
    this.ringGroup.add(led);

    // Accurate tiny rear-side brass/metal slide switch (matches real photo!)
    const slideBase = new THREE.Mesh(new THREE.BoxGeometry(0.10, 0.08, 0.16), this.switchMat);
    slideBase.position.set(0.275, 0.36, 0.30);
    this.ringGroup.add(slideBase);
    const slideNub = new THREE.Mesh(new THREE.BoxGeometry(0.06, 0.045, 0.06), this.bezelMat);
    slideNub.position.set(0.32, 0.36, 0.30);
    this.ringGroup.add(slideNub);

    // Side tactile tap target cue (visible strictly on Tap tab)
    this.tapCue = new THREE.Mesh(
      new THREE.RingGeometry(0.055, 0.072, 24),
      new THREE.MeshBasicMaterial({ color: 0x30d158, transparent: true, opacity: 0.0, side: THREE.DoubleSide }),
    );
    this.tapCue.position.set(-0.296, 0.0, 0);
    this.tapCue.rotation.y = Math.PI / 2;
    this.ringGroup.add(this.tapCue);

    // Tactile click ripple
    this.ripple = new THREE.Mesh(
      new THREE.RingGeometry(0.32, 0.37, 48),
      new THREE.MeshBasicMaterial({ color: 0x30d158, transparent: true, opacity: 0, side: THREE.DoubleSide }),
    );
    this.ripple.position.set(-0.28, 0.0, 0);
    this.ripple.rotation.y = Math.PI / 2;
    this.ringGroup.add(this.ripple);

    // Expanding voice wave rings for Lift gesture
    this.voiceRings = [0, 1, 2].map(() => {
      const m = new THREE.Mesh(
        new THREE.TorusGeometry(0.36, 0.013, 10, 48),
        new THREE.MeshBasicMaterial({ color: 0x30d158, transparent: true, opacity: 0 }),
      );
      m.position.set(0, 0.62, -0.02);
      m.rotation.x = Math.PI / 2;
      this.ringGroup.add(m);
      return m;
    });

    // Floating 3D Scroll Track & Content Lines on Roll (3)
    this.scrollViz = new THREE.Group();
    this.scrollViz.position.set(-0.1, 0.12, -0.5);
    this.scene.add(this.scrollViz);

    this.scrollTrackMat = new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0 });
    const track = new THREE.Mesh(new THREE.CapsuleGeometry(0.016, 2.05, 6, 12), this.scrollTrackMat);
    track.position.set(1.85, 0.0, 0.25);
    this.scrollViz.add(track);

    this.scrollThumbMat = new THREE.MeshBasicMaterial({ color: 0x30d158, transparent: true, opacity: 0 });
    this.scrollThumb = new THREE.Mesh(new THREE.CapsuleGeometry(0.048, 0.42, 8, 16), this.scrollThumbMat);
    this.scrollThumb.position.set(1.85, 0.0, 0.28);
    this.scrollViz.add(this.scrollThumb);

    this.scrollLines = [];
    for (let i = 0; i < 5; i++) {
      const mat = new THREE.MeshBasicMaterial({ color: 0xf5f5f7, transparent: true, opacity: 0 });
      const bar = new THREE.Mesh(new THREE.PlaneGeometry(i % 2 === 0 ? 0.62 : 0.44, 0.036), mat);
      bar.position.set(2.36, 0, 0.25);
      this.scrollViz.add(bar);
      this.scrollLines.push({ mesh: bar, mat, idx: i });
    }

    const chevGeo = makeChevron(0.13, 0.030);
    this.chevUpMat = new THREE.MeshBasicMaterial({ color: 0x30d158, transparent: true, opacity: 0 });
    this.chevUp = new THREE.Mesh(chevGeo, this.chevUpMat);
    this.chevUp.position.set(1.85, 1.30, 0.28);
    this.scrollViz.add(this.chevUp);

    this.chevDnMat = new THREE.MeshBasicMaterial({ color: 0x30d158, transparent: true, opacity: 0 });
    this.chevDn = new THREE.Mesh(chevGeo, this.chevDnMat);
    this.chevDn.position.set(1.85, -1.30, 0.28);
    this.chevDn.rotation.z = Math.PI;
    this.scrollViz.add(this.chevDn);

    this.rollArcMat = new THREE.MeshBasicMaterial({ color: 0x30d158, transparent: true, opacity: 0 });
    this.rollArc = new THREE.Mesh(new THREE.TorusGeometry(0.68, 0.015, 8, 36, 1.15), this.rollArcMat);
    this.rollArc.position.set(0, 0.1, -0.05);
    this.rollArc.rotation.z = Math.PI * 0.52;
    this.ringGroup.add(this.rollArc);

    this.scrollVizOpacity = 0;

    // Drag-to-orbit & wheel zoom
    const dom = this.renderer.domElement;
    dom.style.cursor = 'grab';
    dom.addEventListener('pointerdown', (e) => {
      this.dragging = true;
      this.lastX = e.clientX;
      this.lastY = e.clientY;
      dom.style.cursor = 'grabbing';
    });
    window.addEventListener('pointerup', () => {
      this.dragging = false;
      dom.style.cursor = 'grab';
    });
    window.addEventListener('pointermove', (e) => {
      if (!this.dragging) return;
      this.userOrbited = true;
      const dx = e.clientX - this.lastX;
      const dy = e.clientY - this.lastY;
      this.lastX = e.clientX;
      this.lastY = e.clientY;
      this.yaw -= dx * 0.008;
      this.pitch = Math.max(-0.55, Math.min(1.05, this.pitch + dy * 0.007));
      this.targetYaw = this.yaw;
      this.targetPitch = this.pitch;
    });
    dom.addEventListener('wheel', (e) => {
      e.preventDefault();
      this.userOrbited = true;
      this.dist = Math.max(6.2, Math.min(14.5, this.dist + e.deltaY * 0.006));
      this.targetDist = this.dist;
    }, { passive: false });

    this._onResize = () => this.resize();
    window.addEventListener('resize', this._onResize);

    this.t0 = performance.now();
    this._smoothRoll = 0;
    this._smoothPitch = 0;
    this._smoothYaw = 0;
    this._loop();
  }

  resize() {
    const w = Math.max(320, this.el.clientWidth);
    const h = Math.max(240, this.el.clientHeight);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
  }

  _applyPresetCamera(g) {
    // Thumb is on -X side for Left hand, mirrored +X for Right hand; finger points toward -Z.
    const s = this.leftHand ? 1 : -1;
    const presets = {
      aim: { yaw: 0.98 * s, pitch: 0.30, dist: 10.6 },       // 3/4 side showing hardware + sweep
      left_tap: { yaw: -1.04 * s, pitch: 0.14, dist: 8.8 },  // Thumb-side closeup: kiss clearly visible!
      handshake: { yaw: 2.66 * s, pitch: 0.18, dist: 9.8 },  // Near-fingertip view: 56° roll unmistakable!
      voice_lift: { yaw: 1.48 * s, pitch: 0.10, dist: 10.8 },// Side profile: 48° lift + voice waves crisp!
    };
    const p = presets[g] || presets.aim;
    this.targetYaw = p.yaw;
    this.targetPitch = p.pitch;
    this.targetDist = p.dist;
  }

  setGesture(g) {
    this.gesture = g;
    this.t0 = performance.now();
    this.userOrbited = false;
    this._applyPresetCamera(g);
  }

  setLiveMode(on) {
    this.liveMode = !!on;
    if (on) {
      this.userOrbited = false;
      this._applyPresetCamera('aim');
    }
  }

  setLeftHand(isLeft) {
    this.leftHand = !!isLeft;
    this.root.scale.x = isLeft ? 1 : -1;
    if (!this.userOrbited) this._applyPresetCamera(this.liveMode ? 'aim' : this.gesture);
  }

  triggerPulse(hex = 0x30d158) {
    this.pulseAmt = 1.0;
    this.pulseColor.set(hex);
  }

  updateLive(pose) {
    Object.assign(this.livePose, pose);
  }

  _updateCamera() {
    if (!this.dragging && !this.userOrbited) {
      let dy = this.targetYaw - this.yaw;
      while (dy > Math.PI) dy -= Math.PI * 2;
      while (dy < -Math.PI) dy += Math.PI * 2;
      this.yaw += dy * 0.085;
      this.pitch += (this.targetPitch - this.pitch) * 0.085;
      this.dist += (this.targetDist - this.dist) * 0.085;
    }
    const x = this.dist * Math.sin(this.yaw) * Math.cos(this.pitch);
    const y = this.dist * Math.sin(this.pitch) + 0.35;
    const z = this.dist * Math.cos(this.yaw) * Math.cos(this.pitch);
    this.camera.position.set(x, y, z);
    this.camera.lookAt(0, 0.08, -0.2);
  }

  _ease(x) {
    return x < 0.5 ? 2 * x * x : 1 - Math.pow(-2 * x + 2, 2) / 2;
  }

  _loop() {
    requestAnimationFrame(() => this._loop());
    const t = (performance.now() - this.t0) / 1000;
    this.pulseAmt = Math.max(0, this.pulseAmt - 0.032);

    let wPitch = 0, wYaw = 0, wRoll = 0;
    let thIn = 0.0;
    let cueGreen = false;
    let voiceActive = false;
    let scrollShow = false;
    let scrollPhase = 0;

    if (this.liveMode) {
      this._smoothRoll += (this.livePose.rollDeg - this._smoothRoll) * 0.22;
      this._smoothPitch += (this.livePose.elevDeg - this._smoothPitch) * 0.22;
      this._smoothYaw += (this.livePose.yawDeg - this._smoothYaw) * 0.22;
      wPitch = (this._smoothPitch * Math.PI) / 180;
      wYaw = (-this._smoothYaw * Math.PI) / 180;
      wRoll = (-this._smoothRoll * Math.PI) / 180;
      cueGreen = this.livePose.handshake || this.livePose.voice || this.pulseAmt > 0.2;
      voiceActive = this.livePose.voice;
      scrollShow = this.livePose.handshake;
      scrollPhase = Math.max(-1, Math.min(1, this._smoothPitch / 22));
    } else if (this.gesture === 'aim') {
      wYaw = Math.sin(t * 1.15) * 0.26;
      wPitch = Math.sin(t * 2.30) * 0.16;
    } else if (this.gesture === 'left_tap') {
      const u = (t % 2.1) / 2.1;
      if (u > 0.24 && u < 0.42) thIn = this._ease((u - 0.24) / 0.18);
      else if (u >= 0.42 && u < 0.62) thIn = 1 - this._ease((u - 0.42) / 0.20);
      if (u >= 0.39 && u < 0.44 && this.pulseAmt < 0.35) this.triggerPulse(0x30d158);
      cueGreen = thIn > 0.65 || this.pulseAmt > 0.25;
      wPitch = Math.sin(thIn * Math.PI) * 0.025;
    } else if (this.gesture === 'handshake') {
      const u = (t % 3.8) / 3.8;
      if (u < 0.22) wRoll = -this._ease(u / 0.22) * 0.98;
      else if (u < 0.78) {
        wRoll = -0.98;
        scrollPhase = Math.sin(((u - 0.22) / 0.56) * Math.PI * 2);
        wPitch = scrollPhase * 0.22;
        cueGreen = true;
        scrollShow = true;
      } else {
        wRoll = -0.98 * (1 - this._ease((u - 0.78) / 0.22));
      }
      this.rollArcMat.opacity += (0.55 - this.rollArcMat.opacity) * 0.14;
    } else if (this.gesture === 'voice_lift') {
      const u = (t % 3.2) / 3.2;
      let lift = 0;
      if (u < 0.26) lift = this._ease(u / 0.26);
      else if (u < 0.72) lift = 1;
      else lift = 1 - this._ease((u - 0.72) / 0.28);
      wPitch = lift * 0.78;
      cueGreen = lift > 0.85;
      voiceActive = lift > 0.85;
    }

    if (this.gesture !== 'handshake' && !this.livePose.handshake) {
      this.rollArcMat.opacity += (0 - this.rollArcMat.opacity) * 0.18;
    }

    this.wristPivot.rotation.set(wPitch, wYaw, wRoll);
    this.indexF.base.rotation.x = 0.04;

    // Verified FK thumb kinematics: rests clear below/out (-1.15, -0.39), taps exact ring green dot (-1.035, +0.025)
    const restPX = -0.10, restPY = 0.24, restTX = -0.06, restTY = -0.04;
    const tapPX = 0.18, tapPY = 0.22, tapTX = 0.03, tapTY = -0.18;
    this.thumbPivot.rotation.set(
      restPX + (tapPX - restPX) * thIn,
      restPY + (tapPY - restPY) * thIn,
      0.0,
    );
    this.thumbTipPivot.rotation.set(
      restTX + (tapTX - restTX) * thIn,
      restTY + (tapTY - restTY) * thIn,
      0.0,
    );

    this.tapCue.material.opacity = this.gesture === 'left_tap' && !this.liveMode ? 0.5 : 0.0;

    this.ledMat.color.setHex(cueGreen ? 0x30d158 : 0xd4d4d8);
    if (this.pulseAmt > 0.01) {
      const s = 0.9 + (1 - this.pulseAmt) * 2.1;
      this.ripple.scale.set(s, s, 1);
      this.ripple.material.color.copy(this.pulseColor);
      this.ripple.material.opacity = this.pulseAmt * 0.78;
    } else {
      this.ripple.material.opacity = 0;
    }

    this.voiceRings.forEach((m, i) => {
      if (voiceActive) {
        const p = (t * 1.15 + i * 0.33) % 1;
        const sc = 0.8 + p * 1.85;
        m.scale.set(sc, sc, 1);
        m.position.y = 0.58 + p * 0.62;
        m.material.opacity = (1 - p) * 0.52;
      } else {
        m.material.opacity = 0;
      }
    });

    const targetOp = (this.gesture === 'handshake' || scrollShow) ? 1 : 0;
    this.scrollVizOpacity += (targetOp - this.scrollVizOpacity) * 0.12;
    this.scrollViz.quaternion.copy(this.camera.quaternion);
    this.scrollTrackMat.opacity = this.scrollVizOpacity * 0.22;
    this.scrollThumbMat.opacity = this.scrollVizOpacity * (scrollShow ? 0.95 : 0.45);
    this.scrollThumb.position.y = scrollPhase * 0.72;
    this.chevUpMat.opacity = this.scrollVizOpacity * (scrollPhase > 0.15 ? 0.95 : 0.28);
    this.chevDnMat.opacity = this.scrollVizOpacity * (scrollPhase < -0.15 ? 0.95 : 0.28);
    this.scrollLines.forEach((ln) => {
      const yBase = (ln.idx - 2) * 0.36;
      const shifted = ((yBase - scrollPhase * 0.55 + 1.8) % 1.8) - 0.9;
      ln.mesh.position.y = shifted;
      const fade = Math.max(0, 1 - Math.abs(shifted) / 0.85);
      ln.mat.opacity = this.scrollVizOpacity * fade * 0.32;
    });

    this._updateCamera();
    this.renderer.render(this.scene, this.camera);
  }
}

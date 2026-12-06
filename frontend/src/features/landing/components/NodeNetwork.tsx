import { useEffect, useRef } from "react";
import * as THREE from "three";

/**
 * The landing's node cloud: a real, grabbable 3D volume.
 *
 * Interaction is direct manipulation, not decoration:
 *  - drag rotates the cloud (yaw/pitch, pointer-captured, with inertia that
 *    decays back into a slow idle spin); on touch only horizontal deltas turn
 *    it, so a vertical swipe still scrolls the page;
 *  - hovering a node raycast-lights it and the cursor says so;
 *  - when not dragging, the camera leans a few units after the pointer, so
 *    the volume shifts against itself.
 *
 * Depth is painted three ways: node sprites scale and dim by world-space z,
 * the links are camera-facing ribbons whose width and alpha follow the same
 * depth, and a fog fades distant ribbons into the page background.  Links are
 * ribbons rather than `LineSegments` because WebGL ignores `linewidth`: a
 * 1 px line at 20 % opacity is invisible on a dark landing.
 *
 * The palette is read from the CSS variables and re-applied whenever the
 * appearance switch changes `class` / `data-accent` / `data-style`, so a theme
 * change is visible without a reload.  `prefers-reduced-motion` renders one
 * static frame and installs no pointer listeners.
 */

const BG_FALLBACK = "240 8% 6%";
const PRIMARY_FALLBACK = "239 84% 67%";

function cssColor(name: string, fallback: string): THREE.Color {
  const raw = getComputedStyle(document.documentElement)
    .getPropertyValue(name)
    .trim() || fallback;
  return new THREE.Color(`hsl(${raw.split(/\s+/).join(", ")})`);
}

export default function NodeNetwork() {
  const host = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const node = host.current;
    if (!node) return;
    const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;

    const scene = new THREE.Scene();
    scene.fog = new THREE.Fog(cssColor("--background", BG_FALLBACK), 12, 38);
    const camera = new THREE.PerspectiveCamera(58, 1, 0.1, 200);
    camera.position.set(0, 0, 26);
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(Math.max(devicePixelRatio, 1), 2));
    node.appendChild(renderer.domElement);
    const canvas = renderer.domElement;

    // ----- palette ---------------------------------------------------------
    const cyan = new THREE.Color("hsl(187, 92%, 62%)");
    const white = new THREE.Color(0xffffff);
    let accent = cssColor("--primary", PRIMARY_FALLBACK);
    let hot = accent.clone().lerp(white, 0.6);
    let linkColor = accent.clone().lerp(cyan, 0.35);

    // One soft-dot texture: bright core falling into a wide halo.  Every node
    // is two tinted sprites of it (core + halo), which reads as glow without
    // a bloom pass.
    const glow = (() => {
      const size = 128;
      const c = document.createElement("canvas");
      c.width = c.height = size;
      const ctx = c.getContext("2d");
      if (ctx) {
        const g = ctx.createRadialGradient(
          size / 2, size / 2, 0, size / 2, size / 2, size / 2,
        );
        g.addColorStop(0, "rgba(255,255,255,1)");
        g.addColorStop(0.12, "rgba(255,255,255,0.72)");
        g.addColorStop(0.3, "rgba(255,255,255,0.2)");
        g.addColorStop(0.6, "rgba(255,255,255,0.05)");
        g.addColorStop(1, "rgba(255,255,255,0)");
        ctx.fillStyle = g;
        ctx.fillRect(0, 0, size, size);
      }
      return new THREE.CanvasTexture(c);
    })();

    // Ribbon texture: bright along the seam, transparent at the edges, with a
    // gentle fade at both ends so a link does not end in a hard cut.
    const ribbon = (() => {
      const w = 16;
      const h = 64;
      const c = document.createElement("canvas");
      c.width = w;
      c.height = h;
      const ctx = c.getContext("2d");
      if (ctx) {
        const across = ctx.createLinearGradient(0, 0, 0, h);
        across.addColorStop(0, "rgba(255,255,255,0)");
        across.addColorStop(0.5, "rgba(255,255,255,0.9)");
        across.addColorStop(1, "rgba(255,255,255,0)");
        ctx.fillStyle = across;
        ctx.fillRect(0, 0, w, h);
        const along = ctx.createLinearGradient(0, 0, w, 0);
        along.addColorStop(0, "rgba(255,255,255,0.55)");
        along.addColorStop(0.5, "rgba(255,255,255,1)");
        along.addColorStop(1, "rgba(255,255,255,0.55)");
        ctx.globalCompositeOperation = "destination-in";
        ctx.fillStyle = along;
        ctx.fillRect(0, 0, w, h);
      }
      const texture = new THREE.CanvasTexture(c);
      texture.needsUpdate = true;
      return texture;
    })();

    // ----- the volume ------------------------------------------------------
    const count = innerWidth < 640 ? 92 : 140;
    const radii = { x: 11.5, y: 8, z: 10.5 };
    const anchors = Array.from({ length: count }, () => {
      const v = new THREE.Vector3().randomDirection().multiplyScalar(
        Math.cbrt(Math.random()),
      );
      return new THREE.Vector3(v.x * radii.x, v.y * radii.y, v.z * radii.z);
    });
    const phases = anchors.map(() => Math.random() * Math.PI * 2);
    const bases = anchors.map(() => 0.6 + Math.random() * 0.85);
    const current = anchors.map((p) => p.clone());

    const cloud = new THREE.Group();
    cloud.rotation.order = "YXZ";
    scene.add(cloud);

    const tintFor = (p: THREE.Vector3) =>
      accent.clone().lerp(cyan, (p.y / radii.y + 1) / 2 * 0.7);

    const cores: THREE.Sprite[] = [];
    const halos: THREE.Sprite[] = [];
    anchors.forEach((p, i) => {
      const tint = tintFor(p);
      const core = new THREE.Sprite(
        new THREE.SpriteMaterial({
          map: glow, color: tint, transparent: true, opacity: 0.95,
          depthWrite: false, blending: THREE.AdditiveBlending, fog: false,
        }),
      );
      core.position.copy(p);
      core.scale.setScalar(bases[i]);
      core.userData.index = i;
      core.userData.tint = tint;
      core.userData.lit = 0;
      cloud.add(core);
      cores.push(core);

      const halo = new THREE.Sprite(
        new THREE.SpriteMaterial({
          map: glow, color: tint, transparent: true, opacity: 0.3,
          depthWrite: false, blending: THREE.AdditiveBlending, fog: false,
        }),
      );
      halo.position.copy(p);
      halo.scale.setScalar(bases[i] * 3.2);
      cloud.add(halo);
      halos.push(halo);
    });

    // Two nearest neighbours per node: a web with structure, not a hairball.
    // Pairs are stored once (i < j) so a link is not painted twice.
    const pairs: [number, number][] = [];
    anchors.forEach((point, i) => {
      anchors
        .map((other, j) => ({ j, d: point.distanceTo(other) }))
        .filter(({ j, d }) => j > i && d < 5.0)
        .sort((a, b) => a.d - b.d)
        .slice(0, 2)
        .forEach(({ j }) => pairs.push([i, j]));
    });

    const ribbonGeometry = new THREE.PlaneGeometry(1, 1);
    const ribbons = pairs.map(() => {
      const mesh = new THREE.Mesh(
        ribbonGeometry,
        new THREE.MeshBasicMaterial({
          map: ribbon, color: linkColor, transparent: true, opacity: 0.35,
          depthWrite: false, blending: THREE.NormalBlending, fog: true,
        }),
      );
      cloud.add(mesh);
      return mesh;
    });

    // ----- state ------------------------------------------------------------
    const ndc = new THREE.Vector2();
    const raycaster = new THREE.Raycaster();
    const hitPoint = new THREE.Vector3();
    const worldPos = new THREE.Vector3();
    const camLocal = new THREE.Vector3();
    const dirV = new THREE.Vector3();
    const midV = new THREE.Vector3();
    const normalV = new THREE.Vector3();
    const upV = new THREE.Vector3();
    const basis = new THREE.Matrix4();
    const plane = new THREE.Plane(new THREE.Vector3(0, 0, 1), 0);
    const IDLE_SPIN = 0.0022;
    let inside = false;
    let dragging = false;
    let hovered: THREE.Sprite | null = null;
    let lastX = 0;
    let lastY = 0;
    let vYaw = IDLE_SPIN;
    let vPitch = 0;

    const setCursor = () => {
      canvas.style.cursor = dragging ? "grabbing" : hovered ? "pointer" : "grab";
    };
    setCursor();

    const onMove = (event: PointerEvent) => {
      const rect = canvas.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      ndc.set(
        ((event.clientX - rect.left) / rect.width) * 2 - 1,
        -((event.clientY - rect.top) / rect.height) * 2 + 1,
      );
      inside = true;
      if (dragging) {
        const dx = event.clientX - lastX;
        // A vertical swipe belongs to the page on touch; keep it scrolling.
        const dy = event.pointerType === "touch" ? 0 : event.clientY - lastY;
        lastX = event.clientX;
        lastY = event.clientY;
        // Direct manipulation: the cloud turns under the pointer, 1:1.
        vYaw = vYaw * 0.55 + dx * 0.0062 * 0.45;
        vPitch = vPitch * 0.55 + dy * 0.0052 * 0.45;
        cloud.rotation.y += dx * 0.0062;
        cloud.rotation.x = THREE.MathUtils.clamp(
          cloud.rotation.x + dy * 0.0052, -1.15, 1.15,
        );
      }
    };
    const onDown = (event: PointerEvent) => {
      dragging = true;
      lastX = event.clientX;
      lastY = event.clientY;
      node.setPointerCapture(event.pointerId);
      setCursor();
    };
    const onUp = (event: PointerEvent) => {
      dragging = false;
      if (node.hasPointerCapture(event.pointerId)) {
        node.releasePointerCapture(event.pointerId);
      }
      setCursor();
    };
    const onLeave = () => {
      inside = false;
      ndc.set(0, 0);
    };

    if (!reduced) {
      node.addEventListener("pointermove", onMove, { passive: true });
      node.addEventListener("pointerdown", onDown);
      node.addEventListener("pointerup", onUp);
      node.addEventListener("pointercancel", onUp);
      node.addEventListener("pointerleave", onLeave);
      // No wheel listener: zoom used to swallow the page scroll.  Drag and
      // hover are the interaction; the framing is fixed at a readable z.
    }

    // ----- palette reactivity ---------------------------------------------
    const applyPalette = () => {
      accent = cssColor("--primary", PRIMARY_FALLBACK);
      hot = accent.clone().lerp(white, 0.6);
      linkColor = accent.clone().lerp(cyan, 0.35);
      (scene.fog as THREE.Fog).color.copy(cssColor("--background", BG_FALLBACK));
      cores.forEach((core, i) => {
        const tint = tintFor(anchors[i]);
        core.userData.tint = tint;
        (halos[i].material as THREE.SpriteMaterial).color.copy(tint);
      });
      ribbons.forEach((mesh) => {
        (mesh.material as THREE.MeshBasicMaterial).color.copy(linkColor);
      });
    };
    const themeObserver = new MutationObserver(applyPalette);
    themeObserver.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["class", "data-accent", "data-style"],
    });

    // ----- frame ------------------------------------------------------------
    const place = (t: number) => {
      spritesReset();
      raycaster.setFromCamera(ndc, camera);

      let hit: THREE.Sprite | null = null;
      if (inside && !dragging && !reduced) {
        const found = raycaster.intersectObjects(cores, false);
        if (found.length) hit = found[0].object as THREE.Sprite;
        if (raycaster.ray.intersectPlane(plane, hitPoint)) {
          const local = cloud.worldToLocal(hitPoint.clone());
          current.forEach((p) => {
            const dx = p.x - local.x;
            const dy = p.y - local.y;
            const dz = p.z - local.z;
            const d = Math.sqrt(dx * dx + dy * dy + dz * dz);
            if (d < 3.2 && d > 1e-4) {
              const k = ((3.2 - d) * 0.2) / d;
              p.x += dx * k;
              p.y += dy * k;
              p.z += dz * k;
            }
          });
        }
      }
      if (hit !== hovered) {
        hovered = hit;
        setCursor();
      }

      // Depth shading needs the *rotated* z: near nodes bloom, far nodes sink.
      scene.updateMatrixWorld();
      cloud.worldToLocal(camLocal.copy(camera.position));
      cores.forEach((core, i) => {
        const p = current[i];
        core.position.copy(p);
        halos[i].position.copy(p);
        cloud.localToWorld(worldPos.copy(p));
        const depth = THREE.MathUtils.clamp((worldPos.z + 12) / 24, 0, 1);
        const pulse = reduced ? 1 : 1 + Math.sin(t * 1.3 + phases[i]) * 0.07;
        const lit = core.userData.lit as number;
        const near = 0.3 + depth * 0.7;
        core.scale.setScalar(bases[i] * pulse * (0.75 + depth * 0.6) * (1 + lit * 0.7));
        halos[i].scale.setScalar(bases[i] * pulse * 2.8 * (0.75 + depth * 0.6) * (1 + lit * 1.1));
        const cm = core.material as THREE.SpriteMaterial;
        const hm = halos[i].material as THREE.SpriteMaterial;
        cm.opacity = 0.45 + near * 0.5;
        hm.opacity = 0.08 + near * 0.16 + lit * 0.3;
        cm.color.copy(core.userData.tint as THREE.Color).lerp(hot, lit);
        hm.color.copy(core.userData.tint as THREE.Color).lerp(hot, lit * 0.7);
      });

      // Links: ribbons that always face the camera.  Width and alpha carry
      // the same world-z depth the nodes use, and fog fades the far ones.
      pairs.forEach(([i, j], k) => {
        const a = current[i];
        const b = current[j];
        dirV.subVectors(b, a);
        const length = dirV.length();
        if (length < 1e-4) {
          ribbons[k].visible = false;
          return;
        }
        dirV.divideScalar(length);
        midV.addVectors(a, b).multiplyScalar(0.5);
        normalV.subVectors(camLocal, midV).cross(dirV);
        if (normalV.lengthSq() < 1e-8) {
          normalV.set(0, 0, 1);
        } else {
          normalV.normalize();
        }
        upV.crossVectors(normalV, dirV).normalize();
        basis.makeBasis(dirV, upV, normalV);
        const mesh = ribbons[k];
        mesh.visible = true;
        mesh.position.copy(midV);
        mesh.quaternion.setFromRotationMatrix(basis);
        cloud.localToWorld(worldPos.copy(midV));
        const depth = THREE.MathUtils.clamp((worldPos.z + 12) / 24, 0, 1);
        mesh.scale.set(length, 0.09 + depth * 0.07, 1);
        const material = mesh.material as THREE.MeshBasicMaterial;
        material.opacity = 0.12 + depth * 0.25; // 0.12 far .. 0.37 near
        material.color.copy(linkColor);
      });
    };

    const spritesReset = () => {
      // Recompute from anchors each frame: drift and pointer pushes never
      // accumulate, and hover lighting lerps towards its target.
      cores.forEach((core, i) => {
        const p = current[i];
        p.copy(anchors[i]);
        if (!reduced) {
          const wave = t0 * 0.45 + phases[i];
          p.x += Math.sin(wave) * 0.24;
          p.y += Math.cos(wave * 0.8) * 0.24;
          p.z += Math.sin(wave * 0.6 + phases[i]) * 0.24;
        }
        const want = core === hovered && !dragging ? 1 : 0;
        core.userData.lit = (core.userData.lit as number)
          + (want - (core.userData.lit as number)) * (reduced ? 1 : 0.14);
      });
    };

    let frame = 0;
    let visible = true;
    const clock = new THREE.Clock();
    let t0 = 0;
    const draw = () => {
      frame = requestAnimationFrame(draw);
      if (!visible) return;
      const t = clock.getElapsedTime();
      t0 = t;

      // Inertia: released drags keep spinning and decay back to idle.
      if (!dragging) {
        cloud.rotation.y += vYaw;
        cloud.rotation.x = THREE.MathUtils.clamp(
          cloud.rotation.x + vPitch, -1.15, 1.15,
        );
        vYaw += (IDLE_SPIN - vYaw) * 0.015;
        vPitch *= 0.92;
      }

      // Camera: a lean after the pointer when not dragging (no wheel zoom).
      if (!dragging) {
        camera.position.x += (ndc.x * 3.2 - camera.position.x) * 0.06;
        camera.position.y += (ndc.y * 2.2 - camera.position.y) * 0.06;
      }
      camera.lookAt(0, 0, 0);

      place(t);
      renderer.render(scene, camera);
    };

    if (reduced) {
      place(0);
      renderer.render(scene, camera);
    } else {
      draw();
    }

    const observer = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      if (visible && reduced) renderer.render(scene, camera);
    });
    observer.observe(node);

    const resize = () => {
      const { clientWidth, clientHeight } = node;
      renderer.setSize(clientWidth, clientHeight);
      camera.aspect = clientWidth / Math.max(clientHeight, 1);
      camera.updateProjectionMatrix();
      if (reduced) renderer.render(scene, camera);
    };
    resize();
    const resized = new ResizeObserver(resize);
    resized.observe(node);

    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      resized.disconnect();
      themeObserver.disconnect();
      node.removeEventListener("pointermove", onMove);
      node.removeEventListener("pointerdown", onDown);
      node.removeEventListener("pointerup", onUp);
      node.removeEventListener("pointercancel", onUp);
      node.removeEventListener("pointerleave", onLeave);
      cores.forEach((s) => (s.material as THREE.Material).dispose());
      halos.forEach((s) => (s.material as THREE.Material).dispose());
      ribbonGeometry.dispose();
      ribbons.forEach((m) => (m.material as THREE.Material).dispose());
      glow.dispose();
      ribbon.dispose();
      renderer.dispose();
      renderer.domElement.remove();
    };
  }, []);

  return (
    <div
      ref={host}
      aria-hidden="true"
      className="node-network h-full w-full touch-pan-y [mask-image:radial-gradient(closest-side,black_70%,transparent)]"
    />
  );
}

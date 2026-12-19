// Registered geometry stays in project metres, Z up, including the point overlay.
import * as THREE from "three";

export function unpackModel(buffer) {
  const view = new DataView(buffer);
  if (buffer.byteLength < 8 || view.getUint32(0) !== 0x50534d31) throw Error("Unknown scan model");
  const length = view.getUint32(4, true);
  if (length % 4 || length + 8 > buffer.byteLength) throw Error("Invalid model header");
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 8, length)));
  let offset = length + 8;
  if (header.sizes?.length !== 6) throw Error("Invalid geometry directory");
  const arrays = header.sizes.map((n, i) => {
    if (!Number.isSafeInteger(n) || n < 0 || (i < 5 && n % 3) || offset + n*4 > buffer.byteLength)
      throw Error("Truncated scan geometry");
    const array = i % 2 ? new Uint32Array(buffer, offset, n) : new Float32Array(buffer, offset, n);
    offset += n * 4;
    return array;
  });
  if (offset !== buffer.byteLength) throw Error("Unexpected geometry length");
  return {header, arrays};
}

function mesh(xyz, indices, color, name) {
  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.BufferAttribute(xyz, 3));
  geo.setIndex(new THREE.BufferAttribute(indices, 1));
  geo.computeVertexNormals();
  const surface = new THREE.Mesh(geo, new THREE.MeshStandardMaterial({
    color, roughness: 1, side: THREE.DoubleSide,
  }));
  surface.name = name;
  return surface;
}

function trunk(rings, number) {
  const sides = 48;
  const xyz = [], faces = [];
  for (const [i, [z, x, y, radius]] of rings.entries()) {
    for (let j = 0; j < sides; ++j) {
      const a = j * 2 * Math.PI / sides;
      xyz.push(x + radius*Math.cos(a), y + radius*Math.sin(a), z);
      const p = i*sides + j, q = i*sides + (j+1)%sides;
      if (i) faces.push(p-sides, q-sides, q, p-sides, q, p);
    }
  }
  // Duplicate the two rims for flat end normals and smooth sides.
  for (const end of [0, rings.length-1]) {
    const start = xyz.length/3;
    xyz.push(...xyz.slice(3*end*sides, 3*(end+1)*sides));
    for (let j = 1; j < sides-1; j++) {
      if (end) faces.push(start, start+j, start+j+1);
      else faces.push(start, start+j+1, start+j);
    }
  }
  const solid = mesh(new Float32Array(xyz), new Uint32Array(faces), 0xd2ac82,
              "Tree T" + String(number).padStart(2, "0"));
  const cut = new THREE.Mesh(new THREE.CircleGeometry(1,sides),
    new THREE.MeshBasicMaterial({color: 0xf3c689, side: THREE.DoubleSide}));
  cut.visible = false;
  solid.add(cut);
  // Parallel rings have linear centres and radii between consecutive levels.
  solid.userData.cutAt = z => {
    cut.visible = z > rings[0][0] && z < rings.at(-1)[0];
    if (!cut.visible) return;
    const i = rings.findIndex(r => r[0] >= z);
    const a = rings[i-1], b = rings[i], f = (z-a[0])/(b[0]-a[0]);
    const at = k => a[k]+(b[k]-a[k])*f;
    cut.scale.setScalar(at(3));
    cut.position.set(at(1),at(2),z-.0001);
  };
  return solid;
}

const palette = ["#38e3d2","#ff864b","#dda0ff","#f7d85b","#5ab4ff","#f383ac"];

function pathObject(path, index) {
  const group = new THREE.Group();
  const color = palette[index] || "hsl(" + Math.round(index*137.508%360) + ",90%,65%)";
  group.name = path.stationary ? "Station " + (index+1) : "Walk " + (index+1);
  group.userData = {color, path};
  const paint = new THREE.MeshBasicMaterial({color});
  // Paths stay visible through leaves. A faint outline locates the part
  // behind opaque geometry without drawing a second solid line.
  const shadow = new THREE.MeshBasicMaterial({
    color, transparent: true, opacity: .46, depthWrite: false, depthTest: false,
  });
  function mark(geometry, position) {
    for (const material of [paint, shadow]) {
      const mesh = new THREE.Mesh(geometry, material);
      if (position) mesh.position.copy(position);
      if (material === shadow) mesh.renderOrder = 2;
      group.add(mesh);
    }
  }
  for (const segment of path.segments) {
    const pts = segment.map(p => new THREE.Vector3(...p));
    if (pts.length > 1) {
      const curve = new THREE.CatmullRomCurve3(pts);
      mark(new THREE.TubeGeometry(curve, Math.min(8000, pts.length * 2), .075, 8, false));
    }
    if (pts.length) mark(new THREE.SphereGeometry(path.stationary ? .26 : .145, 18, 12), pts[0]);
    if (pts.length > 1) mark(new THREE.SphereGeometry(.12, 18, 12), pts.at(-1));
  }
  return group;
}

export function buildScan(buffer, sources = []) {
  const {header, arrays} = unpackModel(buffer);
  const [vertices, faces, grade, groundFaces, positions, scatter] = arrays;
  const root = new THREE.Group(), layers = new Map();
  function add(name, ...parts) {
    if (!parts.length) return;
    root.add(...parts);
    layers.set(name, parts);
  }
  if (faces.length) add("Surface", mesh(vertices, faces, 0xb0c2c7, "Scan surface"));
  if (scatter.length) {
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    geo.setIndex(new THREE.BufferAttribute(scatter, 1));
    const points = new THREE.Points(geo, new THREE.PointsMaterial({
      color: 0x92b7b8, size: 1.45, sizeAttenuation: false,
    }));
    points.name = "Unmeshed returns";
    add("Detail", points);
  }
  add("Trunks", ...header.trees.map((rings, i) => trunk(rings, i+1)));
  if (groundFaces.length) {
    const land = mesh(grade, groundFaces, 0xffffff, "Ground");
    land.geometry.computeBoundingBox();
    const {min,max} = land.geometry.boundingBox;
    const low = new THREE.Color(0x385964), high = new THREE.Color(0x9eb399);
    const shades = new Float32Array(grade.length);
    const color = new THREE.Color();
    for (let i = 0; i < grade.length; i += 3) {
      const t = (grade[i+2]-min.z)/Math.max(.01,max.z-min.z);
      color.lerpColors(low,high,t).toArray(shades,i);
    }
    land.geometry.setAttribute("color",new THREE.BufferAttribute(shades,3));
    land.material.vertexColors = true;
    add("Ground",land);
  }
  const ids = new Map(sources.map((id,i) => [id,i]));
  const paths = header.paths.map(path => {
    if (!ids.has(path.source)) ids.set(path.source,ids.size);
    return pathObject(path,ids.get(path.source));
  });
  if (paths.length === 1 && paths[0].userData.path.stationary) paths[0].name = "Stationary";
  add("Paths", ...paths);
  const raw = new THREE.BufferGeometry();
  raw.setAttribute("position", new THREE.BufferAttribute(positions, 3));
  const points = new THREE.Points(raw, new THREE.PointsMaterial({
    color: 0x67e3ff, size: 1.7, sizeAttenuation: false,
  }));
  points.name = "Registered returns";
  points.visible = false;
  add("Points", points);
  return {root, layers, header, paths, faces: faces.length/3, samples: positions.length/3};
}

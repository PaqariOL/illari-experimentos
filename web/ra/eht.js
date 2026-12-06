// eht.js — Orbitales moleculares en el celular con Hückel extendido (Hoffmann, 1963).
// Cualitativo: las formas del HOMO, LUMO, π, pares libres salen bien; las energías no son confiables.
// Funciona con cualquier molécula (también las buscadas en PubChem), sin internet y en milisegundos.
//
//   calcularEHT(atomos, carga)      atomos = [{ el, x, y, z }] en Å
//   valoresEnRejilla(res, k, caja)  valores del orbital k en una rejilla cúbica (para dibujar la superficie)

const BOHR = 0.52917721;
const K_WH = 1.75; // constante de Wolfsberg–Helmholz

// Parámetros de Hoffmann/Alvarez: Hii (eV) y exponente de Slater ζ de cada capa de valencia
const PARAM = {
  H: { n: 1, s: [-13.6, 1.3] },
  B: { n: 2, s: [-15.2, 1.3], p: [-8.5, 1.3] },
  C: { n: 2, s: [-21.4, 1.625], p: [-11.4, 1.625] },
  N: { n: 2, s: [-26.0, 1.95], p: [-13.4, 1.95] },
  O: { n: 2, s: [-32.3, 2.275], p: [-14.8, 2.275] },
  F: { n: 2, s: [-40.0, 2.425], p: [-18.1, 2.425] },
  Si: { n: 3, s: [-17.3, 1.383], p: [-9.2, 1.383] },
  P: { n: 3, s: [-18.6, 1.75], p: [-14.0, 1.3] },
  S: { n: 3, s: [-20.0, 2.122], p: [-11.0, 1.827] },
  Cl: { n: 3, s: [-26.3, 2.183], p: [-14.2, 1.733] },
  Br: { n: 4, s: [-22.07, 2.588], p: [-13.1, 2.131] },
  I: { n: 5, s: [-18.0, 2.679], p: [-12.7, 2.322] },
};
const VALENCIA = { H: 1, B: 3, C: 4, N: 5, O: 6, F: 7, Si: 4, P: 5, S: 6, Cl: 7, Br: 7, I: 7 };
export const ELEMENTOS_EHT = Object.keys(PARAM);

// Desarrollo STO-3G de los orbitales de Slater con ζ = 1 (exponentes α y coeficientes d).
// Para un ζ cualquiera, los exponentes se multiplican por ζ².
const STO3G = {
  '1s': { a: [2.22766, 0.405771, 0.109818], d: [0.154329, 0.535328, 0.444635] },
  '2s': { a: [0.992752, 0.230694, 0.0750289], d: [-0.0999672, 0.399513, 0.700115] },
  '2p': { a: [0.995676, 0.231374, 0.0752499], d: [0.155916, 0.607684, 0.391957] },
  '3s': { a: [0.482331, 0.134569, 0.0526695], d: [-0.21962, 0.225595, 0.900398] },
  '3p': { a: [0.483381, 0.134862, 0.0527841], d: [0.0105876, 0.595167, 0.462001] },
  '4s': { a: [0.246146, 0.0908435, 0.0401175], d: [-0.308844, 0.0196064, 1.13103] },
  '4p': { a: [0.246771, 0.091074, 0.0402192], d: [-0.121547, 0.571523, 0.549895] },
  '5s': { a: [0.134723, 0.0725402, 0.0320423], d: [-0.384264, -0.197257, 1.3755] },
  '5p': { a: [0.13508, 0.0727324, 0.0321272], d: [-0.348169, 0.629032, 0.666283] },
};

function baseDe(atomos) {
  const base = [];
  atomos.forEach((a, i) => {
    const P = PARAM[a.el];
    const c = [a.x / BOHR, a.y / BOHR, a.z / BOHR];
    const prim = (tipo, zeta) => {
      const s = STO3G[`${P.n}${tipo}`];
      return s.a.map((al, k) => ({ a: al * zeta * zeta, d: s.d[k] }));
    };
    base.push({ atomo: i, l: 0, eje: -1, n: P.n, zeta: P.s[1], H: P.s[0], c, prim: prim('s', P.s[1]) });
    if (P.p) for (let eje = 0; eje < 3; eje++) base.push({ atomo: i, l: 1, eje, n: P.n, zeta: P.p[1], H: P.p[0], c, prim: prim('p', P.p[1]) });
  });
  return base;
}

// Solapamiento entre dos funciones contraídas (gaussianas s o p normalizadas)
function solapamiento(u, v) {
  const AB = [u.c[0] - v.c[0], u.c[1] - v.c[1], u.c[2] - v.c[2]];
  const R2 = AB[0] * AB[0] + AB[1] * AB[1] + AB[2] * AB[2];
  let S = 0;
  for (const g of u.prim) for (const h of v.prim) {
    const a = g.a, b = h.a, p = a + b;
    const K = Math.exp((-a * b / p) * R2) * (Math.PI / p) ** 1.5;
    const Na = (2 * a / Math.PI) ** 0.75 * (u.l ? 2 * Math.sqrt(a) : 1);
    const Nb = (2 * b / Math.PI) ** 0.75 * (v.l ? 2 * Math.sqrt(b) : 1);
    // P − A y P − B, componente por componente
    const PA = (k) => (b / p) * (v.c[k] - u.c[k]), PB = (k) => (a / p) * (u.c[k] - v.c[k]);
    let f;
    if (!u.l && !v.l) f = 1;
    else if (u.l && !v.l) f = PA(u.eje);
    else if (!u.l && v.l) f = PB(v.eje);
    else f = PA(u.eje) * PB(v.eje) + (u.eje === v.eje ? 1 / (2 * p) : 0);
    S += g.d * h.d * Na * Nb * K * f;
  }
  return S;
}

// Diagonalización de una matriz simétrica (Jacobi cíclico). Devuelve valores y vectores (columnas) ordenados.
function jacobi(A0) {
  const n = A0.length, A = A0.map((f) => Float64Array.from(f));
  const V = Array.from({ length: n }, (_, i) => { const f = new Float64Array(n); f[i] = 1; return f; });
  for (let barrido = 0; barrido < 60; barrido++) {
    let fuera = 0;
    for (let p = 0; p < n; p++) for (let q = p + 1; q < n; q++) fuera += A[p][q] * A[p][q];
    if (fuera < 1e-18) break;
    for (let p = 0; p < n; p++) for (let q = p + 1; q < n; q++) {
      const apq = A[p][q];
      if (Math.abs(apq) < 1e-14) continue;
      const th = (A[q][q] - A[p][p]) / (2 * apq);
      const t = Math.sign(th || 1) / (Math.abs(th) + Math.sqrt(th * th + 1));
      const c = 1 / Math.sqrt(t * t + 1), s = t * c;
      for (let k = 0; k < n; k++) {
        const akp = A[k][p], akq = A[k][q];
        A[k][p] = c * akp - s * akq; A[k][q] = s * akp + c * akq;
      }
      for (let k = 0; k < n; k++) {
        const apk = A[p][k], aqk = A[q][k];
        A[p][k] = c * apk - s * aqk; A[q][k] = s * apk + c * aqk;
      }
      for (let k = 0; k < n; k++) {
        const vkp = V[k][p], vkq = V[k][q];
        V[k][p] = c * vkp - s * vkq; V[k][q] = s * vkp + c * vkq;
      }
    }
  }
  const orden = [...Array(n).keys()].sort((i, j) => A[i][i] - A[j][j]);
  return { valores: orden.map((i) => A[i][i]), vectores: V.map((f) => Float64Array.from(orden.map((i) => f[i]))) };
}

/** Hückel extendido. Devuelve energías (eV, de menor a mayor), coeficientes (C[μ][k]) y el índice del HOMO. */
export function calcularEHT(atomos, carga = 0) {
  const falta = [...new Set(atomos.map((a) => a.el).filter((el) => !PARAM[el]))];
  if (falta.length) throw new Error(`Hückel extendido aún no tiene parámetros para ${falta.join(', ')}.`);
  const base = baseDe(atomos), n = base.length;
  const S = Array.from({ length: n }, () => new Float64Array(n));
  for (let i = 0; i < n; i++) for (let j = i; j < n; j++) S[i][j] = S[j][i] = i === j ? 1 : solapamiento(base[i], base[j]);
  const H = Array.from({ length: n }, () => new Float64Array(n));
  for (let i = 0; i < n; i++) for (let j = i; j < n; j++)
    H[i][j] = H[j][i] = i === j ? base[i].H : K_WH * S[i][j] * (base[i].H + base[j].H) / 2;
  // ortogonalización canónica: X = U s^(-1/2) (se descartan combinaciones casi dependientes)
  const { valores: s, vectores: U } = jacobi(S);
  const cols = s.map((v, k) => k).filter((k) => s[k] > 1e-7);
  const X = U.map((f) => Float64Array.from(cols.map((k) => f[k] / Math.sqrt(s[k]))));
  const m = cols.length;
  const HX = H.map((f) => Float64Array.from({ length: m }, (_, b) => { let t = 0; for (let k = 0; k < n; k++) t += f[k] * X[k][b]; return t; }));
  const Hp = Array.from({ length: m }, (_, a) => Float64Array.from({ length: m }, (_, b) => { let t = 0; for (let k = 0; k < n; k++) t += X[k][a] * HX[k][b]; return t; }));
  const { valores: E, vectores: Cp } = jacobi(Hp);
  const C = X.map((f) => Float64Array.from({ length: m }, (_, b) => { let t = 0; for (let k = 0; k < m; k++) t += f[k] * Cp[k][b]; return t; }));
  const electrones = atomos.reduce((t, a) => t + VALENCIA[a.el], 0) - carga;
  const homo = Math.ceil(electrones / 2) - 1;
  return { E, C, base, homo, electrones, impar: electrones % 2 === 1, metodo: 'Hückel extendido (cualitativo) // geometría actual' };
}

/** Nombre (HOMO, HOMO-1, LUMO, LUMO+1…) → índice del orbital. */
export function indiceOrbital(res, nombre) {
  const m = /^(HOMO|LUMO)(?:([+-])(\d))?$/.exec(nombre);
  if (!m) return -1;
  const d = Number(m[3] || 0) * (m[2] === '-' ? -1 : 1);
  return (m[1] === 'HOMO' ? res.homo : res.homo + 1) + d;
}

/**
 * Valores del orbital k en una rejilla cúbica de N³ puntos (en u.a.), con los orbitales de Slater exactos.
 * caja = { min: [x, y, z] (Å), lado (Å), N }. Índice = x + y·N + z·N² (como MarchingCubes de three.js).
 */
export function valoresEnRejilla(res, k, caja) {
  const { min, lado, N } = caja;
  const campo = new Float32Array(N * N * N);
  const paso = lado / (N - 1) / BOHR, o = min.map((v) => v / BOHR);
  const fact = (x) => (x <= 1 ? 1 : x * fact(x - 1));
  const usadas = res.base.map((b, mu) => ({ b, c: res.C[mu][k] })).filter((x) => Math.abs(x.c) > 1e-4).map(({ b, c }) => {
    // normalización radial (2ζ)^n·√(2ζ/(2n)!) y angular (1/√4π para s, √(3/4π)·x/r para p)
    const Nr = (2 * b.zeta) ** b.n * Math.sqrt(2 * b.zeta / fact(2 * b.n));
    const Ny = b.l ? Math.sqrt(3 / (4 * Math.PI)) : 1 / Math.sqrt(4 * Math.PI);
    return { b, f: c * Nr * Ny, corte: (b.n + 14) / b.zeta };
  });
  for (let iz = 0; iz < N; iz++) {
    const z = o[2] + iz * paso;
    for (let iy = 0; iy < N; iy++) {
      const y = o[1] + iy * paso;
      let idx = iy * N + iz * N * N;
      for (let ix = 0; ix < N; ix++, idx++) {
        const x = o[0] + ix * paso;
        let v = 0;
        for (const u of usadas) {
          const dx = x - u.b.c[0], dy = y - u.b.c[1], dz = z - u.b.c[2];
          const r = Math.sqrt(dx * dx + dy * dy + dz * dz);
          if (r > u.corte) continue;
          let rad = u.f * Math.exp(-u.b.zeta * r) * (u.b.n === 1 ? 1 : r ** (u.b.n - 1));
          if (u.b.l) rad *= r > 1e-9 ? (u.b.eje === 0 ? dx : u.b.eje === 1 ? dy : dz) / r : 0;
          v += rad;
        }
        campo[idx] = v;
      }
    }
  }
  return campo;
}

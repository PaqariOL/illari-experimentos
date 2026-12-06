"""
reaccion_ibo.py — PROTOTIPO: orbitales que cambian durante una reacción (al estilo de IboView).

  1. Trayectoria interpolada entre reactivo y producto (mismos átomos, mismo orden).
  2. En cada cuadro: HF/STO-3G (solo visual) y orbitales de enlace intrínsecos (IBO, Knizia 2013).
  3. Seguimiento: cada IBO se empareja con el más parecido del cuadro anterior y se fija su signo.
  4. Se eligen los IBO que más cambian (los «electrones que hacen la química»).
  5. Salida: un .glb animado (cada cuadro aparece y desaparece en su momento) + .json con los datos.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

BOHR_A = 0.52917721
RADIO_COV = {"H": 0.31, "C": 0.76, "N": 0.71, "O": 0.66, "F": 0.57, "Cl": 1.02, "S": 1.05, "P": 1.07}


# ---------------------------------------------------------------- trayectorias
def kabsch(P: np.ndarray, Q: np.ndarray) -> np.ndarray:
    """Q rotado/trasladado para quedar lo más cerca posible de P."""
    pc, qc = P.mean(0), Q.mean(0)
    H = (Q - qc).T @ (P - pc)
    U, _, Vt = np.linalg.svd(H)
    d = np.sign(np.linalg.det(Vt.T @ U.T))
    R = Vt.T @ np.diag([1, 1, d]) @ U.T
    return (R @ (Q - qc).T).T + pc


def interpolar(A: np.ndarray, B: np.ndarray, n: int) -> list[np.ndarray]:
    """Interpolación lineal (suavizada en los extremos) entre dos geometrías ya alineadas."""
    B = kabsch(A, B)
    t = np.linspace(0, 1, n)
    t = t * t * (3 - 2 * t)  # empieza y termina despacio
    return [(1 - x) * A + x * B for x in t]


def geometria_desde_smiles_mapeado(smiles: str, semilla: int = 7, diedros=()):
    """SMILES con números de mapa en TODOS los átomos (incluidos los H) → (símbolos, coordenadas) ordenados por mapa.
    diedros: [(mapa_a, mapa_b, mapa_c, mapa_d, grados)] para dejar la geometría lista para la reacción
    (por ejemplo, el H que migra del mismo lado que el átomo que lo recibe)."""
    from rdkit import Chem
    from rdkit.Chem import AllChem, rdMolTransforms

    p = Chem.SmilesParserParams()
    p.removeHs = False
    m = Chem.MolFromSmiles(smiles, p)
    m = Chem.AddHs(m)
    prm = AllChem.ETKDGv3()
    prm.randomSeed = semilla
    AllChem.EmbedMolecule(m, prm)
    AllChem.MMFFOptimizeMolecule(m)
    idx = {a.GetAtomMapNum(): a.GetIdx() for a in m.GetAtoms()}
    if diedros:
        props = AllChem.MMFFGetMoleculeProperties(m)
        ff = AllChem.MMFFGetMoleculeForceField(m, props)
        for a, b, c, d, g in diedros:
            rdMolTransforms.SetDihedralDeg(m.GetConformer(), idx[a], idx[b], idx[c], idx[d], g)
            ff.MMFFAddTorsionConstraint(idx[a], idx[b], idx[c], idx[d], False, g - 1, g + 1, 1e4)
        ff.Initialize()
        ff.Minimize(maxIts=2000)
    orden = sorted(range(m.GetNumAtoms()), key=lambda i: m.GetAtomWithIdx(i).GetAtomMapNum())
    assert all(m.GetAtomWithIdx(i).GetAtomMapNum() for i in orden), "faltan números de mapa"
    pos = m.GetConformer().GetPositions()
    return [m.GetAtomWithIdx(i).GetSymbol() for i in orden], pos[orden]


def sn2_f_ch3cl(n: int):
    """F⁻ + CH₃Cl → CH₃F + Cl⁻ (ataque por detrás, inversión de Walden). Eje del ataque = z."""
    simbolos = ["C", "F", "Cl", "H", "H", "H"]
    cuadros = []
    for s in np.linspace(0, 1, n):
        s = s * s * (3 - 2 * s)
        r_cf = 2.9 + (1.39 - 2.9) * s
        r_ccl = 1.79 + (3.1 - 1.79) * s
        ang = np.radians(108.5 + (71.5 - 108.5) * s)  # ángulo H–C–(dirección del F)
        h = [[1.09 * np.sin(ang) * np.cos(k * 2 * np.pi / 3), 1.09 * np.sin(ang) * np.sin(k * 2 * np.pi / 3), 1.09 * np.cos(ang)] for k in range(3)]
        cuadros.append(np.array([[0, 0, 0], [0, 0, r_cf], [0, 0, -r_ccl], *h]))
    return simbolos, cuadros, -1


# ---------------------------------------------------------------- cálculo
def ibos_por_cuadro(simbolos, cuadros, carga=0, base="sto-3g"):
    from pyscf import gto, lo, scf

    res = []
    dm = None
    for k, X in enumerate(cuadros):
        mol = gto.M(atom=list(zip(simbolos, map(tuple, X))), basis=base, charge=carga, unit="Angstrom", verbose=0)
        mf = scf.RHF(mol)
        mf.conv_tol = 1e-9
        mf.kernel(dm0=dm)
        dm = mf.make_rdm1()
        occ = mf.mo_coeff[:, mf.mo_occ > 0]
        iaos = lo.iao.iao(mol, occ)
        C = lo.ibo.ibo(mol, occ, locmethod="IBO", iaos=iaos, verbose=0)
        # población de cada IBO en cada átomo (cargas IAO): sirve para seguirlos y elegirlos
        S = mol.intor_symmetric("int1e_ovlp")
        iaos_orth = lo.orth.vec_lowdin(iaos, S)
        coef = iaos_orth.T @ S @ C  # IBO en la base IAO ortonormal
        etiquetas = [b[0] for b in mol.ao_labels(fmt=False)]
        # átomo de cada IAO: las IAO siguen el orden de la base mínima (minao)
        pmol = lo.iao.reference_mol(mol)
        atomo_iao = [b[0] for b in pmol.ao_labels(fmt=False)]
        pob = np.zeros((C.shape[1], mol.natm))
        for j, a in enumerate(atomo_iao):
            pob[:, a] += coef[j] ** 2
        res.append({"mol": mol, "C": C, "pob": pob, "S": S, "E": mf.e_tot})
        print(f"  cuadro {k + 1}/{len(cuadros)}: E = {mf.e_tot:.4f} Ha", flush=True)
    return res


def seguir(res):
    """Reordena los IBO de cada cuadro para que el i-ésimo sea «el mismo» orbital en todos, con signo coherente."""
    from scipy.optimize import linear_sum_assignment

    for k in range(1, len(res)):
        prev, cur = res[k - 1], res[k]
        O = prev["C"].T @ cur["S"] @ cur["C"]  # (aprox.: cuadros cercanos comparten casi la misma base)
        _, col = linear_sum_assignment(-np.abs(O))
        cur["C"] = cur["C"][:, col]
        cur["pob"] = cur["pob"][col]
        signo = np.sign(np.einsum("ij,jk,ki->i", prev["C"].T, cur["S"], cur["C"]))
        signo[signo == 0] = 1
        cur["C"] = cur["C"] * signo


def mas_cambian(res, cuantos=3):
    """IBO cuyo reparto entre átomos cambia más del primer al último cuadro."""
    cambio = np.abs(res[-1]["pob"] - res[0]["pob"]).sum(1)
    orden = np.argsort(-cambio)
    return [int(i) for i in orden[:cuantos] if cambio[i] > 0.3], cambio


def describir(pob, simbolos, i):
    v = pob[i]
    top = np.argsort(-v)[:2]
    return " + ".join(f"{simbolos[a]}{a + 1}:{v[a]:.2f}" for a in top if v[a] > 0.15)


# ---------------------------------------------------------------- dibujo (.glb animado)
COLORES = [(0xF5A000, 0x7B3FA0), (0x22B573, 0xE8437A), (0x1E9BD7, 0xD35400)]
ISO_IBO = 0.07
PUNTOS = 56
CARAS = 2500


def etiqueta(pob, simbolos, i):
    """«par libre de F» / «enlace C–Cl» según en qué átomos está el orbital."""
    v = pob[i]
    at = [a for a in np.argsort(-v) if v[a] > 0.22][:2]
    if len(at) == 1:
        return f"par libre de {simbolos[at[0]]}"
    a, b = sorted(at)
    return f"enlace {simbolos[a]}–{simbolos[b]}"


def _material(color, alfa=1.0):
    import trimesh
    from orbitales import _lineal

    r, g, b = (color >> 16) & 255, (color >> 8) & 255, color & 255
    return trimesh.visual.material.PBRMaterial(
        baseColorFactor=[_lineal(r), _lineal(g), _lineal(b), round(alfa * 255)],
        alphaMode="BLEND" if alfa < 1 else "OPAQUE", doubleSided=alfa < 1, metallicFactor=0.0, roughnessFactor=0.5)


def bolas_y_barras(simbolos, X, centro):
    """Mallas de átomos y enlaces de un cuadro. Enlace normal si d < 1,2·(r1+r2); parcial (fino) si d < 1,55·(r1+r2)."""
    import trimesh
    from smiles_a_modelo import COLOR_BARRA, COLOR_OTRO, ELEMENTOS, RADIO_OTRO

    P = X - centro
    mallas = []
    base = trimesh.creation.icosphere(subdivisions=2, radius=1.0)
    for el in sorted(set(simbolos)):
        color, radio = ELEMENTOS.get(el, (COLOR_OTRO, RADIO_OTRO))
        partes = [base.copy().apply_scale(radio).apply_translation(P[i]) for i, s in enumerate(simbolos) if s == el]
        m = trimesh.util.concatenate(partes)
        m.visual = trimesh.visual.TextureVisuals(material=_material(color))
        mallas.append((f"atomos_{el}", m))
    llenos, finos = [], []
    for i in range(len(P)):
        for j in range(i + 1, len(P)):
            d = np.linalg.norm(P[i] - P[j])
            ref = RADIO_COV.get(simbolos[i], 0.8) + RADIO_COV.get(simbolos[j], 0.8)
            if d < 1.2 * ref:
                llenos.append(trimesh.creation.cylinder(radius=0.09, segment=[P[i], P[j]], sections=10))
            elif d < 1.55 * ref:
                finos.append(trimesh.creation.cylinder(radius=0.035, segment=[P[i], P[j]], sections=8))
    for nombre, lista in (("enlaces", llenos), ("enlaces_parciales", finos)):
        if lista:
            m = trimesh.util.concatenate(lista)
            m.visual = trimesh.visual.TextureVisuals(material=_material(COLOR_BARRA))
            mallas.append((nombre, m))
    return mallas


def superficie_ibo(mol, coef, centro, colores, nombre, rot=np.eye(3)):
    import trimesh
    from pyscf.tools import cubegen
    from skimage.measure import marching_cubes
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".cube") as f:
        campo = cubegen.orbital(mol, f.name, coef, nx=PUNTOS, ny=PUNTOS, nz=PUNTOS, margin=3.5)
    caja = cubegen.Cube(mol, PUNTOS, PUNTOS, PUNTOS, margin=3.5)
    paso = np.diag(caja.box) / (PUNTOS - 1)
    out = []
    for signo, color in zip((1, -1), colores):
        datos = signo * campo
        if datos.max() <= ISO_IBO:
            continue
        v, f, n, _ = marching_cubes(datos, ISO_IBO, spacing=tuple(paso))
        # las coordenadas de la molécula (mol) no están giradas: se gira la superficie igual que los átomos
        m = trimesh.Trimesh(((v + caja.boxorig) * BOHR_A - centro) @ rot.T, f, vertex_normals=n @ rot.T)
        if len(m.faces) > CARAS:
            try:
                m = m.simplify_quadric_decimation(face_count=CARAS)
            except Exception:
                pass
        m.visual = trimesh.visual.TextureVisuals(material=_material(color, 0.6))
        out.append((f"{nombre}_{'pos' if signo > 0 else 'neg'}", m))
    return out


def glb_animado(simbolos, cuadros, res, elegidos, ruta: Path, paso_s=0.12):
    """Un nodo por cuadro; una animación de escala (STEP) muestra un cuadro a la vez: ida y vuelta, en bucle."""
    import pygltflib
    import trimesh

    centro = np.mean([X.mean(0) for X in cuadros], axis=0)
    todos = np.concatenate([X - centro for X in cuadros])
    _, _, ejes = np.linalg.svd(todos - todos.mean(0), full_matrices=False)
    if np.linalg.det(ejes) < 0:
        ejes[2] *= -1
    # filas de rot: y (vertical) = dirección de mayor extensión, x = la segunda, z = hacia la cámara
    # (en un celular en vertical hay más espacio de alto que de ancho)
    rot = np.array([ejes[1], ejes[0], -ejes[2]])
    girar = lambda P: (P - centro) @ rot.T + centro  # noqa: E731
    cuadros = [girar(X) for X in cuadros]
    # signo de cada orbital elegido: su lóbulo principal en el color «positivo» (se mantiene en todos los cuadros)
    from pyscf.tools import cubegen
    import tempfile
    for i in elegidos:
        with tempfile.NamedTemporaryFile(suffix=".cube") as f:
            campo = cubegen.orbital(res[0]["mol"], f.name, res[0]["C"][:, i], nx=30, ny=30, nz=30)
        if (campo < -ISO_IBO).sum() > (campo > ISO_IBO).sum():  # el lóbulo más grande, con el color principal
            for rr in res:
                rr["C"][:, i] *= -1
    escena = trimesh.Scene()
    n = len(cuadros)
    for k, (X, r) in enumerate(zip(cuadros, res)):
        nodo = f"cuadro_{k:02d}"
        escena.graph.update(frame_from=escena.graph.base_frame, frame_to=nodo, matrix=np.eye(4))
        partes = bolas_y_barras(simbolos, X, centro)
        for j, i in enumerate(elegidos):
            partes += superficie_ibo(r["mol"], r["C"][:, i], centro, COLORES[j % len(COLORES)], f"ibo{j}", rot)
        for nombre, m in partes:
            escena.add_geometry(m, node_name=f"{nodo}_{nombre}", geom_name=f"{nodo}_{nombre}", parent_node_name=nodo)
    # marco invisible del tamaño de TODOS los cuadros: así el visor encuadra la reacción completa
    lo_, hi_ = escena.bounds
    marco = trimesh.util.concatenate([trimesh.creation.box(extents=[0.01] * 3).apply_translation(p) for p in (lo_, hi_)])
    marco.visual = trimesh.visual.TextureVisuals(material=_material(0xFFFFFF, 0.0))
    escena.add_geometry(marco, node_name="marco", geom_name="marco")
    tmp = ruta.with_suffix(".tmp.glb")
    tmp.write_bytes(escena.export(file_type="glb", include_normals=True))

    g = pygltflib.GLTF2().load(str(tmp))
    idx = {nd.name: i for i, nd in enumerate(g.nodes)}
    secuencia = list(range(n)) + list(range(n - 2, 0, -1))  # ida y vuelta
    tiempos = np.arange(len(secuencia) + 1, dtype=np.float32) * paso_s
    blob = bytearray(g.binary_blob())

    def agregar(arr: np.ndarray, tipo, minmax=False):
        while len(blob) % 4:
            blob.append(0)
        off = len(blob)
        blob.extend(arr.tobytes())
        g.bufferViews.append(pygltflib.BufferView(buffer=0, byteOffset=off, byteLength=arr.nbytes))
        acc = pygltflib.Accessor(bufferView=len(g.bufferViews) - 1, componentType=pygltflib.FLOAT, count=len(arr), type=tipo)
        if minmax:
            acc.min, acc.max = [float(arr.min())], [float(arr.max())]
        g.accessors.append(acc)
        return len(g.accessors) - 1

    a_t = agregar(tiempos, pygltflib.SCALAR, minmax=True)
    anim = pygltflib.Animation(name="reaccion", samplers=[], channels=[])
    for k in range(n):
        visible = np.array([[1, 1, 1] if (secuencia + [secuencia[0]])[m] == k else [0, 0, 0] for m in range(len(tiempos))], dtype=np.float32)
        a_s = agregar(visible, pygltflib.VEC3)
        anim.samplers.append(pygltflib.AnimationSampler(input=a_t, output=a_s, interpolation="STEP"))
        anim.channels.append(pygltflib.AnimationChannel(sampler=len(anim.samplers) - 1,
                                                        target=pygltflib.AnimationChannelTarget(node=idx[f"cuadro_{k:02d}"], path="scale")))
        g.nodes[idx[f"cuadro_{k:02d}"]].scale = [1, 1, 1] if k == 0 else [0, 0, 0]
    g.animations = [anim]
    g.buffers[0].byteLength = len(blob)
    g.set_binary_blob(bytes(blob))
    g.save_binary(str(tmp))
    return tmp, len(secuencia) * paso_s


def construir(nombre, simbolos, cuadros, carga, titulo, carpeta: Path):
    import subprocess
    import time

    t = time.time()
    res = ibos_por_cuadro(simbolos, cuadros, carga)
    seguir(res)
    elegidos, cambio = mas_cambian(res)
    ruta = carpeta / f"reaccion-{nombre}.glb"  # junto a reaccion.html (web/ra/ se publica sin subcarpetas)
    tmp, dur = glb_animado(simbolos, cuadros, res, elegidos, ruta)
    subprocess.run(["gltf-transform", "draco", str(tmp), str(ruta)], check=True, capture_output=True)
    kb_sin = tmp.stat().st_size // 1024
    tmp.unlink()
    datos = {
        "id": nombre, "titulo": titulo, "archivo": ruta.name, "kb": ruta.stat().st_size // 1024, "duracion": round(dur, 2),
        "cuadros": len(cuadros), "metodo": "HF/STO-3G // trayectoria interpolada",
        "orbitales": [{"color": "#%06X" % COLORES[j % len(COLORES)][0],
                       "inicio": etiqueta(res[0]["pob"], simbolos, i), "fin": etiqueta(res[-1]["pob"], simbolos, i)}
                      for j, i in enumerate(elegidos)],
    }
    print(f"{nombre}: {time.time() - t:.0f} s · {kb_sin} kB → {datos['kb']} kB con Draco · "
          + "; ".join(f"{o['inicio']} → {o['fin']}" for o in datos["orbitales"]))
    return datos


if __name__ == "__main__":
    carpeta = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    carpeta.mkdir(parents=True, exist_ok=True)
    salida = []
    simb, cuadros, carga = sn2_f_ch3cl(24)
    salida.append(construir("sn2", simb, cuadros, carga, "Sustitución SN2: F⁻ + CH₃Cl", carpeta))
    sa, A = geometria_desde_smiles_mapeado("[C:1]([H:4])([H:5])([H:6])[C:2](=[O:3])[H:7]", diedros=[(4, 1, 2, 3, 0)])
    sb, B = geometria_desde_smiles_mapeado("[C:1]([H:5])([H:6])=[C:2]([O:3][H:4])[H:7]", diedros=[(4, 3, 2, 1, 0)])
    salida.append(construir("ceto_enol", sa, interpolar(A, B, 24), 0, "Tautomería cetona–enol", carpeta))
    (carpeta / "reacciones.json").write_text(json.dumps(salida, ensure_ascii=False, indent=1), encoding="utf-8")

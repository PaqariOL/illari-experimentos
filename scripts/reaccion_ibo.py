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


class ErrorReaccion(Exception):
    """Mensaje para el docente (aviso en la publicación)."""


def _mol_mapeada(smiles: str):
    """SMILES con mapa en todos los átomos pesados; los H pueden ir explícitos con mapa ([H:7]) o implícitos."""
    from rdkit import Chem

    p = Chem.SmilesParserParams()
    p.removeHs = False
    m = Chem.MolFromSmiles(smiles.strip(), p)
    if m is None:
        raise ErrorReaccion(f"SMILES no válido: {smiles}")
    return m


def _completar_h(r, p):
    """Agrega los H implícitos con números de mapa nuevos, iguales en reactivo y producto si el átomo pesado
    conserva su número de H (los H que migran deben ir explícitos y mapeados)."""
    from rdkit import Chem

    r, p = Chem.AddHs(r), Chem.AddHs(p)
    usados = {a.GetAtomMapNum() for m in (r, p) for a in m.GetAtoms() if a.GetAtomMapNum()}
    sig = max(usados or {0}) + 1
    # H sin mapa en el reactivo: se numeran por átomo pesado
    for m_r, m_p in ((r, p),):
        for a in m_r.GetAtoms():
            if a.GetAtomMapNum():
                continue
            pesado = a.GetNeighbors()[0].GetAtomMapNum()
            # el H equivalente del producto: un H sin mapa del mismo átomo pesado
            cand = [b for b in m_p.GetAtoms() if b.GetSymbol() == "H" and not b.GetAtomMapNum()
                    and b.GetNeighbors() and b.GetNeighbors()[0].GetAtomMapNum() == pesado]
            if not cand:
                raise ErrorReaccion("hay un H implícito que cambia de átomo: escríbelo explícito con su mapa, por ejemplo [H:9]")
            a.SetAtomMapNum(sig)
            cand[0].SetAtomMapNum(sig)
            sig += 1
    if any(not b.GetAtomMapNum() for b in p.GetAtoms()):
        raise ErrorReaccion("el reactivo y el producto no tienen los mismos átomos (revisa los números de mapa y los H)")
    return r, p


def _rot_entre(u, v):
    """Matriz de rotación que lleva la dirección u a la dirección v."""
    u, v = u / np.linalg.norm(u), v / np.linalg.norm(v)
    c = float(u @ v)
    if c > 0.9999:
        return np.eye(3)
    if c < -0.9999:
        e = np.array([1.0, 0, 0]) if abs(u[0]) < 0.9 else np.array([0, 1.0, 0])
        w = np.cross(u, e); w /= np.linalg.norm(w)
        return 2 * np.outer(w, w) - np.eye(3)
    w = np.cross(u, v); s_ = np.linalg.norm(w); w /= s_
    K = np.array([[0, -w[2], w[1]], [w[2], 0, -w[0]], [-w[1], w[0], 0]])
    return np.eye(3) + s_ * K + (1 - c) * K @ K


def _hacia_afuera(X, i, vecinos, lejos=None):
    """Dirección por la que el átomo i «ofrece» un enlace: opuesta al enlace que se rompe (ataque por detrás),
    o perpendicular a sus vecinos si es plano, o contraria a ellos."""
    if lejos is not None:
        d = X[i] - X[lejos]
    elif len(vecinos) >= 2:
        V = X[vecinos] - X[i]
        d = -V.sum(0)
        if np.linalg.norm(d) < 0.3 * np.linalg.norm(V, axis=1).mean():  # vecinos en un plano (sp2): perpendicular
            d = np.cross(V[0], V[1])
            if np.linalg.norm(d) < 1e-6:  # vecinos en línea (CO₂, alquinos): cualquier perpendicular
                e = np.eye(3)[np.argmin(np.abs(V[0]))]
                d = np.cross(V[0], e)
    elif len(vecinos) == 1:
        d = X[i] - X[vecinos[0]]
    else:
        d = np.array([0, 0, 1.0])
    return d / np.linalg.norm(d)


def _conformeros(m, cambian: list[tuple[int, int]], n: int, semilla: int, rompen_aqui=()):
    """
    Conformaciones 3D; los pares en `cambian` (enlaces que se forman o rompen) quedan a ~2,8 Å.
    Si la molécula tiene varios fragmentos (p. ej. F⁻ + CH₃Cl), cada uno se arma por separado y luego se
    acercan por los átomos que se van a unir. `rompen_aqui`: enlaces de esta misma molécula que se rompen
    (para atacar por el lado opuesto, como en una SN2).
    """
    from rdkit import Chem
    from rdkit import DistanceGeometry
    from rdkit.Chem import AllChem, rdDistGeom

    frags = Chem.GetMolFrags(m, asMols=False, sanitizeFrags=False)
    if len(frags) == 1:
        params = AllChem.ETKDGv3()
        params.randomSeed = semilla
        params.useRandomCoords = True
        if cambian:
            bm = rdDistGeom.GetMoleculeBoundsMatrix(m)
            for i, j in cambian:
                a, b = min(i, j), max(i, j)
                bm[a][b], bm[b][a] = 3.0, 2.6  # superior en [menor][mayor], inferior en [mayor][menor]
            DistanceGeometry.DoTriangleSmoothing(bm)
            params.SetBoundsMat(bm)
            params.useExpTorsionAnglePrefs = False
            params.useBasicKnowledge = True
        ids = list(AllChem.EmbedMultipleConfs(m, numConfs=n, params=params))
        if not ids:
            raise ErrorReaccion("RDKit no pudo armar la geometría 3D")
        return [m.GetConformer(c).GetPositions() for c in ids]

    # varios fragmentos: se arman por separado y se acercan
    piezas = Chem.GetMolFrags(m, asMols=True, sanitizeFrags=True, frags=None)
    indices = Chem.GetMolFrags(m, asMols=False)
    if len(piezas) > 2:
        raise ErrorReaccion("por ahora se admiten como máximo dos fragmentos (dos reactivos o dos productos)")
    confs_piezas = []
    unidos = lambda i, j: m.GetBondBetweenAtoms(int(i), int(j)) is not None  # noqa: E731
    for k, pz in enumerate(piezas):
        if pz.GetNumAtoms() == 1:
            confs_piezas.append([np.zeros((1, 3))] * n)
            continue
        prm = AllChem.ETKDGv3()
        prm.randomSeed = semilla + 17 * k
        # dos átomos de esta pieza que se unen a dos átomos vecinos de la otra (p. ej. los extremos del dieno en
        # una Diels–Alder) deben quedar cerca entre sí: así el dieno se arma en s-cis
        local = {g: l for l, g in enumerate(indices[k])}
        mios = [(a_, b_) for a_, b_ in cambian if a_ in local or b_ in local]
        mios = [(a_, b_) if a_ in local else (b_, a_) for a_, b_ in mios]
        restr = [(local[a1], local[a2]) for x, (a1, b1) in enumerate(mios) for (a2, b2) in mios[x + 1:] if unidos(b1, b2)]
        if restr:
            bm = rdDistGeom.GetMoleculeBoundsMatrix(pz)
            for i_, j_ in restr:
                lo_, hi_ = min(i_, j_), max(i_, j_)
                bm[lo_][hi_], bm[hi_][lo_] = 3.3, 2.4
            DistanceGeometry.DoTriangleSmoothing(bm)
            prm.SetBoundsMat(bm)
            prm.useRandomCoords = True
            prm.useExpTorsionAnglePrefs = False
        ids = list(AllChem.EmbedMultipleConfs(pz, numConfs=n, params=prm))
        if not ids:
            raise ErrorReaccion("RDKit no pudo armar la geometría 3D de un fragmento")
        if not restr:  # (con restricciones no se optimiza: el campo de fuerza las desharía)
            try:
                AllChem.MMFFOptimizeMoleculeConfs(pz)
            except Exception:
                pass
        confs_piezas.append([pz.GetConformer(c).GetPositions() for c in ids])
    pares = [(i, j) if i in indices[0] else (j, i) for i, j in cambian]  # (átomo del fragmento 0, átomo del 1)
    if not pares:
        raise ErrorReaccion("los dos fragmentos no se unen ni se separan en la reacción")
    vec = lambda i: [b.GetIdx() for b in m.GetAtomWithIdx(i).GetNeighbors()]  # noqa: E731
    roto = {i: j for a, b in rompen_aqui for i, j in ((a, b), (b, a))}
    salida = []
    for c in range(n):
        X = np.zeros((m.GetNumAtoms(), 3))
        A = confs_piezas[0][c % len(confs_piezas[0])]
        B = confs_piezas[1][(c * 7 + 3) % len(confs_piezas[1])]
        X[list(indices[0])] = A
        Y = np.zeros_like(X)
        Y[list(indices[1])] = B
        # puntos objetivo: cada átomo del fragmento 1 a 2,8 Å de su pareja, por el lado libre de la pareja
        obj = [X[i] + 2.8 * _hacia_afuera(X, i, vec(i), roto.get(i)) for i, _ in pares]
        js = [j for _, j in pares]
        if len(pares) == 1:
            j = js[0]
            dir_frag = _hacia_afuera(Y, j, vec(j), roto.get(j))  # lado libre del átomo j
            R = _rot_entre(dir_frag, X[pares[0][0]] - obj[0])  # el lado libre de j mira hacia su pareja
            Yj = Y[j].copy()
            for k in indices[1]:
                Y[k] = (R @ (Y[k] - Yj)) + obj[0]
        else:
            P = np.array([Y[j] for j in js]); Q = np.array(obj)
            pc, qc = P.mean(0), Q.mean(0)
            U, _, Vt = np.linalg.svd((P - pc).T @ (Q - qc))
            d = np.sign(np.linalg.det(Vt.T @ U.T))
            R = Vt.T @ np.diag([1, 1, d]) @ U.T
            for k in indices[1]:
                Y[k] = R @ (Y[k] - pc) + qc
        X[list(indices[1])] = Y[list(indices[1])]
        salida.append(X)
    return salida


def geometrias_desde_smiles(reactivo: str, producto: str, n_conf: int = 24, semilla: int = 11):
    """
    Reactivo y producto (SMILES con números de mapa) → (símbolos, geometría del reactivo, del producto) en el mismo
    orden de átomos. Los enlaces que se forman quedan a ~2,8 Å en el reactivo y los que se rompen, a ~2,8 Å en el
    producto. De todas las conformaciones se elige el par que menos se mueve y que no choca a mitad de camino.
    """
    from rdkit import Chem

    r0, p0 = _mol_mapeada(reactivo), _mol_mapeada(producto)
    explicitos = {a.GetAtomMapNum() for a in r0.GetAtoms() if a.GetAtomMapNum()}
    r, p = _completar_h(r0, p0)
    mapa_r = {a.GetAtomMapNum(): a.GetIdx() for a in r.GetAtoms()}
    mapa_p = {a.GetAtomMapNum(): a.GetIdx() for a in p.GetAtoms()}
    if set(mapa_r) != set(mapa_p) or len(mapa_r) != r.GetNumAtoms():
        raise ErrorReaccion("los números de mapa deben ser únicos y los mismos en reactivo y producto")
    orden = sorted(mapa_r)
    simb_r = [r.GetAtomWithIdx(mapa_r[k]).GetSymbol() for k in orden]
    if simb_r != [p.GetAtomWithIdx(mapa_p[k]).GetSymbol() for k in orden]:
        raise ErrorReaccion("un mismo número de mapa tiene elementos distintos en reactivo y producto")
    enl = lambda m, mapa: {tuple(sorted((m.GetAtomWithIdx(b.GetBeginAtomIdx()).GetAtomMapNum(),  # noqa: E731
                                         m.GetAtomWithIdx(b.GetEndAtomIdx()).GetAtomMapNum()))) for b in m.GetBonds()}
    er, ep = enl(r, mapa_r), enl(p, mapa_p)
    forman, rompen = ep - er, er - ep
    cr = _conformeros(r, [(mapa_r[a], mapa_r[b]) for a, b in forman], n_conf, semilla,
                      rompen_aqui=[(mapa_r[a], mapa_r[b]) for a, b in rompen])
    cp = _conformeros(p, [(mapa_p[a], mapa_p[b]) for a, b in rompen], n_conf, semilla + 1,
                      rompen_aqui=[(mapa_p[a], mapa_p[b]) for a, b in forman])
    ir = [mapa_r[k] for k in orden]
    ip = [mapa_p[k] for k in orden]
    pesados = [i for i, s_ in enumerate(simb_r) if s_ != "H"]
    # H agregados automáticamente sobre un mismo átomo: son intercambiables (se emparejan por cercanía)
    grupos = {}
    for k in orden:
        if k in explicitos:
            continue
        a = r.GetAtomWithIdx(mapa_r[k])
        grupos.setdefault(a.GetNeighbors()[0].GetAtomMapNum(), []).append(orden.index(k))
    grupos = [g for g in grupos.values() if len(g) > 1]

    def emparejar_h(A, B):
        from scipy.optimize import linear_sum_assignment
        B = B.copy()
        for g in grupos:
            Dg = np.linalg.norm(A[g][:, None] - B[g][None], axis=2)
            _, col = linear_sum_assignment(Dg)
            B[g] = B[[g[c] for c in col]]
        return B
    mejor, mejor_puntaje = None, np.inf
    for A in cr:
        A = A[ir]
        for B in cp:
            B = kabsch(A, B[ip])
            if grupos:
                B = kabsch(A, emparejar_h(A, B))
            rmsd = np.sqrt(((A - B) ** 2).sum(1).mean())
            # distancia mínima entre átomos no enlazados a mitad de camino (evita trayectorias que chocan)
            M = (A + B) / 2
            D = np.linalg.norm(M[:, None] - M[None], axis=2) + np.eye(len(M)) * 9
            for a, b in er | ep:
                i, j = orden.index(a), orden.index(b)
                D[i, j] = D[j, i] = 9
            choque = max(0.0, 1.6 - D[np.ix_(pesados, pesados)].min()) + max(0.0, 0.9 - D.min())
            puntaje = rmsd + 6 * choque
            if puntaje < mejor_puntaje:
                mejor, mejor_puntaje = (A, B), puntaje
    carga = Chem.GetFormalCharge(r)
    return simb_r, mejor[0], mejor[1], carga


def leer_xyz(ruta: Path):
    """Archivo .xyz con uno o más cuadros (la trayectoria). Devuelve (símbolos, [coordenadas])."""
    lineas = ruta.read_text(encoding="utf-8", errors="replace").splitlines()
    cuadros, simbolos, i = [], None, 0
    while i < len(lineas):
        if not lineas[i].strip():
            i += 1
            continue
        n = int(lineas[i].split()[0])
        bloque = lineas[i + 2:i + 2 + n]
        s = [l.split()[0].capitalize() for l in bloque]
        X = np.array([[float(v) for v in l.split()[1:4]] for l in bloque])
        if simbolos is None:
            simbolos = s
        elif s != simbolos:
            raise ErrorReaccion("los cuadros del .xyz no tienen los mismos átomos en el mismo orden")
        cuadros.append(X)
        i += 2 + n
    if not cuadros:
        raise ErrorReaccion("el .xyz está vacío")
    return simbolos, cuadros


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
COLORES = [(0xF5A000, 0x7B3FA0), (0x22B573, 0xE8437A), (0x1E9BD7, 0x8D6E63)]
ISO_IBO = 0.07
PUNTOS = 56
CARAS = 2500


def etiqueta(pob, simbolos, i):
    """«par libre de F» / «enlace C–Cl» / «enlace C=C» (si hay 2 orbitales entre esos átomos) / «enlace C≡C»."""
    at = tuple(sorted([a for a in np.argsort(-pob[i]) if pob[i][a] > 0.22][:2]))
    if len(at) == 1:
        return f"par libre de {simbolos[at[0]]}"
    if len(at) == 0:
        return "orbital deslocalizado"
    iguales = sum(1 for k in range(len(pob)) if tuple(sorted([a for a in np.argsort(-pob[k]) if pob[k][a] > 0.22][:2])) == at)
    sep = {1: "–", 2: "=", 3: "≡"}.get(iguales, "–")
    return f"enlace {simbolos[at[0]]}{sep}{simbolos[at[1]]}"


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
    base = trimesh.creation.icosphere(subdivisions=1, radius=1.0)  # liviana: se repite en cada cuadro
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
    if elegidos:  # (sin orbitales —versión «solo átomos»— no hace falta PySCF)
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
    # átomos del primer cuadro (coordenadas del .glb) y radio de toda la reacción: para «Con tus manos»
    P0 = cuadros[0] - centro
    m0 = P0.mean(0)
    radio = max(float(np.linalg.norm(X - centro - m0, axis=1).max()) for X in cuadros) + 0.6
    extra = {"atomos": [{"el": el, "x": round(float(p[0]), 3), "y": round(float(p[1]), 3), "z": round(float(p[2]), 3)}
                        for el, p in zip(simbolos, P0)], "radio": round(radio, 2)}
    return tmp, len(secuencia) * paso_s, extra


def _etiquetas(res, simbolos, i, color):
    """Inicio y fin del orbital. Si se leen igual (p. ej. «enlace H–O → enlace H–O» en una transferencia de
    protón), se numeran los átomos para que se vea que cambió de lugar."""
    ini, fin = etiqueta(res[0]["pob"], simbolos, i), etiqueta(res[-1]["pob"], simbolos, i)
    if ini == fin:
        def numerada(pob):
            at = sorted([a for a in np.argsort(-pob[i]) if pob[i][a] > 0.22][:2])
            return " y ".join(f"{simbolos[a]}{a + 1}" for a in at)
        ini, fin = f"{ini} ({numerada(res[0]['pob'])})", f"{fin} ({numerada(res[-1]['pob'])})"
    return {"color": "#%06X" % color, "inicio": ini, "fin": fin}


def _comprimir(tmp: Path, ruta: Path):
    """Draco con gltf-transform; si no está, se publica sin comprimir."""
    import subprocess
    try:
        subprocess.run(["gltf-transform", "draco", str(tmp), str(ruta)], check=True, capture_output=True)
        tmp.unlink()
    except Exception:  # noqa: BLE001
        tmp.replace(ruta)


def construir(nombre, simbolos, cuadros, carga, titulo, carpeta: Path, archivo: str | None = None) -> dict:
    """Calcula los IBO de la trayectoria y escribe el .glb animado (comprimido con Draco). Devuelve los datos para el catálogo."""
    import subprocess
    import time

    if len(simbolos) > MAX_ATOMOS:
        raise ErrorReaccion(f"tiene {len(simbolos)} átomos; el máximo para una reacción es {MAX_ATOMOS}")
    if any(el not in RADIO_COV for el in simbolos):
        raise ErrorReaccion("por ahora solo elementos H, C, N, O, F, P, S, Cl")
    electrones = sum({"H": 1, "C": 6, "N": 7, "O": 8, "F": 9, "P": 15, "S": 16, "Cl": 17}[el] for el in simbolos) - carga
    if electrones % 2:
        raise ErrorReaccion("tiene un número impar de electrones (radical): revisa la carga")
    t = time.time()
    res = ibos_por_cuadro(simbolos, cuadros, carga)
    seguir(res)
    elegidos, cambio = mas_cambian(res)
    if not elegidos:
        raise ErrorReaccion("ningún orbital cambia de lugar: revisa que reactivo y producto sean distintos")
    archivo = archivo or f"reaccion-{nombre}.glb"
    ruta = carpeta / archivo
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp, dur, extra = glb_animado(simbolos, cuadros, res, elegidos, ruta)
    _comprimir(tmp, ruta)
    # la misma reacción SIN orbitales (solo átomos y enlaces), con el mismo encuadre y la misma animación:
    # para ver primero qué átomos se mueven y luego cómo cambian los enlaces
    ruta_atomos = ruta.with_name(ruta.stem + "-atomos.glb")
    tmp2, _, _ = glb_animado(simbolos, cuadros, [{}] * len(cuadros), [], ruta_atomos)
    _comprimir(tmp2, ruta_atomos)
    datos = {
        "id": nombre, "titulo": titulo, "archivo": archivo, "kb": max(1, ruta.stat().st_size // 1024), "duracion": round(dur, 2),
        "archivo_atomos": str(Path(archivo).with_name(Path(archivo).stem + "-atomos.glb")),
        "cuadros": len(cuadros), "metodo": "HF/STO-3G // trayectoria interpolada",
        "orbitales": [_etiquetas(res, simbolos, i, COLORES[j % len(COLORES)][0]) for j, i in enumerate(elegidos)],
        **extra,
    }
    print(f"  · reacción {titulo}: {time.time() - t:.0f} s, {datos['kb']} kB · "
          + "; ".join(f"{o['inicio']} → {o['fin']}" for o in datos["orbitales"]))
    return datos


MAX_ATOMOS = 30
VERSION = "r3"  # cambia si cambia el cálculo o el dibujo (invalida la caché)
CUADROS = 24


def trayectoria(reactivo: str = "", producto: str = "", xyz: Path | None = None, cuadros: int = CUADROS):
    """(símbolos, cuadros, carga) desde dos SMILES con mapa, o desde un .xyz (si tiene 2 cuadros, se interpola)."""
    if xyz is not None:
        simbolos, lista = leer_xyz(xyz)
        if len(lista) == 1:
            raise ErrorReaccion("el .xyz tiene una sola estructura; necesita al menos reactivo y producto")
        if len(lista) == 2:
            lista = interpolar(lista[0], lista[1], cuadros)
        elif len(lista) > 40:  # trayectorias largas (IRC): se toman 40 cuadros repartidos
            idx = np.linspace(0, len(lista) - 1, 40).round().astype(int)
            lista = [lista[k] for k in idx]
        return simbolos, lista, None
    simbolos, A, B, carga = geometrias_desde_smiles(reactivo, producto)
    return simbolos, interpolar(A, B, cuadros), carga


if __name__ == "__main__":
    carpeta = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    carpeta.mkdir(parents=True, exist_ok=True)
    pruebas = [
        ("sn2", "Sustitución SN2: F⁻ + CH₃Cl", "[F-:1].[CH3:2][Cl:3]", "[F:1][CH3:2].[Cl-:3]"),
        ("ceto_enol", "Tautomería cetona–enol", "[CH2:1]([H:4])[CH:2]=[O:3]", "[CH2:1]=[CH:2][O:3][H:4]"),
        ("diels_alder", "Diels–Alder: butadieno + eteno", "[CH2:1]=[CH:2][CH:3]=[CH2:4].[CH2:5]=[CH2:6]",
         "[CH2:1]1[CH:2]=[CH:3][CH2:4][CH2:5][CH2:6]1"),
    ]
    salida = []
    for nombre, titulo, r, p in pruebas:
        simb, cuadros, carga = trayectoria(r, p)
        salida.append(construir(nombre, simb, cuadros, carga, titulo, carpeta, f"reacciones/{nombre}.glb"))
    (carpeta / "reacciones.json").write_text(json.dumps(salida, ensure_ascii=False, indent=1), encoding="utf-8")

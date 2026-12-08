"""
Biomoléculas del Protein Data Bank (RCSB PDB) → modelos 3D livianos para la app.

Para cada código PDB (hoja «Biomoléculas» de ra.xlsx) se descarga la estructura (mmCIF) del RCSB y se fabrican
hasta tres .glb con la misma posición y orientación, para cambiar de uno a otro sin que la molécula salte:

  · cintas      cartoon: hélices y láminas de las proteínas como cintas, el ADN/ARN como esqueleto con peldaños
                de colores (A, T, G, C, U); ligandos (hemo, fármacos…) en palitos e iones como esferas.
  · palitos     licorice: cada enlace como un cilindro fino coloreado por elemento (solo hasta MAX_ATOMOS_PALITOS).
  · superficie  forma exterior (densidad gaussiana + marching cubes), coloreada por cadena.

Colores: si la estructura tiene varias proteínas distintas (p. ej. hemoglobina α y β), uno por tipo de cadena;
si tiene una sola (p. ej. el dímero de la proteasa del VIH), uno por cadena.
Estructura secundaria: P-SEA (biotite) a partir de los Cα.

Uso suelto:  python biomoleculas.py 4HHB salida/   (o un archivo .cif/.pdb local en lugar del código)
"""
from __future__ import annotations

import gzip
import io
import json
import re
import time
import urllib.request
from pathlib import Path

import numpy as np

VERSION = "b1"
MAX_ATOMOS = 150_000           # átomos pesados (sin agua) que se aceptan
MAX_ATOMOS_PALITOS = 15_000    # más que esto, los palitos pesan demasiado para un celular
MAX_CARAS_SUPERFICIE = 80_000

RCSB_CIF = "https://files.rcsb.org/download/{}.cif.gz"
RCSB_ENTRADA = "https://data.rcsb.org/rest/v1/core/entry/{}"

# colores por cadena / tipo de cadena (claros, se distinguen entre sí)
PALETA = ["#4E79A7", "#F28E2B", "#59A14F", "#E15759", "#76B7B2", "#EDC948", "#B07AA1", "#FF9DA7", "#9C755F", "#86BCB6",
          "#D37295", "#A0CBE8", "#8CD17D", "#F1CE63", "#BAB0AC"]
CPK = {"C": "#A8A8A8", "N": "#3050F8", "O": "#FF2010", "S": "#F2D33A", "P": "#FF8000", "H": "#FFFFFF", "FE": "#E06633",
       "ZN": "#7D80B0", "MG": "#5FD01E", "CA": "#3DDB4A", "NA": "#AB5CF2", "K": "#8F40D4", "CL": "#1FF01F", "CU": "#C88033",
       "MN": "#9C7AC7", "CO": "#F090A0", "NI": "#50D050", "SE": "#FFA100", "BR": "#A62929", "I": "#940094", "F": "#90E050"}
BASES = {"A": "#E8433A", "DA": "#E8433A", "T": "#3B82F6", "DT": "#3B82F6", "G": "#22B573", "DG": "#22B573",
         "C": "#F5B400", "DC": "#F5B400", "U": "#7B3FA0", "DU": "#7B3FA0"}
NOMBRE_BASE = {"A": "Adenina (A)", "T": "Timina (T)", "G": "Guanina (G)", "C": "Citosina (C)", "U": "Uracilo (U)"}
# aditivos de cristalización que no aportan nada en clase
IGNORAR = {"HOH", "DOD", "WAT", "GOL", "EDO", "SO4", "PO4", "ACT", "PEG", "PGE", "PG4", "1PE", "DMS", "FMT", "MPD", "MES", "TRS",
           "EPE", "BME", "IMD", "ACY", "CIT", "NO3", "SCN", "IOD", "BR", "CL", "NA", "K", "UNX", "UNL", "P6G", "BU3", "IPA", "EOH"}


class ErrorBio(Exception):
    """Problema con una biomolécula (código inexistente, demasiado grande…): mensaje para el docente."""


def _hex(c: str) -> list[float]:
    c = c.lstrip("#")
    return [int(c[i:i + 2], 16) / 255 for i in (0, 2, 4)] + [1.0]


# ---------------------------------------------------------------- descarga
def _bajar(url: str, intentos: int = 3) -> bytes:
    error = None
    for k in range(intentos):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "IllariOpenLab/1.0"}), timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise ErrorBio("ese código no existe en el PDB") from e
            error = e
        except Exception as e:  # noqa: BLE001
            error = e
        time.sleep(2 * (k + 1))
    raise ErrorBio(f"no se pudo descargar del RCSB ({error})")


PDBE_CIF = "https://www.ebi.ac.uk/pdbe/entry-files/download/{}.cif"


def descargar(codigo: str, carpeta_cache: Path) -> Path:
    codigo = codigo.upper()
    destino = carpeta_cache / f"pdb-{codigo}.cif.gz"
    if not destino.is_file():
        carpeta_cache.mkdir(parents=True, exist_ok=True)
        try:
            datos = _bajar(RCSB_CIF.format(codigo))
        except Exception as e_rcsb:  # noqa: BLE001
            # respaldo: la misma estructura desde PDBe (EBI), el espejo europeo del PDB
            try:
                datos = gzip.compress(_bajar(PDBE_CIF.format(codigo.lower())))
            except Exception:  # noqa: BLE001
                raise e_rcsb
        destino.write_bytes(datos)
    return destino


def datos_rcsb(codigo: str) -> dict:
    """Título, método y resolución desde la API del RCSB (si falla, se usa lo que trae el mmCIF)."""
    try:
        d = json.loads(_bajar(RCSB_ENTRADA.format(codigo.upper()), intentos=2))
        info = d.get("rcsb_entry_info", {})
        res = (info.get("resolution_combined") or [None])[0]
        return {"titulo_pdb": d.get("struct", {}).get("title", ""), "metodo": (info.get("experimental_method") or ""),
                "resolucion": round(res, 2) if res else None}
    except Exception:  # noqa: BLE001
        return {}


# ---------------------------------------------------------------- lectura
def leer(ruta: Path):
    import biotite.structure as struc
    from biotite.structure.io import pdb, pdbx

    nombre = ruta.name.lower()
    if ".cif" in nombre or ".pdbx" in nombre:
        texto = gzip.open(ruta, "rt").read() if nombre.endswith(".gz") else ruta.read_text()
        f = pdbx.CIFFile.read(io.StringIO(texto))
        atomos = pdbx.get_structure(f, model=1, include_bonds=True, use_author_fields=True)
        try:
            titulo = f.block["struct"]["title"].as_item()
        except Exception:  # noqa: BLE001
            titulo = ""
    else:
        texto = gzip.open(ruta, "rt").read() if nombre.endswith(".gz") else ruta.read_text()
        f = pdb.PDBFile.read(io.StringIO(texto))
        atomos = f.get_structure(model=1, include_bonds=True)
        titulo = " ".join(l[10:].strip() for l in texto.splitlines() if l.startswith("TITLE"))
    atomos = atomos[(atomos.element != "H") & (atomos.element != "D") & ~struc.filter_solvent(atomos)]
    if atomos.bonds is None or atomos.bonds.get_bond_count() == 0:
        atomos.bonds = struc.connect_via_residue_names(atomos)
    if atomos.array_length() == 0:
        raise ErrorBio("la estructura no tiene átomos")
    if atomos.array_length() > MAX_ATOMOS:
        raise ErrorBio(f"tiene {atomos.array_length():,} átomos; el máximo es {MAX_ATOMOS:,}")
    return atomos, titulo


# ---------------------------------------------------------------- geometría
def _icosfera(sub: int = 1):
    import trimesh
    s = trimesh.creation.icosphere(subdivisions=sub, radius=1.0)
    return np.asarray(s.vertices), np.asarray(s.faces)


def esferas(centros: np.ndarray, radio: float | np.ndarray, sub: int = 1):
    v0, f0 = _icosfera(sub)
    n = len(centros)
    r = np.broadcast_to(np.asarray(radio, float), (n,))
    v = (v0[None] * r[:, None, None] + centros[:, None]).reshape(-1, 3)
    f = (f0[None] + (np.arange(n) * len(v0))[:, None, None]).reshape(-1, 3)
    return v, f


def _marcos(d: np.ndarray):
    """Dos vectores perpendiculares a cada dirección d (unitaria)."""
    a = np.where(np.abs(d[:, :1]) < 0.9, np.array([[1.0, 0, 0]]), np.array([[0, 1.0, 0]]))
    u = np.cross(d, a)
    u /= np.linalg.norm(u, axis=1, keepdims=True)
    return u, np.cross(d, u)


def cilindros(p0: np.ndarray, p1: np.ndarray, radio: float, lados: int = 8):
    """Cilindros abiertos de p0 a p1 (vectorizado)."""
    d = p1 - p0
    largo = np.linalg.norm(d, axis=1, keepdims=True)
    ok = largo[:, 0] > 1e-6
    p0, p1, d, largo = p0[ok], p1[ok], d[ok], largo[ok]
    d = d / largo
    u, w = _marcos(d)
    ang = 2 * np.pi * np.arange(lados) / lados
    anillo = (np.cos(ang)[None, :, None] * u[:, None] + np.sin(ang)[None, :, None] * w[:, None]) * radio
    v = np.concatenate([p0[:, None] + anillo, p1[:, None] + anillo], axis=1)  # n × 2L × 3
    i = np.arange(lados)
    j = (i + 1) % lados
    cara = np.stack([np.stack([i, j, i + lados], 1), np.stack([j, j + lados, i + lados], 1)], 1).reshape(-1, 3)
    n = len(p0)
    f = (cara[None] + (np.arange(n) * 2 * lados)[:, None, None]).reshape(-1, 3)
    return v.reshape(-1, 3), f


def _catmull(p: np.ndarray, pasos: int) -> np.ndarray:
    """Spline de Catmull-Rom que pasa por los puntos p (n×k), con «pasos» muestras por tramo."""
    if len(p) < 2:
        return p.copy()
    q = np.vstack([2 * p[0] - p[1], p, 2 * p[-1] - p[-2]])
    t = np.linspace(0, 1, pasos, endpoint=False)[:, None]
    t2, t3 = t * t, t * t * t
    out = []
    for k in range(1, len(q) - 2):
        a, b, c, d = q[k - 1], q[k], q[k + 1], q[k + 2]
        out.append(0.5 * ((2 * b) + (-a + c) * t + (2 * a - 5 * b + 4 * c - d) * t2 + (-a + 3 * b - 3 * c + d) * t3))
    out.append(p[-1:])
    return np.vstack(out)


def tubo(camino: np.ndarray, normales: np.ndarray, ancho: np.ndarray, grosor: np.ndarray, lados: int = 10):
    """Tubo de sección elíptica a lo largo de «camino»: ancho en la dirección de la normal, grosor en la otra."""
    n = len(camino)
    t = np.gradient(camino, axis=0)
    t /= np.linalg.norm(t, axis=1, keepdims=True) + 1e-9
    nn = normales - (normales * t).sum(1, keepdims=True) * t
    nn /= np.linalg.norm(nn, axis=1, keepdims=True) + 1e-9
    b = np.cross(t, nn)
    ang = 2 * np.pi * np.arange(lados) / lados
    c, s = np.cos(ang), np.sin(ang)
    v = camino[:, None] + nn[:, None] * (ancho[:, None, None] / 2 * c[None, :, None]) + b[:, None] * (grosor[:, None, None] / 2 * s[None, :, None])
    i = np.arange(lados)
    j = (i + 1) % lados
    caras = []
    for k in range(n - 1):
        a0, a1 = k * lados, (k + 1) * lados
        caras.append(np.stack([a0 + i, a0 + j, a1 + i], 1))
        caras.append(np.stack([a0 + j, a1 + j, a1 + i], 1))
    # tapas
    centro0, centro1 = n * lados, n * lados + 1
    v = np.vstack([v.reshape(-1, 3), camino[0], camino[-1]])
    caras.append(np.stack([np.full(lados, centro0), j, i], 1))
    caras.append(np.stack([np.full(lados, centro1), (n - 1) * lados + i, (n - 1) * lados + j], 1))
    return v, np.vstack(caras)


class Malla:
    """Junta geometría por color (una malla por color = pocos materiales)."""

    def __init__(self):
        self.partes: dict[str, list] = {}

    def agregar(self, color: str, v: np.ndarray, f: np.ndarray):
        if len(f):
            self.partes.setdefault(color, []).append((v, f))

    def escena(self, rotar: np.ndarray, centro: np.ndarray, rugosidad: float = 0.55):
        import trimesh
        esc = trimesh.Scene()
        for k, (color, partes) in enumerate(self.partes.items()):
            vs, fs, base = [], [], 0
            for v, f in partes:
                vs.append(v)
                fs.append(f + base)
                base += len(v)
            v = (np.vstack(vs) - centro) @ rotar.T
            m = trimesh.Trimesh(v, np.vstack(fs), process=False)
            m.visual = trimesh.visual.TextureVisuals(material=trimesh.visual.material.PBRMaterial(
                baseColorFactor=_hex(color), metallicFactor=0.0, roughnessFactor=rugosidad))
            esc.add_geometry(m, node_name=f"parte_{k}")
        return esc


# ---------------------------------------------------------------- análisis
def _cadenas_y_colores(atomos):
    """Color por tipo de cadena (secuencia) si hay varios tipos; si no, por cadena. Devuelve {cadena: color} y leyenda."""
    import biotite.structure as struc
    poli = atomos[struc.filter_amino_acids(atomos) | struc.filter_nucleotides(atomos)]
    cadenas = list(dict.fromkeys(poli.chain_id.tolist()))
    secuencias = {}
    for c in cadenas:
        r = poli[poli.chain_id == c]
        secuencias[c] = tuple(r.res_name[struc.get_residue_starts(r)].tolist())
    tipos = list(dict.fromkeys(secuencias.values()))
    por_tipo = len(tipos) > 1
    colores, leyenda = {}, []
    for c in cadenas:
        k = tipos.index(secuencias[c]) if por_tipo else cadenas.index(c)
        colores[c] = PALETA[k % len(PALETA)]
    if por_tipo:
        for k, t in enumerate(tipos):
            cs = [c for c in cadenas if secuencias[c] == t]
            es_acido = all(x in BASES or x in ("A", "C", "G", "U", "T") for x in t[:3])
            leyenda.append({"color": PALETA[k % len(PALETA)], "texto": f"{'Hebra' if es_acido else 'Cadena'}{'s' if len(cs) > 1 else ''} {', '.join(cs)} ({len(t)} {'nucleótidos' if es_acido else 'aminoácidos'})"})
    else:
        for c in cadenas[:8]:
            leyenda.append({"color": colores[c], "texto": f"Cadena {c}"})
    return colores, leyenda


def _ligandos(atomos):
    """Grupos que no son proteína, ADN/ARN ni agua (hemo, fármacos, azúcares, iones…), sin aditivos de cristalización."""
    import biotite.structure as struc
    otros = ~(struc.filter_amino_acids(atomos) | struc.filter_nucleotides(atomos)) & atomos.hetero
    nombres = sorted({r for r in atomos.res_name[otros].tolist() if r not in IGNORAR})
    mascara = otros & np.isin(atomos.res_name, nombres)
    return mascara, nombres


def _palitos(m: Malla, atomos, mascara: np.ndarray, radio: float, color_c: str | None = None):
    """Enlaces de los átomos marcados como cilindros partidos por la mitad (cada mitad con el color de su átomo)."""
    idx = np.nonzero(mascara)[0]
    if not len(idx):
        return
    pos = atomos.coord
    el = np.array([e.upper() for e in atomos.element])
    color = lambda e: (color_c if (color_c and e == "C") else CPK.get(e, "#E07CC0"))  # noqa: E731
    enl = atomos.bonds.as_array()[:, :2] if atomos.bonds is not None else np.zeros((0, 2), int)
    dentro = np.isin(enl[:, 0], idx) & np.isin(enl[:, 1], idx)
    enl = enl[dentro]
    for e in np.unique(el[idx]):
        c = color(e)
        a = enl[el[enl[:, 0]] == e]
        b = enl[el[enl[:, 1]] == e]
        p0 = np.vstack([pos[a[:, 0]], pos[b[:, 1]]])
        p1 = np.vstack([(pos[a[:, 0]] + pos[a[:, 1]]) / 2, (pos[b[:, 0]] + pos[b[:, 1]]) / 2])
        v, f = cilindros(p0, p1, radio, 8)
        m.agregar(c, v, f)
        sel = idx[el[idx] == e]  # átomos de este elemento
        sueltos = sel[~np.isin(sel, enl.ravel())]  # iones y átomos sin enlaces: esfera más grande
        v, f = esferas(pos[np.setdiff1d(sel, sueltos)], radio * 1.02, 0)
        m.agregar(c, v, f)
        if len(sueltos):
            v, f = esferas(pos[sueltos], 0.65 if len(sel) == len(sueltos) else radio * 2.5, 1)
            m.agregar(c, v, f)


def _cintas(m: Malla, atomos, colores: dict):
    import biotite.structure as struc
    from biotite.structure import PSeaElement

    leyenda_bases = set()
    # ---- proteínas
    prot = atomos[struc.filter_amino_acids(atomos)]
    if prot.array_length():
        inicios = struc.get_residue_starts(prot)
        sse = np.array(PSeaElement.to_symbols(struc.annotate_sse(prot)))
        ca, ox, cad, ss = [], [], [], []
        for k, s in enumerate(inicios):
            fin = inicios[k + 1] if k + 1 < len(inicios) else prot.array_length()
            r = prot[s:fin]
            a = r[r.atom_name == "CA"]
            if not a.array_length():
                continue
            o = r[r.atom_name == "O"]
            ca.append(a.coord[0])
            ox.append(o.coord[0] if o.array_length() else a.coord[0] + np.array([0, 0, 1.0]))
            cad.append(r.chain_id[0])
            ss.append(sse[k] if k < len(sse) else "c")
        ca, ox, ss = np.array(ca), np.array(ox), np.array(ss)
        # tramos continuos (misma cadena y Cα a menos de 4,3 Å)
        corte = [0] + [i for i in range(1, len(ca)) if cad[i] != cad[i - 1] or np.linalg.norm(ca[i] - ca[i - 1]) > 4.3] + [len(ca)]
        for a0, a1 in zip(corte[:-1], corte[1:]):
            if a1 - a0 < 2:
                continue
            P, O, S = ca[a0:a1].copy(), ox[a0:a1] - ca[a0:a1], ss[a0:a1]
            # láminas: se suaviza el zigzag de los Cα
            for i in range(1, len(P) - 1):
                if S[i] == "b":
                    P[i] = (ca[a0 + i - 1] + 2 * ca[a0 + i] + ca[a0 + i + 1]) / 4
            # normales (Cα→O) sin saltos de signo
            for i in range(1, len(O)):
                if np.dot(O[i], O[i - 1]) < 0:
                    O[i] = -O[i]
            pasos = 6
            camino = _catmull(P, pasos)
            N = _catmull(O, pasos)
            nres = np.minimum((np.arange(len(camino)) + pasos // 2) // pasos, len(S) - 1)
            ancho = np.full(len(camino), 0.5)
            grosor = np.full(len(camino), 0.5)
            hel, lam = S[nres] == "a", S[nres] == "b"
            ancho[hel], grosor[hel] = 1.6, 0.32
            ancho[lam], grosor[lam] = 1.8, 0.32
            # flecha al final de cada lámina
            for i in range(len(S)):
                if S[i] == "b" and (i + 1 == len(S) or S[i + 1] != "b"):
                    zona = np.nonzero(nres == i)[0]
                    if len(zona):
                        ancho[zona] = np.linspace(2.8, 0.5, len(zona))
            # transiciones suaves de ancho/grosor
            k = np.ones(5) / 5
            ancho = np.convolve(np.pad(ancho, 2, mode="edge"), k, mode="valid") if not lam.any() else ancho
            grosor = np.convolve(np.pad(grosor, 2, mode="edge"), k, mode="valid")
            v, f = tubo(camino, N, ancho, grosor, 10)
            m.agregar(colores.get(cad[a0], PALETA[0]), v, f)
    # ---- ácidos nucleicos: esqueleto (P) + peldaños de colores hacia cada base
    nuc = atomos[struc.filter_nucleotides(atomos)]
    if nuc.array_length():
        inicios = struc.get_residue_starts(nuc)
        esq, cad, peld = [], [], []
        for k, s in enumerate(inicios):
            fin = inicios[k + 1] if k + 1 < len(inicios) else nuc.array_length()
            r = nuc[s:fin]
            p = r[r.atom_name == "P"]
            c4 = r[r.atom_name == "C4'"]
            punto = p.coord[0] if p.array_length() else (c4.coord[0] if c4.array_length() else None)
            if punto is None:
                continue
            esq.append(punto)
            cad.append(r.chain_id[0])
            nom = r.res_name[0].strip()
            base = nom[-1] if nom[-1] in "ATGCU" else None
            n_fin = r[np.isin(r.atom_name, ["N1"] if base in ("C", "T", "U") else ["N1"])]  # centro de la base
            c1 = r[r.atom_name == "C1'"]
            if base and c1.array_length() and n_fin.array_length():
                anillo = r[np.isin(r.atom_name, ["N1", "C2", "N3", "C4", "C5", "C6"])]
                peld.append((c4.coord[0] if c4.array_length() else c1.coord[0], anillo.coord.mean(0) if anillo.array_length() else n_fin.coord[0], base))
        esq = np.array(esq)
        corte = [0] + [i for i in range(1, len(esq)) if cad[i] != cad[i - 1] or np.linalg.norm(esq[i] - esq[i - 1]) > 8.5] + [len(esq)]
        for a0, a1 in zip(corte[:-1], corte[1:]):
            if a1 - a0 < 2:
                continue
            camino = _catmull(esq[a0:a1], 6)
            n = np.cross(np.gradient(camino, axis=0), np.array([0, 0, 1.0])) + 1e-3
            v, f = tubo(camino, n, np.full(len(camino), 1.0), np.full(len(camino), 1.0), 10)
            m.agregar(colores.get(cad[a0], PALETA[0]), v, f)
        for desde, hasta, base in peld:
            v, f = cilindros(desde[None], hasta[None], 0.45, 10)
            m.agregar(BASES[base], v, f)
            v, f = esferas(hasta[None], 0.75, 1)
            m.agregar(BASES[base], v, f)
            leyenda_bases.add(base)
    return sorted(leyenda_bases, key="ATGCU".index)


def _superficie(m: Malla, atomos, colores: dict):
    from scipy.ndimage import gaussian_filter
    from scipy.spatial import cKDTree
    from skimage.measure import marching_cubes

    pos = atomos.coord.astype(float)
    lo, hi = pos.min(0) - 5, pos.max(0) + 5
    paso = max(1.0, float(np.max(hi - lo)) / 140)  # rejilla de hasta ~140 puntos por lado
    forma = np.ceil((hi - lo) / paso).astype(int) + 1
    rej = np.zeros(forma, np.float32)
    ijk = np.round((pos - lo) / paso).astype(int)
    np.add.at(rej, tuple(ijk.T), 1.0)
    rej = gaussian_filter(rej, sigma=1.6 / paso)
    # pico de un átomo aislado × 0,6 → la superficie queda a ~1,6 Å de los átomos exteriores
    nivel = 0.6 / ((2 * np.pi) ** 1.5 * (1.6 / paso) ** 3)
    v, f, _, _ = marching_cubes(rej, level=nivel)
    v = v * paso + lo
    try:
        import fast_simplification
        if len(f) > MAX_CARAS_SUPERFICIE:
            v, f = fast_simplification.simplify(v.astype(np.float32), f.astype(np.int32), 1 - MAX_CARAS_SUPERFICIE / len(f))
    except ImportError:
        pass
    # cada triángulo toma el color de la cadena del átomo más cercano
    arbol = cKDTree(pos)
    _, cerca = arbol.query(v[f].mean(1))
    cadena = atomos.chain_id[cerca]
    for c in np.unique(cadena):
        sel = f[cadena == c]
        usados, inv = np.unique(sel, return_inverse=True)
        m.agregar(colores.get(c, "#C8C8C8"), v[usados], inv.reshape(-1, 3))


# ---------------------------------------------------------------- construir
def _comprimir(ruta: Path) -> None:
    import shutil
    import subprocess
    exe = shutil.which("gltf-transform")
    if not exe:
        return
    tmp = ruta.with_suffix(".draco.glb")
    try:
        subprocess.run([exe, "optimize", str(ruta), str(tmp), "--compress", "draco", "--texture-compress", "false",
                        "--simplify", "false", "--join", "false", "--instance", "false", "--flatten", "false"],
                       check=True, capture_output=True, timeout=900)
        if tmp.stat().st_size < ruta.stat().st_size:
            tmp.replace(ruta)
    except Exception:  # noqa: BLE001
        pass
    finally:
        tmp.unlink(missing_ok=True)


def _orientar(pos: np.ndarray):
    """Orientación de los .glb: el eje más largo vertical (como los celulares en vertical), centrado."""
    centro = pos.mean(0)
    _, vecs = np.linalg.eigh(np.cov((pos - centro).T))
    rotar = np.array([vecs[:, 1], vecs[:, 2], vecs[:, 0]])  # x = intermedio, y = mayor, z = menor
    if np.linalg.det(rotar) < 0:
        rotar[2] *= -1
    return centro, rotar


MAX_ETIQUETAS = 9


def leer_etiquetas(texto: str) -> list[tuple[str, str]]:
    """«HEM = Grupo hemo; A:87 = Histidina» → [("HEM", "Grupo hemo"), ("A:87", "Histidina")] (también una por línea)."""
    pares = []
    for trozo in re.split(r"[;\n]+", texto or ""):
        if "=" not in trozo:
            continue
        sel, txt = trozo.split("=", 1)
        sel, txt = sel.strip(), txt.strip()
        if sel and txt:
            pares.append((sel, txt[:160]))
    return pares[:MAX_ETIQUETAS]


def ubicar_etiquetas(fuente: Path, texto: str) -> tuple[list[dict], list[str]]:
    """
    Etiquetas numeradas de la hoja «Biomoléculas» (columna «Etiquetas»): «selector = texto; …».
    Selectores: un ligando o ion por su nombre en el PDB (HEM, ZN, NAG…), un residuo por su número (87) o con su
    cadena (A:87, A:HEM), o una cadena entera («cadena B»). Devuelve [{n, texto, x, y, z}] en el sistema de los .glb.
    """
    pares = leer_etiquetas(texto)
    if not pares:
        return [], []
    atomos, _ = leer(fuente)
    pos = atomos.coord.astype(float)
    centro, rotar = _orientar(pos)
    res, avisos = [], []
    for sel, txt in pares:
        s = sel.strip()
        mascara = None
        m = re.fullmatch(r"(?i)cadena\s+(\w+)", s)
        if m:
            mascara = atomos.chain_id == m.group(1)
        else:
            cadena, _, cosa = s.rpartition(":")
            cadena = cadena.strip()
            cosa = cosa.strip()
            base = (atomos.chain_id == cadena) if cadena else np.ones(len(pos), bool)
            if re.fullmatch(r"-?\d+", cosa):
                cand = base & (atomos.res_id == int(cosa))
            else:
                cand = base & (np.char.upper(atomos.res_name.astype(str)) == cosa.upper())
            if cand.any():
                # el primero que aparece (una sola copia del ligando o del residuo)
                i0 = int(np.argmax(cand))
                mascara = cand & (atomos.chain_id == atomos.chain_id[i0]) & (atomos.res_id == atomos.res_id[i0])
        if mascara is None or not mascara.any():
            avisos.append(f"no encontré «{s}» en la estructura")
            continue
        p = (pos[mascara].mean(0) - centro) @ rotar.T
        res.append({"n": len(res) + 1, "texto": txt, "x": round(float(p[0]), 2), "y": round(float(p[1]), 2), "z": round(float(p[2]), 2)})
    return res, avisos


def construir(fuente: Path, carpeta: Path, rid: str, reps: tuple[str, ...] = ("cintas", "palitos", "superficie")) -> dict:
    """Fabrica <rid>-<rep>.glb en «carpeta» y devuelve los datos para biomoleculas.json."""
    import biotite.structure as struc

    atomos, titulo = leer(fuente)
    colores, leyenda = _cadenas_y_colores(atomos)
    lig, nombres_lig = _ligandos(atomos)
    pos = atomos.coord.astype(float)
    centro, rotar = _orientar(pos)
    carpeta.mkdir(parents=True, exist_ok=True)
    salida: dict = {"reps": {}}
    n_poli = int((struc.filter_amino_acids(atomos) | struc.filter_nucleotides(atomos)).sum())
    if n_poli == 0:
        raise ErrorBio("no tiene proteínas ni ácidos nucleicos (para moléculas pequeñas usa la hoja «Moléculas»)")
    bases = []
    for rep in reps:
        m = Malla()
        if rep == "cintas":
            bases = _cintas(m, atomos, colores)
            _palitos(m, atomos, lig, 0.24)
        elif rep == "palitos":
            if atomos.array_length() > MAX_ATOMOS_PALITOS:
                continue
            todo = np.ones(atomos.array_length(), bool)
            _palitos(m, atomos, todo, 0.2)
        elif rep == "superficie":
            _superficie(m, atomos, colores)
        if not m.partes:
            continue
        archivo = carpeta / f"{rid}-{rep}.glb"
        m.escena(rotar, centro).export(archivo)
        _comprimir(archivo)
        salida["reps"][rep] = {"archivo": archivo.name, "kb": round(archivo.stat().st_size / 1024)}
    if "cintas" not in salida["reps"]:
        raise ErrorBio("no se pudo dibujar")
    # puntos de referencia para «Con tus manos» (siguen a la molécula al girarla): hasta 60 átomos repartidos
    sel = np.linspace(0, len(pos) - 1, min(60, len(pos))).astype(int)
    p = (pos[sel] - centro) @ rotar.T
    radio = float(np.linalg.norm((pos - centro) @ rotar.T, axis=1).max()) + 2
    salida.update({
        "titulo_estructura": titulo,
        "atomos_total": int(atomos.array_length()),
        "cadenas": len(colores),
        "leyenda": leyenda + [{"color": BASES[b], "texto": NOMBRE_BASE[b]} for b in bases],
        "ligandos": [x for x in nombres_lig][:12],
        "puntos": [{"el": "C", "x": round(float(a), 2), "y": round(float(b), 2), "z": round(float(c), 2)} for a, b, c in p],
        "radio": round(radio, 1),
    })
    return salida


if __name__ == "__main__":
    import sys
    entrada, carpeta = sys.argv[1], Path(sys.argv[2] if len(sys.argv) > 2 else ".")
    t = time.time()
    fuente = Path(entrada) if Path(entrada).is_file() else descargar(entrada, carpeta)
    rid = re.sub(r"[^a-z0-9]+", "-", Path(entrada).stem.lower())
    d = construir(fuente, carpeta, rid)
    print(json.dumps({k: v for k, v in d.items() if k != "puntos"}, ensure_ascii=False, indent=1))
    print(f"{time.time() - t:.1f} s")

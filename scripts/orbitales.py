"""
orbitales.py — Orbitales moleculares para la Realidad Aumentada, calculados en la publicación (GitHub Action).

De una molécula ya armada en 3D (el .sdf que genera smiles_a_modelo.py) calcula sus orbitales con PySCF
y escribe, por cada orbital pedido, un .glb con la molécula y la superficie del orbital (±0,05 u.a.;
rojo = signo +, azul = signo −; el signo es convencional). También devuelve las energías para el diagrama.

  * Método por defecto: B3LYP/6-31G (rápido y con energías razonables para enseñar).
    También: HF, PBE, PBE0, B3LYP con bases STO-3G, 3-21G, 6-31G, 6-31G*, def2-SVP.
  * Límites: capa cerrada (sin radicales), elementos de H a Ar, hasta MAX_PESADOS átomos pesados
    y TIEMPO_MAX segundos por molécula.

Uso desde convertir_ra.py:  calcular(ruta_sdf, ruta_glb_molecula, pedidos, metodo, carpeta, prefijo)
Uso suelto (prueba):        python orbitales.py benceno.sdf benceno.glb "HOMO, LUMO" "B3LYP/6-31G"
"""
from __future__ import annotations

import re
import signal
import sys
import tempfile
from pathlib import Path

import numpy as np

HARTREE_EV = 27.211386
BOHR_A = 0.52917721
ISO = 0.05  # isosuperficie (u.a.)
PUNTOS = 64  # rejilla por lado
MAX_CARAS = 3500  # por signo (archivo liviano)
MAX_PESADOS = 30
MAX_PEDIDOS = 6
TIEMPO_MAX = 300  # segundos por molécula
METODO_DEFECTO = "B3LYP/6-31G"
FUNCIONALES = {"HF": None, "B3LYP": "b3lyp", "PBE": "pbe", "PBE0": "pbe0"}
BASES = {"STO-3G": "sto-3g", "3-21G": "3-21g", "6-31G": "6-31g", "6-31G*": "6-31g*", "DEF2-SVP": "def2-svp"}
COLOR_POS, COLOR_NEG = 0xE53935, 0x1E63D6
ALFA = 0.62
VERSION = "o4"  # cambia si cambia el cálculo o el dibujo (invalida la caché)


class ErrorOrbitales(Exception):
    """Mensaje para el docente (aparece como aviso en la publicación)."""


def leer_metodo(texto: str) -> tuple[str, str, str]:
    """«B3LYP/6-31G» → (etiqueta, funcional, base). Vacío → el de defecto."""
    t = (texto or "").strip().upper().replace(" ", "") or METODO_DEFECTO
    if "/" not in t:
        raise ErrorOrbitales(f"método '{texto}': escríbelo como FUNCIONAL/BASE, por ejemplo {METODO_DEFECTO}")
    f, b = t.split("/", 1)
    if f not in FUNCIONALES:
        raise ErrorOrbitales(f"funcional '{f}' no disponible (usa {', '.join(FUNCIONALES)})")
    if b not in BASES:
        raise ErrorOrbitales(f"base '{b}' no disponible (usa {', '.join(BASES)})")
    return f"{f}/{b}", f, BASES[b]


def leer_pedidos(texto: str) -> list[str]:
    """«HOMO, LUMO» / «HOMO-1; HOMO; LUMO+1» / «sí» → nombres normalizados (HOMO, HOMO-1, LUMO+2…)."""
    t = (texto or "").strip()
    if not t:
        return []
    if t.lower() in {"si", "sí", "x", "1", "true", "verdadero"}:
        return ["HOMO", "LUMO"]
    pedidos = []
    for parte in re.split(r"[,;\s]+", t.replace("−", "-").replace("–", "-")):
        if not parte:
            continue
        m = re.fullmatch(r"(HOMO|LUMO)(?:([+-])(\d))?", parte.upper())
        if not m:
            raise ErrorOrbitales(f"'{parte}' no es un orbital (usa HOMO, LUMO, HOMO-1, LUMO+1…)")
        nombre = m.group(1) + (f"{m.group(2)}{m.group(3)}" if m.group(3) and m.group(3) != "0" else "")
        if nombre not in pedidos:
            pedidos.append(nombre)
    if len(pedidos) > MAX_PEDIDOS:
        raise ErrorOrbitales(f"pide como máximo {MAX_PEDIDOS} orbitales por molécula")
    return pedidos


def _indice(nombre: str, homo: int) -> int:
    m = re.fullmatch(r"(HOMO|LUMO)(?:([+-])(\d))?", nombre)
    base = homo if m.group(1) == "HOMO" else homo + 1
    d = int(m.group(3) or 0) * (1 if m.group(2) == "+" else -1)
    return base + d


def _nombre(k: int, homo: int) -> str:
    if k <= homo:
        return "HOMO" if k == homo else f"HOMO-{homo - k}"
    return "LUMO" if k == homo + 1 else f"LUMO+{k - homo - 1}"


def _lineal(c: int) -> int:
    x = c / 255
    x = x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4
    return round(x * 255)


def _material(color: int):
    import trimesh

    r, g, b = (color >> 16) & 255, (color >> 8) & 255, color & 255
    return trimesh.visual.material.PBRMaterial(
        baseColorFactor=[_lineal(r), _lineal(g), _lineal(b), round(ALFA * 255)],
        alphaMode="BLEND", doubleSided=True, metallicFactor=0.0, roughnessFactor=0.45,
    )


def _superficies(mol, coef, centro_A: np.ndarray):
    """Las dos superficies (±ISO) del orbital, en Å y centradas como la molécula."""
    import trimesh
    from pyscf.tools import cubegen
    from skimage.measure import marching_cubes

    with tempfile.NamedTemporaryFile(suffix=".cube") as f:
        campo = cubegen.orbital(mol, f.name, coef, nx=PUNTOS, ny=PUNTOS, nz=PUNTOS, margin=4.0)
    caja = cubegen.Cube(mol, PUNTOS, PUNTOS, PUNTOS, margin=4.0)
    paso = np.diag(caja.box) / (PUNTOS - 1)
    mallas = []
    for signo, color in ((1, COLOR_POS), (-1, COLOR_NEG)):
        datos = signo * campo
        if datos.max() <= ISO:
            continue
        v, caras, normales, _ = marching_cubes(datos, ISO, spacing=tuple(paso))
        malla = trimesh.Trimesh((v + caja.boxorig) * BOHR_A - centro_A, caras, vertex_normals=normales, process=True)
        if len(malla.faces) > MAX_CARAS:
            try:
                malla = malla.simplify_quadric_decimation(face_count=MAX_CARAS)
            except Exception:  # sin fast-simplification: se queda con la malla completa
                pass
        malla.visual = trimesh.visual.TextureVisuals(material=_material(color))
        mallas.append((f"orbital_{'pos' if signo > 0 else 'neg'}", malla))
    return mallas


class _Reloj:
    def __init__(self, segundos: int):
        self.s = segundos

    def __enter__(self):
        if hasattr(signal, "SIGALRM"):
            def fuera(*_):
                raise ErrorOrbitales(f"el cálculo tardó más de {self.s} s (prueba una base más pequeña, como STO-3G)")
            self.prev = signal.signal(signal.SIGALRM, fuera)
            signal.alarm(self.s)

    def __exit__(self, *a):
        if hasattr(signal, "SIGALRM"):
            signal.alarm(0)
            signal.signal(signal.SIGALRM, self.prev)


def calcular(ruta_sdf: Path, ruta_glb: Path, pedidos: list[str], metodo: str, carpeta: Path, prefijo: str,
             geometria: str = "MMFF94") -> dict:
    """
    Escribe <prefijo>-orb-<orbital>.glb en `carpeta` (molécula + superficie) y devuelve los datos para el catálogo:
    {"metodo", "iso", "niveles": [{nombre, eV, ocupado}], "modelos": [{nombre, eV, archivo, kb, degenerado?}]}
    («archivo» es solo el nombre del .glb; quien llama le agrega la carpeta publicada).
    """
    import trimesh
    from pyscf import dft, gto, scf
    from rdkit import Chem, RDLogger

    RDLogger.DisableLog("rdApp.*")
    etiqueta, funcional, base = leer_metodo(metodo)
    if not pedidos:
        pedidos = ["HOMO", "LUMO"]
    rd = Chem.MolFromMolFile(str(ruta_sdf), removeHs=False, sanitize=True)
    if rd is None:
        raise ErrorOrbitales("no se pudo leer la geometría 3D")
    simbolos = [a.GetSymbol() for a in rd.GetAtoms()]
    if any(a.GetAtomicNum() > 18 for a in rd.GetAtoms()):
        raise ErrorOrbitales("por ahora solo se calculan moléculas con elementos de H a Ar (sin metales ni Br/I)")
    pesados = sum(1 for s in simbolos if s != "H")
    if pesados > MAX_PESADOS:
        raise ErrorOrbitales(f"tiene {pesados} átomos pesados; el máximo para orbitales es {MAX_PESADOS}")
    carga = Chem.GetFormalCharge(rd)
    conf = rd.GetConformer()
    pos = np.array([list(conf.GetAtomPosition(i)) for i in range(rd.GetNumAtoms())])
    centro = pos.mean(axis=0)  # el mismo centrado que smiles_a_modelo.a_glb

    mol = gto.M(atom=[(s, tuple(p)) for s, p in zip(simbolos, pos)], basis=base, charge=carga, unit="Angstrom", verbose=0)
    if mol.nelectron % 2:
        raise ErrorOrbitales("tiene un electrón desapareado (radical); por ahora solo moléculas de capa cerrada")
    with _Reloj(TIEMPO_MAX):
        mf = scf.RHF(mol) if funcional == "HF" else dft.RKS(mol, xc=FUNCIONALES[funcional])
        mf.conv_tol = 1e-8
        mf.max_cycle = 120
        mf.kernel()
        if not mf.converged:
            mf = mf.newton()
            mf.kernel()
        if not mf.converged:
            raise ErrorOrbitales("el cálculo no convergió")
        homo = mol.nelectron // 2 - 1
        e = mf.mo_energy * HARTREE_EV
        n = len(e)

        indices = []
        for p in pedidos:
            k = _indice(p, homo)
            if not 0 <= k < n:
                raise ErrorOrbitales(f"{p} no existe con esta base")
            indices.append(k)

        base_glb = trimesh.load(str(ruta_glb), force="scene")
        modelos = []
        for nombre, k in zip(pedidos, indices):
            escena = base_glb.copy()
            for geom_nombre, malla in _superficies(mol, mf.mo_coeff[:, k], centro):
                escena.add_geometry(malla, node_name=geom_nombre, geom_name=geom_nombre)
            archivo = f"{prefijo}-orb-{nombre.lower().replace('+', 'mas').replace('-', 'menos')}.glb"
            destino = carpeta / archivo
            destino.write_bytes(escena.export(file_type="glb", include_normals=True))
            degenerados = [_nombre(j, homo) for j in range(max(0, k - 3), min(n, k + 4))
                           if j != k and abs(e[j] - e[k]) < 0.02]
            modelos.append({
                "nombre": nombre, "eV": round(float(e[k]), 2), "ocupado": k <= homo, "archivo": archivo,
                "kb": max(1, round(destino.stat().st_size / 1024)),
                **({"degenerado": degenerados} if degenerados else {}),
            })

    # niveles para el diagrama: de HOMO-4 a LUMO+3 (y los pedidos, aunque estén más lejos),
    # sin los orbitales internos (1s, muy profundos), que aplastarían el dibujo
    rango = {k for k in range(max(0, homo - 4), min(n, homo + 5)) if e[homo] - 16 <= e[k] <= e[min(homo + 1, n - 1)] + 12} | set(indices)
    niveles = [{"nombre": _nombre(k, homo), "eV": round(float(e[k]), 2), "ocupado": k <= homo} for k in sorted(rango)]
    # cálculo de punto único sobre la geometría dada: se indica como «método // geometría»
    return {"metodo": f"{etiqueta} // {geometria}", "iso": ISO, "niveles": niveles, "modelos": modelos}


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    import json

    r = calcular(Path(sys.argv[1]), Path(sys.argv[2]), leer_pedidos(sys.argv[3] if len(sys.argv) > 3 else ""),
                 sys.argv[4] if len(sys.argv) > 4 else "", Path("."), Path(sys.argv[1]).stem)
    print(json.dumps(r, indent=1, ensure_ascii=False))

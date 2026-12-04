"""
smiles_a_modelo.py — De una fórmula SMILES a los dos archivos que usa la Realidad Aumentada:

  * .sdf  (V2000) para «Con tus manos»: geometría 3D calculada con RDKit (ETKDG + campo de
          fuerza MMFF94; si no hay parámetros, UFF). Los anillos aromáticos se escriben con
          enlaces simples y dobles alternados.
  * .glb  para «Ver en 3D» y para usar con marcadores: modelo de bolas y barras con los mismos
          colores y tamaños que el simulador (dobles y triples = 2 o 3 barras).

Pensado para moléculas de química (orgánicas, inorgánicas sencillas, biomoléculas pequeñas).
No sirve para cristales, polímeros largos ni redes: esos siguen con su .sdf hecho a mano.

Uso desde convertir_ra.py:  generar(smiles, nombre, ruta_sdf, ruta_glb)
Uso suelto:                 python smiles_a_modelo.py "CCO" etanol    → etanol.sdf + etanol.glb
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

# Mismos colores (CPK/Jmol) y radios de esfera (Å) que web/ra/manos.html
ELEMENTOS = {
    "H": (0xF5F5F5, 0.27), "C": (0x404040, 0.36), "N": (0x3050F8, 0.37), "O": (0xE53935, 0.39),
    "F": (0x7CD13A, 0.36), "Cl": (0x1FBF3F, 0.45), "Br": (0xA62929, 0.48), "I": (0x940094, 0.52),
    "S": (0xF2C200, 0.46), "P": (0xFF8000, 0.45), "B": (0xFFB5B5, 0.38), "Si": (0xF0C8A0, 0.47),
    "Na": (0xAB5CF2, 0.55), "Li": (0xCC80FF, 0.5), "K": (0x8F40D4, 0.6), "Mg": (0x8AFF00, 0.48),
    "Ca": (0x3DFF00, 0.52), "Al": (0xBFA6A6, 0.48), "Se": (0xFFA100, 0.47),
}
COLOR_OTRO, RADIO_OTRO = 0xFF1493, 0.45
COLOR_BARRA = 0x9E9E9E
MAX_ATOMOS = 250  # más grande ya no es cómodo en «Con tus manos»


class ErrorSmiles(Exception):
    """Mensaje para el docente (se muestra como aviso en la publicación)."""


def molecula_3d(smiles: str, nombre: str):
    """SMILES → molécula RDKit con hidrógenos y una conformación 3D optimizada."""
    from rdkit import Chem, RDLogger
    from rdkit.Chem import AllChem

    RDLogger.DisableLog("rdApp.*")
    mol = Chem.MolFromSmiles(smiles.strip())
    if mol is None:
        raise ErrorSmiles("el SMILES no es válido (revisa paréntesis, números de anillo y mayúsculas)")
    mol = Chem.AddHs(mol)
    if mol.GetNumAtoms() > MAX_ATOMOS:
        raise ErrorSmiles(f"tiene {mol.GetNumAtoms()} átomos con hidrógenos; el máximo es {MAX_ATOMOS}")

    params = AllChem.ETKDGv3()
    params.randomSeed = 20261203  # misma geometría en cada publicación
    if AllChem.EmbedMolecule(mol, params) != 0:
        params.useRandomCoords = True
        if AllChem.EmbedMolecule(mol, params) != 0:
            raise ErrorSmiles("RDKit no pudo armarla en 3D (suele pasar con metales o estructuras muy tensas)")
    try:
        if AllChem.MMFFHasAllMoleculeParams(mol):
            AllChem.MMFFOptimizeMolecule(mol, maxIters=2000)
        else:
            AllChem.UFFOptimizeMolecule(mol, maxIters=2000)
    except Exception:
        pass  # se queda con la geometría de ETKDG, que ya es razonable
    mol.SetProp("_Name", nombre)
    Chem.Kekulize(mol, clearAromaticFlags=True)  # aromáticos → simples y dobles (el simulador usa órdenes 1–3)
    return mol


def a_sdf(mol) -> str:
    from rdkit import Chem

    bloque = Chem.MolToMolBlock(mol, kekulize=True, forceV3000=False)
    lineas = bloque.splitlines()
    if len(lineas) > 1:
        lineas[1] = "  IllariOL SMILES  3D"
    return "\n".join(lineas) + "\n$$$$\n"


def _perpendicular(eje: np.ndarray, referencia: np.ndarray | None) -> np.ndarray:
    """Vector perpendicular al enlace, en el plano de un átomo vecino si lo hay (barras dobles planas)."""
    if referencia is not None:
        p = referencia - np.dot(referencia, eje) * eje
        if np.linalg.norm(p) > 1e-3:
            return p / np.linalg.norm(p)
    otro = np.array([1.0, 0, 0]) if abs(eje[0]) < 0.9 else np.array([0, 1.0, 0])
    p = np.cross(eje, otro)
    return p / np.linalg.norm(p)


def a_glb(mol, ruta: Path) -> None:
    import trimesh

    conf = mol.GetConformer()
    pos = np.array([list(conf.GetAtomPosition(i)) for i in range(mol.GetNumAtoms())])
    pos -= pos.mean(axis=0)
    simbolos = [a.GetSymbol() for a in mol.GetAtoms()]

    def material(color: int):
        # glTF guarda el color en espacio lineal: se convierte desde sRGB para que se vea igual que en el simulador
        def lineal(c: int) -> int:
            x = c / 255
            x = x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4
            return round(x * 255)
        r, g, b = (color >> 16) & 255, (color >> 8) & 255, color & 255
        return trimesh.visual.material.PBRMaterial(baseColorFactor=[lineal(r), lineal(g), lineal(b), 255], metallicFactor=0.0, roughnessFactor=0.5)

    escena = trimesh.Scene()
    # esferas: una malla por elemento (menos nodos, archivo más liviano)
    base = trimesh.creation.icosphere(subdivisions=2, radius=1.0)
    for el in sorted(set(simbolos)):
        color, radio = ELEMENTOS.get(el, (COLOR_OTRO, RADIO_OTRO))
        partes = []
        for i, s in enumerate(simbolos):
            if s == el:
                m = base.copy()
                m.apply_scale(radio)
                m.apply_translation(pos[i])
                partes.append(m)
        malla = trimesh.util.concatenate(partes)
        malla.visual = trimesh.visual.TextureVisuals(material=material(color))
        escena.add_geometry(malla, node_name=f"atomos_{el}", geom_name=f"atomos_{el}")

    # barras: 1, 2 o 3 cilindros según el orden de enlace
    barras = []
    for enlace in mol.GetBonds():
        i, j = enlace.GetBeginAtomIdx(), enlace.GetEndAtomIdx()
        orden = int(round(enlace.GetBondTypeAsDouble())) or 1
        a, b = pos[i], pos[j]
        eje = (b - a) / np.linalg.norm(b - a)
        vecino = next((n.GetIdx() for n in mol.GetAtomWithIdx(i).GetNeighbors() if n.GetIdx() != j), None)
        if vecino is None:
            vecino = next((n.GetIdx() for n in mol.GetAtomWithIdx(j).GetNeighbors() if n.GetIdx() != i), None)
        perp = _perpendicular(eje, None if vecino is None else pos[vecino] - a)
        grosor = {1: 0.10, 2: 0.065, 3: 0.05}.get(orden, 0.10)
        separacion = {1: [0.0], 2: [-0.12, 0.12], 3: [-0.16, 0.0, 0.16]}.get(orden, [0.0])
        for d in separacion:
            barras.append(trimesh.creation.cylinder(radius=grosor, segment=[a + perp * d, b + perp * d], sections=12))
    if barras:
        malla = trimesh.util.concatenate(barras)
        malla.visual = trimesh.visual.TextureVisuals(material=material(COLOR_BARRA))
        escena.add_geometry(malla, node_name="enlaces", geom_name="enlaces")

    ruta.write_bytes(escena.export(file_type="glb", include_normals=True))  # normales = esferas suaves


def generar(smiles: str, nombre: str, ruta_sdf: Path, ruta_glb: Path) -> int:
    """Escribe ambos archivos. Devuelve el número de átomos (con H)."""
    mol = molecula_3d(smiles, nombre)
    ruta_sdf.write_text(a_sdf(mol), encoding="utf-8")
    a_glb(mol, ruta_glb)
    return mol.GetNumAtoms()


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    s, n = sys.argv[1], sys.argv[2]
    print(generar(s, n, Path(f"{n}.sdf"), Path(f"{n}.glb")), "átomos")

"""
Materiales (cristales) de la Crystallography Open Database (COD, crystallography.net) → modelos 3D para la app.

La COD es abierta y gratuita (datos de dominio público) y no pide clave. Para cada fila de la hoja «Materiales»
de ra.xlsx:
  1) Si la fila trae «Código COD», se usa ese. Si no, se busca en la COD por fórmula (y nombre del mineral en
     inglés) y se elige la entrada más típica (la de volumen de celda más cercano a la mediana). El código elegido
     sale en el informe para fijarlo en el Excel si se quiere.
  2) Se descarga el CIF, se aplican las operaciones de simetría (gemmi) y se fabrican tres .glb:
       · celda      una celda unitaria, con los átomos de caras y aristas, bolas y palitos, y las aristas de la celda
       · cristal    n × n × n celdas (por defecto 2 × 2 × 2), bolas y palitos
       · compacto   las mismas n × n × n celdas con esferas que casi se tocan (cómo se «empaquetan» los átomos)
Los «palitos» unen cada átomo con sus vecinos más cercanos (hasta 15 % más lejos que el más cercano), así se ven
los poliedros de coordinación (NaCl: 6, diamante: 4, cuarzo: SiO4…) sin llenar todo de rayas.

Uso suelto:  python materiales.py 1000041 salida/   (o un archivo .cif local)
"""
from __future__ import annotations

import json
import re
import statistics
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

from biomoleculas import Malla, cilindros, esferas, _comprimir

VERSION = "m3"
# la COD principal y su espejo oficial (Universidad de Granada): si una no responde se usa la otra
ESPEJOS = ["https://www.crystallography.net/cod/", "https://qiserver.ugr.es/cod/"]
COD_CIF = ESPEJOS[0] + "{}.cif"
COD_BUSCAR = ESPEJOS[0] + "result?"
MAX_ATOMOS_CELDA = 400        # sitios en una celda; más que esto ya no es un cristal «de clase»
MAX_ATOMOS_CRISTAL = 3000     # átomos dibujados en n × n × n
COLOR_ARISTA = "#7A8699"

# colores Jmol (los mismos que ve el estudiante en PubChem / 3Dmol)
JMOL = {
    "H": "#FFFFFF", "He": "#D9FFFF", "Li": "#CC80FF", "Be": "#C2FF00", "B": "#FFB5B5", "C": "#909090", "N": "#3050F8",
    "O": "#FF0D0D", "F": "#90E050", "Ne": "#B3E3F5", "Na": "#AB5CF2", "Mg": "#8AFF00", "Al": "#BFA6A6", "Si": "#F0C8A0",
    "P": "#FF8000", "S": "#FFFF30", "Cl": "#1FF01F", "Ar": "#80D1E3", "K": "#8F40D4", "Ca": "#3DFF00", "Sc": "#E6E6E6",
    "Ti": "#BFC2C7", "V": "#A6A6AB", "Cr": "#8A99C7", "Mn": "#9C7AC7", "Fe": "#E06633", "Co": "#F090A0", "Ni": "#50D050",
    "Cu": "#C88033", "Zn": "#7D80B0", "Ga": "#C28F8F", "Ge": "#668F8F", "As": "#BD80E3", "Se": "#FFA100", "Br": "#A62929",
    "Kr": "#5CB8D1", "Rb": "#702EB0", "Sr": "#00FF00", "Y": "#94FFFF", "Zr": "#94E0E0", "Nb": "#73C2C9", "Mo": "#54B5B5",
    "Ag": "#C0C0C0", "Cd": "#FFD98F", "In": "#A67573", "Sn": "#668080", "Sb": "#9E63B5", "Te": "#D47A00", "I": "#940094",
    "Cs": "#57178F", "Ba": "#00C900", "La": "#70D4FF", "Ce": "#FFFFC7", "W": "#2194D6", "Pt": "#D0D0E0", "Au": "#FFD123",
    "Hg": "#B8B8D0", "Pb": "#575961", "Bi": "#9E4FB5", "U": "#008FFF",
}
NOMBRE = {
    "H": "Hidrógeno", "He": "Helio", "Li": "Litio", "Be": "Berilio", "B": "Boro", "C": "Carbono", "N": "Nitrógeno",
    "O": "Oxígeno", "F": "Flúor", "Ne": "Neón", "Na": "Sodio", "Mg": "Magnesio", "Al": "Aluminio", "Si": "Silicio",
    "P": "Fósforo", "S": "Azufre", "Cl": "Cloro", "Ar": "Argón", "K": "Potasio", "Ca": "Calcio", "Sc": "Escandio",
    "Ti": "Titanio", "V": "Vanadio", "Cr": "Cromo", "Mn": "Manganeso", "Fe": "Hierro", "Co": "Cobalto", "Ni": "Níquel",
    "Cu": "Cobre", "Zn": "Zinc", "Ga": "Galio", "Ge": "Germanio", "As": "Arsénico", "Se": "Selenio", "Br": "Bromo",
    "Kr": "Kriptón", "Rb": "Rubidio", "Sr": "Estroncio", "Y": "Itrio", "Zr": "Circonio", "Nb": "Niobio", "Mo": "Molibdeno",
    "Ag": "Plata", "Cd": "Cadmio", "In": "Indio", "Sn": "Estaño", "Sb": "Antimonio", "Te": "Telurio", "I": "Yodo",
    "Cs": "Cesio", "Ba": "Bario", "La": "Lantano", "Ce": "Cerio", "W": "Wolframio", "Pt": "Platino", "Au": "Oro",
    "Hg": "Mercurio", "Pb": "Plomo", "Bi": "Bismuto", "U": "Uranio",
}


class ErrorMaterial(Exception):
    """Problema con un material (código inexistente, búsqueda sin resultados, demasiado grande…)."""


def _bajar(url: str, intentos: int = 3) -> bytes:
    """Descarga de la COD; si la principal falla (no por 404), lo intenta en el espejo."""
    try:
        return _bajar_de(url, intentos)
    except ErrorMaterial as e:
        if "no existe" in str(e) or not url.startswith(ESPEJOS[0]):
            raise
        return _bajar_de(ESPEJOS[1] + url[len(ESPEJOS[0]):], 2)


def _bajar_de(url: str, intentos: int = 3) -> bytes:
    error = None
    for k in range(intentos):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "IllariOpenLab/1.0 (educación)"})
            with urllib.request.urlopen(req, timeout=90) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise ErrorMaterial("ese código no existe en la COD") from e
            error = e
        except Exception as e:  # noqa: BLE001
            error = e
        time.sleep(2 * (k + 1))
    raise ErrorMaterial(f"no se pudo conectar con la COD ({error})")


# ---------------------------------------------------------------- fórmulas
def formula_hill(texto: str) -> str:
    """«NaCl», «SiO2», «Cl Na», «C O3 Ca» → «Cl Na», «O2 Si», «C Ca O3» (notación Hill de la COD, separada por espacios)."""
    cuenta: dict[str, float] = {}
    # hidratos: «CaSO4·2H2O» = CaSO4 + 2 × H2O
    for trozo in re.split(r"[·•.*]", texto.replace("-", " ")):
        m = re.match(r"\s*(\d+)\s*(?=[A-Z])", trozo)
        mult = float(m.group(1)) if m else 1.0
        if m:
            trozo = trozo[m.end():]
        for el, n in re.findall(r"([A-Z][a-z]?)\s*(\d*(?:\.\d+)?)", trozo):
            cuenta[el] = cuenta.get(el, 0) + mult * (float(n) if n else 1)
    if not cuenta:
        return ""
    if "C" in cuenta:
        orden = ["C"] + (["H"] if "H" in cuenta else []) + sorted(e for e in cuenta if e not in ("C", "H"))
    else:
        orden = sorted(cuenta)
    fmt = lambda e: e + ("" if cuenta[e] == 1 else (str(int(cuenta[e])) if cuenta[e] == int(cuenta[e]) else str(cuenta[e])))
    return " ".join(fmt(e) for e in orden)


def _misma_formula(a: str, b: str) -> bool:
    return formula_hill(a) == formula_hill(b)


def resolver(formula: str, texto: str = "", avisos: list | None = None) -> dict:
    """Busca en la COD la entrada más típica con esa fórmula (y ese nombre, si se da). Devuelve la fila de la COD."""
    hill = formula_hill(formula)
    if not hill:
        raise ErrorMaterial("falta la fórmula (por ejemplo NaCl o SiO2) o el código COD")
    intentos = [{"formula": hill, "text": texto}] if texto else []
    intentos.append({"formula": hill})
    for p in intentos:
        url = COD_BUSCAR + urllib.parse.urlencode({**p, "format": "json"})
        try:
            filas = json.loads(_bajar(url) or b"[]")
        except json.JSONDecodeError:
            filas = []
        filas = [f for f in filas if _misma_formula(str(f.get("formula", "")), hill)]
        if not filas:
            continue
        vols = [float(f["vol"]) for f in filas if f.get("vol")]
        mediana = statistics.median(vols) if vols else 0
        t = texto.lower()

        def puntaje(f):
            nombre = f"{f.get('mineral') or ''} {f.get('commonname') or ''} {f.get('chemname') or ''}".lower()
            return (0 if t and t in nombre else 1, abs(float(f.get("vol") or mediana) - mediana), int(f.get("file", 0)))

        return sorted(filas, key=puntaje)[0]
    raise ErrorMaterial(f"no hay ninguna entrada en la COD con la fórmula {hill}" + (f" y el nombre «{texto}»" if texto else ""))


def descargar(cod: str, cache: Path) -> Path:
    cod = str(cod).strip()
    if not re.fullmatch(r"\d{7}", cod):
        raise ErrorMaterial(f"«{cod}» no es un código COD (7 cifras, por ejemplo 9008564)")
    destino = cache / f"cod-{cod}.cif"
    if not destino.is_file():
        cache.mkdir(parents=True, exist_ok=True)
        datos = _bajar(COD_CIF.format(cod))
        if b"_cell_length_a" not in datos:
            raise ErrorMaterial("la COD no devolvió un CIF válido")
        destino.write_bytes(datos)
    return destino


# ---------------------------------------------------------------- lectura y geometría
def leer(ruta: Path):
    """Sitios de la celda unitaria (todas las posiciones por simetría, sin duplicados ni desorden)."""
    import gemmi
    st = gemmi.read_small_structure(str(ruta))
    if not st.cell.a:
        raise ErrorMaterial("el CIF no tiene celda unitaria")
    sitios = st.get_all_unit_cell_sites()
    frac, elem, occ = [], [], []
    for s in sitios:
        f = np.array([s.fract.x, s.fract.y, s.fract.z]) % 1.0
        frac.append(f)
        elem.append(s.element.name if s.element.name != "X" else re.sub(r"[^A-Za-z].*", "", s.label)[:2].capitalize())
        occ.append(s.occ)
    frac, occ = np.array(frac), np.array(occ)
    orto = np.array(st.cell.orth.mat.tolist())
    # sin duplicados (sitios especiales) y, si hay desorden, el de mayor ocupación (a menos de 0.6 Å)
    orden = np.argsort(-occ)
    elegidos: list[int] = []
    for i in orden:
        ok = True
        for j in elegidos:
            d = frac[i] - frac[j]
            d -= np.round(d)
            if np.linalg.norm(orto @ d) < 0.6:
                ok = False
                break
        if ok:
            elegidos.append(int(i))
    elegidos.sort()
    if len(elegidos) > MAX_ATOMOS_CELDA:
        raise ErrorMaterial(f"la celda tiene {len(elegidos)} átomos: demasiado para un celular")
    datos = {
        "frac": frac[elegidos], "elem": [elem[i] for i in elegidos], "orto": orto,
        "grupo": st.spacegroup_hm or "",
        "celda": [round(st.cell.a, 3), round(st.cell.b, 3), round(st.cell.c, 3), round(st.cell.alpha, 2), round(st.cell.beta, 2), round(st.cell.gamma, 2)],
        "nombre_cif": st.name,
        "sistema": _sistema(st),
    }
    try:  # fórmula y nombre del CIF (para comprobar que el código es el material pedido)
        bloque = gemmi.cif.read(str(ruta)).sole_block()
        limpiar = lambda v: (gemmi.cif.as_string(v) if v else "").strip()  # noqa: E731
        datos["formula_cod"] = limpiar(bloque.find_value("_chemical_formula_sum"))
        datos["mineral"] = limpiar(bloque.find_value("_chemical_name_mineral")) or limpiar(bloque.find_value("_chemical_name_common"))
    except Exception:  # noqa: BLE001
        datos["formula_cod"], datos["mineral"] = "", ""
    return datos


SISTEMAS = {"cubic": "Cúbico", "tetragonal": "Tetragonal", "orthorhombic": "Ortorrómbico", "hexagonal": "Hexagonal",
            "trigonal": "Trigonal", "monoclinic": "Monoclínico", "triclinic": "Triclínico"}


def _sistema(st) -> str:
    """Sistema cristalino en español (por el grupo espacial)."""
    import gemmi
    try:
        g = st.spacegroup or gemmi.find_spacegroup_by_name(st.spacegroup_hm) or (gemmi.find_spacegroup_by_number(st.spacegroup_number) if st.spacegroup_number else None)
        return SISTEMAS.get(g.crystal_system_str(), "") if g else ""
    except Exception:  # noqa: BLE001
        return ""


def _vecino_mas_cercano(frac: np.ndarray, orto: np.ndarray) -> np.ndarray:
    """Distancia al vecino más cercano de cada sitio, contando las celdas vecinas (periódico)."""
    from scipy.spatial import cKDTree
    desp = np.array([[i, j, k] for i in (-1, 0, 1) for j in (-1, 0, 1) for k in (-1, 0, 1)], float)
    todos = (frac[None] + desp[:, None]).reshape(-1, 3) @ orto.T
    arbol = cKDTree(todos)
    d, _ = arbol.query(frac @ orto.T, k=2)
    return d[:, 1]


def _bloque(frac: np.ndarray, n: int, tol: float = 0.015):
    """Átomos de n × n × n celdas, incluidos los que caen justo en caras, aristas y vértices."""
    pos, idx = [], []
    for i in range(-1, n + 1):
        for j in range(-1, n + 1):
            for k in range(-1, n + 1):
                f = frac + np.array([i, j, k])
                ok = np.all((f > -tol) & (f < n + tol), axis=1)
                pos.append(f[ok])
                idx.append(np.nonzero(ok)[0])
    return np.vstack(pos), np.concatenate(idx)


def _aristas(m: Malla, orto: np.ndarray, n: int, centro: np.ndarray, radio: float = 0.035):
    """Aristas de todas las celdas del bloque (la cuadrícula del cristal)."""
    p0, p1 = [], []
    r = range(n + 1)
    for a in r:
        for b in r:
            p0 += [(0, a, b), (a, 0, b), (a, b, 0)]
            p1 += [(n, a, b), (a, n, b), (a, b, n)]
    p0 = np.array(p0, float) @ orto.T - centro
    p1 = np.array(p1, float) @ orto.T - centro
    m.agregar(COLOR_ARISTA, *cilindros(p0, p1, radio, lados=6))


def _radio_bola(el: str, dn: float) -> float:
    import gemmi
    cov = gemmi.Element(el).covalent_r or 1.0
    return float(min(0.22 + 0.2 * cov, 0.36 * dn))


def _dibujar(datos: dict, n: int, modo: str):
    """Devuelve (Malla, posiciones centradas, elementos) de n × n × n celdas."""
    frac, elem, orto = datos["frac"], datos["elem"], datos["orto"]
    dn = datos["dn"]
    f, idx = _bloque(frac, n)
    pos = f @ orto.T
    centro = (np.array([n, n, n]) / 2.0) @ orto.T
    pos = pos - centro
    els = [elem[i] for i in idx]
    m = Malla()
    if modo == "compacto":
        for el in sorted(set(els)):
            sel = np.array([e == el for e in els])
            r = 0.5 * dn[idx[sel]]
            m.agregar(JMOL.get(el, "#FF1493"), *esferas(pos[sel], r * 0.98, sub=2))
        return m, pos, els
    _aristas(m, orto, n, centro)
    # bolas
    for el in sorted(set(els)):
        sel = np.array([e == el for e in els])
        r = np.array([_radio_bola(el, dn[i]) for i in idx[sel]])
        m.agregar(JMOL.get(el, "#FF1493"), *esferas(pos[sel], r, sub=2))
    # palitos: vecinos hasta 15 % más lejos que el más cercano de cualquiera de los dos átomos
    from scipy.spatial import cKDTree
    arbol = cKDTree(pos)
    pares = np.array(sorted(arbol.query_pairs(r=min(3.6, float(dn.max()) * 1.16))), int).reshape(-1, 2)
    if len(pares):
        d = np.linalg.norm(pos[pares[:, 0]] - pos[pares[:, 1]], axis=1)
        lim = 1.15 * np.maximum(dn[idx[pares[:, 0]]], dn[idx[pares[:, 1]]])
        pares = pares[d < lim]
        medio = (pos[pares[:, 0]] + pos[pares[:, 1]]) / 2
        for lado in (0, 1):
            a = pares[:, lado]
            for el in sorted(set(els)):
                sel = np.array([els[i] == el for i in a])
                if sel.any():
                    m.agregar(JMOL.get(el, "#FF1493"), *cilindros(pos[a[sel]], medio[sel], 0.11, lados=8))
    return m, pos, els


def _giro() -> np.ndarray:
    """Un poco girado (30° en vertical y 20° hacia adelante), para que se vea en 3D desde el principio."""
    ay, ax = np.radians(-30), np.radians(20)
    return np.array([[1, 0, 0], [0, np.cos(ax), -np.sin(ax)], [0, np.sin(ax), np.cos(ax)]]) @ \
        np.array([[np.cos(ay), 0, np.sin(ay)], [0, 1, 0], [-np.sin(ay), 0, np.cos(ay)]])


def ubicar_etiquetas(fuente: Path, celdas: int, reps: list[str], texto: str) -> tuple[list[dict], list[str]]:
    """
    Etiquetas numeradas de la hoja «Materiales» (columna «Etiquetas»): «Na = Ion sodio; Cl = Ion cloruro».
    El selector es un elemento (el átomo de ese elemento más cerca del centro) o «Na#2» (el segundo más cerca).
    Como cada vista (celda, cristal, compacto) tiene su propio centro, se guarda la posición en cada una.
    """
    from biomoleculas import leer_etiquetas
    pares = leer_etiquetas(texto)
    if not pares:
        return [], []
    datos = leer(fuente)
    frac, elem, orto = datos["frac"], datos["elem"], datos["orto"]
    giro = _giro()
    vistas = {}
    for rep in reps:
        n = 1 if rep == "celda" else celdas
        f, idx = _bloque(frac, n)
        pos = (f @ orto.T - (np.array([n, n, n]) / 2.0) @ orto.T) @ giro.T
        vistas[rep] = (pos, [elem[i] for i in idx])
    res, avisos = [], []
    for sel, txt in pares:
        m = re.fullmatch(r"\s*([A-Za-z]{1,2})\s*(?:#\s*(\d+))?\s*", sel)
        if not m:
            avisos.append(f"«{sel}» no es un elemento (usa Na, Cl, Si… o Na#2)")
            continue
        el, k = m.group(1).capitalize(), int(m.group(2) or 1)
        lugar = {}
        for rep, (pos, els) in vistas.items():
            cand = [i for i, e in enumerate(els) if e == el]
            if len(cand) < k:
                continue
            cerca = sorted(cand, key=lambda i: float(np.linalg.norm(pos[i])))[k - 1]
            lugar[rep] = [round(float(v), 2) for v in pos[cerca]]
        if not lugar:
            avisos.append(f"no hay átomos de {el} en este cristal")
            continue
        res.append({"n": len(res) + 1, "texto": txt, "pos": lugar})
    return res, avisos


def construir(fuente: Path, carpeta: Path, rid: str, celdas: int = 2) -> dict:
    """Fabrica <rid>-celda.glb, <rid>-cristal.glb y <rid>-compacto.glb; devuelve los datos para materiales.json."""
    datos = leer(fuente)
    datos["dn"] = _vecino_mas_cercano(datos["frac"], datos["orto"])
    if float(datos["dn"].min()) < 0.5:
        raise ErrorMaterial("tiene átomos superpuestos (desorden): elige otra entrada de la COD")
    n = max(1, min(int(celdas or 2), 4))
    while n > 1 and len(_bloque(datos["frac"], n)[0]) > MAX_ATOMOS_CRISTAL:
        n -= 1
    carpeta.mkdir(parents=True, exist_ok=True)
    salida: dict = {"reps": {}}
    giro = _giro()
    pos_cristal = None
    for rep, nn, modo in (("celda", 1, "bolas"), ("cristal", n, "bolas"), ("compacto", n, "compacto")):
        if rep == "cristal" and n == 1:
            continue
        m, pos, _ = _dibujar(datos, nn, modo)
        archivo = carpeta / f"{rid}-{rep}.glb"
        m.escena(giro, np.zeros(3), rugosidad=0.45).export(archivo)
        _comprimir(archivo)
        salida["reps"][rep] = {"archivo": archivo.name, "kb": round(archivo.stat().st_size / 1024)}
        if modo == "bolas":
            pos_cristal = pos @ giro.T
    elementos = sorted(set(datos["elem"]), key=lambda e: (-datos["elem"].count(e), e))
    sel = np.linspace(0, len(pos_cristal) - 1, min(60, len(pos_cristal))).astype(int)
    radio = float(np.linalg.norm(pos_cristal, axis=1).max()) + 1.5
    salida.update({
        "celdas": n,
        "formula_cod": datos["formula_cod"],
        "mineral": datos["mineral"],
        "grupo_espacial": datos["grupo"],
        "sistema": datos["sistema"],
        "celda": datos["celda"],
        "atomos_celda": len(datos["elem"]),
        "leyenda": [{"color": JMOL.get(e, "#FF1493"), "texto": f"{NOMBRE.get(e, e)} ({e})"} for e in elementos],
        "puntos": [{"el": "C", "x": round(float(a), 2), "y": round(float(b), 2), "z": round(float(c), 2)} for a, b, c in pos_cristal[sel]],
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

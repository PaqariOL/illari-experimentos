"""
Realidad Aumentada: convierte ra.xlsx + modelos .glb en lo que usan la app y los visores.

  public/ra/temas.json             catálogo de temas (lo usa el visor web)
  public/ra/modelos/*.glb          modelos comprimidos (Draco) — 10 a 100 veces más livianos
  public/ra/marcadores/*.png       imagen de cada marcador (A, B, C…)
  public/ra/marcadores/guia_marcadores.pdf   hoja para imprimir
  public/ra/visor.html, visor3d.html          visores (se copian desde web/ra/)
  public/ra/guias/*.pdf            guías docentes de las rutas (desde ra/guias/)

Lo llama convertir.py; no hace falta ejecutarlo por separado.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

from bs4 import BeautifulSoup
from openpyxl import load_workbook

RAIZ = Path(__file__).resolve().parent.parent
EXCEL_RA = RAIZ / "ra.xlsx"
CARPETA_RA = RAIZ / "ra"
WEB_RA = RAIZ / "web" / "ra"
CACHE = RAIZ / ".cache-modelos"
CARPETA_MOLECULAS = CARPETA_RA / "moleculas"  # archivos .sdf / .mol para "Con tus manos"
CARPETA_GUIAS = CARPETA_RA / "guias"  # guías docentes en PDF de las rutas

# Si un modelo no está en ra/modelos/, se busca aquí (en este orden)
FUENTES_MODELOS = [
    "https://raw.githubusercontent.com/lvaapq/asdfgh/main/",
]

# Tipo de código de barras AR (debe coincidir con las imágenes de ra/marcadores/codigos/)
TIPO_CODIGO = "3x3_PARITY65"

GLTF_TRANSFORM = os.environ.get("GLTF_TRANSFORM", "gltf-transform")
OPCIONES_COMPRESION = ["--compress", "draco", "--texture-compress", "false", "--instance", "false"]


def _clave(texto: str) -> str:
    from convertir import clave
    return clave(texto)


def _texto(v) -> str:
    return "" if v is None else str(v).strip()


# ---------------------------------------------------------------- Marcadores
def leer_marcadores(ws, avisos: list[str]) -> tuple[dict, str]:
    guia = _texto(ws["B1"].value)
    marcadores: dict[str, dict] = {}
    for r in range(4, ws.max_row + 1):
        mid = _texto(ws.cell(r, 1).value).upper()
        if not mid:
            continue
        tipo = _clave(_texto(ws.cell(r, 2).value) or "codigo")
        valor = _texto(ws.cell(r, 3).value)
        imagen = _texto(ws.cell(r, 4).value)
        if tipo.startswith("cod"):
            try:
                codigo = int(float(valor))
                assert 0 <= codigo <= 31
            except Exception:
                avisos.append(f"Marcadores, fila {r}: el código de '{mid}' debe ser un número entre 0 y 31.")
                continue
            marcadores[mid] = {"id": mid, "tipo": "codigo", "codigo": codigo}
        else:
            if not valor.lower().endswith(".patt"):
                avisos.append(f"Marcadores, fila {r}: el patrón de '{mid}' debe ser un archivo .patt.")
                continue
            marcadores[mid] = {"id": mid, "tipo": "patron", "patronFuente": valor, "imagenFuente": imagen}
    return marcadores, guia


# ---------------------------------------------------------------- Modelos
def obtener_archivo(nombre: str, subcarpeta: str) -> tuple[bytes | None, str]:
    """Busca un archivo en ra/<subcarpeta>/, luego en las fuentes en línea."""
    if nombre.startswith(("http://", "https://")):
        urls = [nombre]
    else:
        local = CARPETA_RA / subcarpeta / nombre
        if local.is_file():
            return local.read_bytes(), str(local.relative_to(RAIZ))
        urls = [f + urllib.request.quote(nombre) for f in FUENTES_MODELOS]
    for url in urls:
        for intento in range(3):  # reintenta si la conexión falla
            try:
                with urllib.request.urlopen(url, timeout=120) as r:
                    return r.read(), url
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    break  # no existe en esta fuente: probar la siguiente
            except Exception:
                pass
            time.sleep(2 * (intento + 1))
    return None, ""


def contar_animaciones(glb: bytes) -> int:
    try:
        largo_json = struct.unpack_from("<I", glb, 12)[0]
        datos = json.loads(glb[20:20 + largo_json])
        return len(datos.get("animations", []))
    except Exception:
        return 0


def comprimir(original: bytes, avisos: list[str], nombre: str) -> bytes:
    """Comprime con gltf-transform (Draco). Usa caché para no repetir trabajo."""
    CACHE.mkdir(exist_ok=True)
    firma = hashlib.sha256(original + " ".join(OPCIONES_COMPRESION).encode()).hexdigest()[:20]
    en_cache = CACHE / f"{firma}.glb"
    if en_cache.exists():
        return en_cache.read_bytes()
    entrada = CACHE / f"{firma}-in.glb"
    entrada.write_bytes(original)
    try:
        subprocess.run(
            [GLTF_TRANSFORM, "optimize", str(entrada), str(en_cache), *OPCIONES_COMPRESION],
            check=True, capture_output=True, timeout=600,
        )
        resultado = en_cache.read_bytes()
        if len(resultado) >= len(original):
            en_cache.write_bytes(original)
            return original
        return resultado
    except Exception as e:
        avisos.append(f"No se pudo comprimir {nombre} ({type(e).__name__}); se publica sin comprimir.")
        return original
    finally:
        entrada.unlink(missing_ok=True)


class Publicador:
    def __init__(self, destino: Path, avisos: list[str]):
        self.destino = destino
        self.avisos = avisos
        self.hechos: dict[str, dict] = {}
        (destino / "modelos").mkdir(parents=True, exist_ok=True)

    def modelo(self, archivo: str) -> dict | None:
        if archivo in self.hechos:
            return self.hechos[archivo]
        datos, origen = obtener_archivo(archivo, "modelos")
        if datos is None:
            self.avisos.append(f"No se encontró el modelo '{archivo}' (ni en ra/modelos/ ni en el repositorio de modelos).")
            self.hechos[archivo] = None
            return None
        comprimido = comprimir(datos, self.avisos, archivo)
        nombre = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(archivo.split("?")[0]).stem) + ".glb"
        (self.destino / "modelos" / nombre).write_bytes(comprimido)
        info = {
            "archivo": f"ra/modelos/{nombre}",
            "kb": round(len(comprimido) / 1024),
            "kbOriginal": round(len(datos) / 1024),
            "animado": contar_animaciones(comprimido) > 0,
        }
        print(f"   modelo {archivo}: {info['kbOriginal']:,} KB → {info['kb']:,} KB")
        self.hechos[archivo] = info
        return info


# ---------------------------------------------------------------- Imágenes y PDF de marcadores
def imagen_marcador_codigo(codigo: int, letra: str, destino: Path):
    from PIL import Image, ImageDraw, ImageFont
    fuente = Image.open(CARPETA_RA / "marcadores" / "codigos" / f"{codigo}.png").convert("L")
    lado, margen, pie = 480, 60, 110
    marca = fuente.resize((lado, lado), Image.NEAREST)
    lienzo = Image.new("L", (lado + 2 * margen, lado + 2 * margen + pie), 255)
    lienzo.paste(marca, (margen, margen))
    d = ImageDraw.Draw(lienzo)
    try:
        f = ImageFont.load_default(size=80)
    except TypeError:
        f = ImageFont.load_default()
    d.text((lienzo.width / 2, lado + 2 * margen + pie / 2 - 20), letra, fill=0, font=f, anchor="mm")
    lienzo.save(destino, optimize=True)


def pdf_marcadores(marcadores: list[dict], carpeta: Path) -> Path | None:
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.units import cm
        from reportlab.pdfgen import canvas
    except ImportError:
        return None
    ruta = carpeta / "guia_marcadores.pdf"
    c = canvas.Canvas(str(ruta), pagesize=A4)
    ancho, alto = A4
    lado = 7 * cm
    por_pagina = 4
    for i, m in enumerate(marcadores):
        if i % por_pagina == 0:
            if i:
                c.showPage()
            c.setFont("Helvetica-Bold", 14)
            c.drawCentredString(ancho / 2, alto - 1.6 * cm, "Illari OpenLab Académico · Marcadores de Realidad Aumentada")
            c.setFont("Helvetica", 9)
            c.drawCentredString(ancho / 2, alto - 2.2 * cm,
                                "Imprime al 100 % (sin 'ajustar a la página'). Deja el borde blanco al recortar. Papel mate si es posible.")
        k = i % por_pagina
        col, fila = k % 2, k // 2
        cx = ancho / 4 + col * ancho / 2
        cy = alto - 3.2 * cm - (fila + 0.5) * (alto - 4.5 * cm) / 2
        img = carpeta / f"{m['id']}.png"
        if m["tipo"] == "codigo":
            from PIL import Image
            png = Image.open(CARPETA_RA / "marcadores" / "codigos" / f"{m['codigo']}.png")
            tmp = carpeta / f"_tmp_{m['id']}.png"
            png.resize((480, 480), Image.NEAREST).save(tmp)
            c.drawImage(str(tmp), cx - lado / 2, cy - lado / 2 + 0.6 * cm, lado, lado)
            tmp.unlink()
        elif img.exists():
            c.drawImage(str(img), cx - lado / 2, cy - lado / 2 + 0.6 * cm, lado, lado, preserveAspectRatio=True)
        c.setDash(3, 3)
        c.setStrokeGray(0.6)
        c.rect(cx - lado / 2 - 0.8 * cm, cy - lado / 2 - 0.6 * cm, lado + 1.6 * cm, lado + 2.0 * cm)
        c.setDash()
        c.setFont("Helvetica-Bold", 26)
        c.setFillGray(0)
        c.drawCentredString(cx, cy - lado / 2 - 0.2 * cm, m["id"])
    c.save()
    return ruta


# ---------------------------------------------------------------- Info del tema
def leer_info(valor: str, avisos: list[str], tema: str) -> list[dict]:
    from convertir import limpiar, texto_inline
    if not valor:
        return []
    if not valor.lower().endswith((".html", ".htm")):
        return [{"t": "p", "texto": limpiar(p)} for p in re.split(r"\n+", valor) if limpiar(p)]
    ruta = CARPETA_RA / "info" / valor
    if not ruta.is_file():
        avisos.append(f"Tema '{tema}': no existe ra/info/{valor}.")
        return []
    sopa = BeautifulSoup(ruta.read_text(encoding="utf-8", errors="replace"), "html.parser")
    for b in sopa.select("script, style"):
        b.decompose()
    bloques = []
    for el in (sopa.body or sopa).find_all(["h2", "h3", "p", "li", "div"]):
        clases = " ".join(el.get("class") or [])
        texto = limpiar(texto_inline(el))
        if not texto:
            continue
        if el.name in ("h2", "h3"):
            bloques.append({"t": "sub", "texto": texto})
        elif el.name == "p" and not el.find_parent("li"):
            bloques.append({"t": "p", "texto": texto})
        elif el.name == "li":
            bloques.append({"t": "item", "texto": texto})
        elif el.name == "div" and re.search(r"equation|ecuacion|formula", clases):
            bloques.append({"t": "ecuacion", "texto": texto})
    return bloques


# ---------------------------------------------------------------- Temas
PATRON_COMB = re.compile(r"^\s*([A-Za-z0-9]+(?:\s*\+\s*[A-Za-z0-9]+)+)\s*=\s*(.+?)\s*$")


def separar_nombre(celda: str) -> tuple[str, str]:
    """'H₂ | h2_m.glb' -> ('H₂', 'h2_m.glb');  'h2_m.glb' -> ('h2_m', 'h2_m.glb')"""
    if "|" in celda:
        nombre, archivo = [p.strip() for p in celda.split("|", 1)]
    else:
        archivo = celda.strip()
        nombre = Path(archivo).stem
    return nombre, archivo


# ---------------------------------------------------------------- Moléculas ("Con tus manos")
def validar_sdf(texto: str) -> str | None:
    """Revisa que el archivo sea un .sdf/.mol V2000 legible. Devuelve el problema, o None si está bien."""
    l = texto.replace("\r", "").split("\n")
    if len(l) < 4:
        return "el archivo está vacío o incompleto"
    if "V3000" in l[3]:
        return "está en formato V3000; descárgalo de nuevo como SDF (V2000)"
    try:
        na, nb = int(l[3][0:3]), int(l[3][3:6])
    except ValueError:
        return "no parece un archivo .sdf / .mol"
    if na < 1 or len(l) < 4 + na + nb:
        return "no tiene átomos o está incompleto"
    for i in range(nb):
        s = l[4 + na + i]
        try:
            a, b = int(s[0:3]), int(s[3:6])
        except ValueError:
            return f"el enlace {i + 1} no se puede leer"
        if not (1 <= a <= na and 1 <= b <= na):
            return f"el enlace {i + 1} apunta a un átomo que no existe"
    return None


def leer_moleculas(wb, destino: Path, avisos: list[str]) -> list[dict]:
    """Hoja "Moléculas": Nombre | Archivo (.sdf) | Descripción | Grupo | Información | SMILES | Orbitales | Método orbitales.
    Fila 2 = ejemplo.

    Si una fila tiene SMILES y el Archivo vacío, el .sdf y el modelo 3D (.glb, para «Ver en 3D»)
    se generan con smiles_a_modelo.py. Si tiene Archivo, se usa ese archivo (el SMILES se ignora).
    Si además tiene «Orbitales» (p. ej. «HOMO, LUMO»), se calculan con orbitales.py (método por
    defecto B3LYP/6-31G, o el de «Método orbitales») y se ven en «Ver en 3D» con su diagrama.
    """
    hoja = next((wb[n] for n in wb.sheetnames if _clave(n) == "moleculas"), None)
    if hoja is None:
        return []
    enc = {_clave(_texto(hoja.cell(1, c).value)): c for c in range(1, hoja.max_column + 1) if hoja.cell(1, c).value}
    col = lambda *nombres: next((enc[n] for n in nombres if n in enc), None)
    c_nom, c_arch = col("nombre", "molecula"), col("archivo-sdf", "archivo", "archivo-sdf-o-mol")
    c_desc, c_grupo = col("descripcion"), col("grupo")
    c_info = col("informacion", "info")
    c_smiles = col("smiles")
    c_orb, c_met = col("orbitales"), col("metodo-orbitales", "metodo")
    if not c_nom or not c_arch:
        avisos.append('Moléculas: faltan las columnas "Nombre" y "Archivo (.sdf)".')
        return []
    disponibles = {f.name.lower(): f for f in CARPETA_MOLECULAS.glob("*")} if CARPETA_MOLECULAS.is_dir() else {}
    carpeta = destino / "moleculas"
    lista, ids = [], set()
    for r in range(3, hoja.max_row + 1):
        nombre = _texto(hoja.cell(r, c_nom).value)
        archivo = Path(_texto(hoja.cell(r, c_arch).value)).name
        smiles = str(hoja.cell(r, c_smiles).value or "").strip() if c_smiles else ""
        if not nombre and not archivo and not smiles:
            continue
        orb_txt = _texto(hoja.cell(r, c_orb).value) if c_orb else ""
        met_txt = _texto(hoja.cell(r, c_met).value) if c_met else ""
        if nombre and not archivo and smiles:
            entrada = _molecula_desde_smiles(r, nombre, smiles, carpeta, ids, avisos, orb_txt, met_txt)
            if entrada:
                entrada.update({
                    "descripcion": _texto(hoja.cell(r, c_desc).value) if c_desc else "",
                    "grupo": (_texto(hoja.cell(r, c_grupo).value) if c_grupo else "") or "Moléculas",
                    "info": str(hoja.cell(r, c_info).value or "").strip() if c_info else "",
                })
                lista.append(entrada)
            continue
        if not nombre or not archivo:
            avisos.append(f"Moléculas, fila {r}: falta el nombre, o el archivo o el SMILES — se omite.")
            continue
        if not archivo.lower().endswith((".sdf", ".mol")):
            avisos.append(f"Moléculas, fila {r}: '{archivo}' debe ser un archivo .sdf o .mol — se omite.")
            continue
        fuente = disponibles.get(archivo.lower())
        if fuente is None:
            avisos.append(f"Moléculas, fila {r}: no se encontró '{archivo}' en ra/moleculas/ — se omite.")
            continue
        problema = validar_sdf(fuente.read_text(encoding="utf-8", errors="replace"))
        if problema:
            avisos.append(f"Moléculas, fila {r}: '{archivo}' {problema} — se omite.")
            continue
        mid = _clave(Path(archivo).stem)
        if mid in ids:
            avisos.append(f"Moléculas, fila {r}: el archivo '{archivo}' ya se usa en otra fila — se omite.")
            continue
        ids.add(mid)
        carpeta.mkdir(parents=True, exist_ok=True)
        shutil.copy2(fuente, carpeta / fuente.name)
        entrada = {
            "id": mid,
            "nombre": nombre,
            "archivo": f"moleculas/{fuente.name}",
            "descripcion": _texto(hoja.cell(r, c_desc).value) if c_desc else "",
            "grupo": (_texto(hoja.cell(r, c_grupo).value) if c_grupo else "") or "Moléculas",
            # texto corto que se ve dentro del simulador (puede tener varias líneas)
            "info": str(hoja.cell(r, c_info).value or "").strip() if c_info else "",
        }
        if orb_txt:  # orbitales desde el .sdf hecho a mano: también se arma su modelo para «Ver en 3D»
            modelo = _modelo_desde_sdf(r, nombre, fuente, avisos)
            if modelo:
                firma, glb_c = modelo
                datos = _orbitales(r, nombre, mid, firma, fuente, glb_c, orb_txt, met_txt, carpeta, avisos, "geometría del archivo")
                if datos:  # solo si hay orbitales se agrega también «Ver en 3D»
                    shutil.copy2(glb_c, carpeta / f"{mid}.glb")
                    entrada.update({"modelo3d": f"moleculas/{mid}.glb", "kb3d": max(1, round(glb_c.stat().st_size / 1024)),
                                    "orbitales": datos})
        lista.append(entrada)
    print(f"✔ {len(lista)} moléculas para «Con tus manos»")
    return lista


def _molecula_desde_smiles(r: int, nombre: str, smiles: str, carpeta: Path, ids: set, avisos: list[str],
                           orb_txt: str = "", met_txt: str = "") -> dict | None:
    """Genera <id>.sdf y <id>.glb desde el SMILES (con caché, para no recalcular en cada publicación)."""
    mid = _clave(nombre)
    if mid in ids:
        avisos.append(f"Moléculas, fila {r}: el nombre '{nombre}' ya se usa en otra fila — se omite.")
        return None
    try:
        import smiles_a_modelo as sm
    except ImportError:
        avisos.append("Moléculas: para usar SMILES hace falta instalar rdkit y trimesh (pip install rdkit trimesh).")
        return None
    CACHE.mkdir(exist_ok=True)
    firma = hashlib.sha1(f"v3|{smiles}|{nombre}".encode("utf-8")).hexdigest()[:16]
    sdf_c, glb_c = CACHE / f"smiles-{firma}.sdf", CACHE / f"smiles-{firma}.glb"
    if not (sdf_c.is_file() and glb_c.is_file()):
        try:
            sm.generar(smiles, nombre, sdf_c, glb_c)
        except sm.ErrorSmiles as e:
            avisos.append(f"Moléculas, fila {r} ('{nombre}'): {e} — se omite.")
            return None
        except Exception as e:  # noqa: BLE001
            avisos.append(f"Moléculas, fila {r} ('{nombre}'): no se pudo generar desde el SMILES ({e}) — se omite.")
            return None
    ids.add(mid)
    carpeta.mkdir(parents=True, exist_ok=True)
    shutil.copy2(sdf_c, carpeta / f"{mid}.sdf")
    shutil.copy2(glb_c, carpeta / f"{mid}.glb")
    entrada = {
        "id": mid,
        "nombre": nombre,
        "archivo": f"moleculas/{mid}.sdf",
        "modelo3d": f"moleculas/{mid}.glb",
        "kb3d": max(1, round(glb_c.stat().st_size / 1024)),
        "smiles": smiles,
    }
    if orb_txt:
        datos = _orbitales(r, nombre, mid, firma, sdf_c, glb_c, orb_txt, met_txt, carpeta, avisos)
        if datos:
            entrada["orbitales"] = datos
    return entrada


CARPETA_REACCIONES = CARPETA_RA / "reacciones"  # trayectorias .xyz (opcionales) para la hoja «Reacciones»


def leer_reacciones(wb, carpeta_ra: Path, avisos: list[str]) -> list[dict]:
    """
    Hoja «Reacciones»: Nombre | Reactivo | Producto | Trayectoria (.xyz) | Carga | Descripción. Fila 2 = ejemplo.

    Reactivo y Producto: SMILES con números de mapa en los átomos pesados, por ejemplo
        [F-:1].[CH3:2][Cl:3]   →   [F:1][CH3:2].[Cl-:3]
    (los H que cambian de átomo van explícitos y mapeados: [CH2:1]([H:4])[CH:2]=[O:3] → [CH2:1]=[CH:2][O:3][H:4]).
    Trayectoria: en lugar de los SMILES, un .xyz en ra/reacciones/ (de un IRC, NEB, xTB, ReShiki…): con 2
    estructuras se interpola; con más, se usa tal cual. Por cada reacción se calculan los orbitales que cambian
    (IBO, HF/STO-3G) y se publica ra/reacciones/<id>.glb (animado).
    """
    hoja = next((wb[n] for n in wb.sheetnames if _clave(n) == "reacciones"), None)
    if hoja is None:
        return []
    try:
        import reaccion_ibo as ri
    except ImportError as e:
        avisos.append(f"Reacciones: falta una librería ({e}); se publican sin reacciones.")
        return []
    enc = {_clave(_texto(hoja.cell(1, c).value)): c for c in range(1, hoja.max_column + 1) if hoja.cell(1, c).value}
    col = lambda *n: next((enc[x] for x in n if x in enc), None)  # noqa: E731
    c_nom, c_rea, c_pro = col("nombre", "reaccion"), col("reactivo", "reactivos"), col("producto", "productos")
    c_xyz, c_car, c_desc = col("trayectoria-xyz", "trayectoria", "xyz"), col("carga"), col("descripcion")
    if not c_nom:
        avisos.append("Reacciones: falta la columna «Nombre».")
        return []
    carpeta = carpeta_ra / "reacciones"
    lista, ids = [], set()
    for fila in range(3, hoja.max_row + 1):  # fila 2 = ejemplo
        val = lambda c: _texto(hoja.cell(fila, c).value) if c else ""  # noqa: E731
        nombre = val(c_nom)
        if not nombre:
            continue
        rid = _clave(nombre)[:40] or f"reaccion-{fila}"
        if rid in ids:
            avisos.append(f"Reacciones, fila {fila}: '{nombre}' está repetida — se omite.")
            continue
        reactivo, producto, xyz = val(c_rea), val(c_pro), val(c_xyz)
        fuente_xyz = None
        if xyz:
            fuente_xyz = CARPETA_REACCIONES / xyz
            if not fuente_xyz.is_file():
                avisos.append(f"Reacciones, fila {fila}: no se encontró '{xyz}' en ra/reacciones/ — se omite.")
                continue
        elif not (reactivo and producto):
            avisos.append(f"Reacciones, fila {fila} ('{nombre}'): faltan Reactivo y Producto (o la Trayectoria .xyz) — se omite.")
            continue
        try:
            carga_txt = val(c_car)
            carga = int(float(carga_txt.replace(",", "."))) if carga_txt else None
        except ValueError:
            avisos.append(f"Reacciones, fila {fila}: la carga '{val(c_car)}' no es un número; se usa la de los SMILES (o 0).")
            carga = None
        base = fuente_xyz.read_bytes() if fuente_xyz else f"{reactivo}>>{producto}".encode()
        firma = hashlib.sha1(f"{ri.VERSION}|{carga}|{nombre}|".encode() + base).hexdigest()[:16]
        cache = CACHE / f"reac-{firma}"
        info = cache / "datos.json"
        if not info.is_file():
            try:
                simb, cuadros, carga_smiles = ri.trayectoria(reactivo, producto, fuente_xyz)
                q = carga if carga is not None else (carga_smiles or 0)
                cache.mkdir(parents=True, exist_ok=True)
                datos = ri.construir(rid, simb, cuadros, q, nombre, cache, f"{rid}.glb")
            except ri.ErrorReaccion as e:
                avisos.append(f"Reacciones, fila {fila} ('{nombre}'): {e} — se omite.")
                shutil.rmtree(cache, ignore_errors=True)
                continue
            except Exception as e:  # noqa: BLE001
                avisos.append(f"Reacciones, fila {fila} ('{nombre}'): no se pudo calcular ({e}) — se omite.")
                shutil.rmtree(cache, ignore_errors=True)
                continue
            info.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
        datos = json.loads(info.read_text(encoding="utf-8"))
        carpeta.mkdir(parents=True, exist_ok=True)
        shutil.copy2(cache / f"{rid}.glb", carpeta / f"{rid}.glb")
        datos.update({"id": rid, "titulo": nombre, "archivo": f"reacciones/{rid}.glb", "descripcion": val(c_desc)})
        # la versión sin orbitales (solo átomos): se publica junto a la otra
        if (cache / f"{rid}-atomos.glb").is_file():
            shutil.copy2(cache / f"{rid}-atomos.glb", carpeta / f"{rid}-atomos.glb")
            datos["archivo_atomos"] = f"reacciones/{rid}-atomos.glb"
        else:
            datos.pop("archivo_atomos", None)
        ids.add(rid)
        lista.append(datos)
    if lista:
        print(f"✔ {len(lista)} reacciones con orbitales (IBO)")
    return lista


# ---------------------------------------------------------------- Biomoléculas (RCSB PDB)
SECCIONES_BIO = ["Moléculas de la vida", "Salud y enfermedad", "Biotecnología y nanotecnología", "Estructuras"]
REPS_BIO = {"cintas": "cintas", "cinta": "cintas", "cartoon": "cintas", "palitos": "palitos", "licorice": "palitos",
            "superficie": "superficie", "surface": "superficie"}


def leer_biomoleculas(wb, carpeta_ra: Path, avisos: list[str]) -> list[dict]:
    """
    Hoja «Biomoléculas»: Nombre | Código PDB | Sección | Categoría | Representación | Descripción | PDB-101. Fila 2 = ejemplo.

    Por cada código se descarga la estructura del RCSB PDB y se publican hasta tres modelos con la misma posición:
    ra/biomoleculas/<id>-cintas.glb, -palitos.glb (hasta 15 000 átomos) y -superficie.glb. Las secciones y
    categorías siguen las de PDB-101 (pdb101.rcsb.org/browse). La descripción la escribe el docente: los textos de
    PDB-101 tienen derechos de autor; en «PDB-101» va el enlace al artículo original («Leer más»).
    """
    hoja = next((wb[n] for n in wb.sheetnames if _clave(n) == "biomoleculas"), None)
    if hoja is None:
        return []
    try:
        import biomoleculas as bio
    except ImportError as e:
        avisos.append(f"Biomoléculas: falta una librería ({e}); se publican sin biomoléculas.")
        return []
    enc = {_clave(_texto(hoja.cell(1, c).value)): c for c in range(1, hoja.max_column + 1) if hoja.cell(1, c).value}
    col = lambda *n: next((enc[x] for x in n if x in enc), None)  # noqa: E731
    c_nom, c_pdb, c_sec = col("nombre"), col("codigo-pdb", "pdb", "codigo"), col("seccion")
    c_cat, c_rep, c_desc, c_enl = col("categoria"), col("representacion", "representacion-inicial"), col("descripcion"), col("pdb-101", "enlace", "pdb101")
    c_etq = col("etiquetas")
    if not (c_nom and c_pdb):
        avisos.append("Biomoléculas: faltan las columnas «Nombre» y «Código PDB».")
        return []
    carpeta = carpeta_ra / "biomoleculas"
    lista, ids = [], set()
    for fila in range(3, hoja.max_row + 1):  # fila 2 = ejemplo
        val = lambda c: _texto(hoja.cell(fila, c).value) if c else ""  # noqa: E731
        nombre, codigo = val(c_nom), val(c_pdb).upper()
        if not nombre:
            continue
        if not re.fullmatch(r"[0-9][A-Z0-9]{3}", codigo):
            avisos.append(f"Biomoléculas, fila {fila} ('{nombre}'): «{codigo}» no es un código PDB (4 caracteres, p. ej. 4HHB) — se omite.")
            continue
        bid = _clave(nombre)[:40] or codigo.lower()
        if bid in ids:
            avisos.append(f"Biomoléculas, fila {fila}: '{nombre}' está repetida — se omite.")
            continue
        firma = hashlib.sha1(f"{bio.VERSION}|{codigo}".encode()).hexdigest()[:12]
        cache = CACHE / f"bio-{codigo}-{firma}"
        info = cache / "datos.json"
        if not info.is_file():
            t0 = time.time()
            try:
                fuente = bio.descargar(codigo, CACHE)
                datos = bio.construir(fuente, cache, codigo.lower())
                datos.update(bio.datos_rcsb(codigo))
            except bio.ErrorBio as e:
                avisos.append(f"Biomoléculas, fila {fila} ('{nombre}', {codigo}): {e} — se omite.")
                shutil.rmtree(cache, ignore_errors=True)
                continue
            except Exception as e:  # noqa: BLE001
                avisos.append(f"Biomoléculas, fila {fila} ('{nombre}', {codigo}): no se pudo procesar ({e}) — se omite.")
                shutil.rmtree(cache, ignore_errors=True)
                continue
            info.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
            print(f"   biomolécula {codigo}: {datos['atomos_total']:,} átomos, {time.time() - t0:.0f} s")
        datos = json.loads(info.read_text(encoding="utf-8"))
        carpeta.mkdir(parents=True, exist_ok=True)
        reps = {}
        for rep, d in datos["reps"].items():
            archivo = f"{bid}-{rep}.glb"
            shutil.copy2(cache / d["archivo"], carpeta / archivo)
            reps[rep] = {"archivo": f"biomoleculas/{archivo}", "kb": d["kb"]}
        pedida = REPS_BIO.get(_clave(val(c_rep)), "cintas")
        seccion = val(c_sec) or SECCIONES_BIO[0]
        # etiquetas numeradas («HEM = Grupo hemo; A:87 = Histidina»): se ubican en cada publicación (no rehacen los .glb)
        etiquetas = []
        if val(c_etq):
            try:
                etiquetas, malas = bio.ubicar_etiquetas(bio.descargar(codigo, CACHE), val(c_etq))
                for m in malas:
                    avisos.append(f"Biomoléculas, fila {fila} ('{nombre}'), etiquetas: {m}.")
            except Exception as e:  # noqa: BLE001
                avisos.append(f"Biomoléculas, fila {fila} ('{nombre}'): no se pudieron ubicar las etiquetas ({e}).")
        datos.update({
            "id": bid, "nombre": nombre, "codigo": codigo, "seccion": seccion, "categoria": val(c_cat) or "Otras",
            "rep": pedida if pedida in reps else "cintas", "reps": reps, "descripcion": val(c_desc), "pdb101": val(c_enl),
            **({"etiquetas": etiquetas} if etiquetas else {}),
        })
        ids.add(bid)
        lista.append(datos)
    if lista:
        print(f"✔ {len(lista)} biomoléculas del PDB")
    return lista


SECCIONES_MAT = ["Sales y cristales iónicos", "Metales", "Minerales y gemas", "Carbono y semiconductores", "Cristales moleculares"]
REPS_MAT = {"celda": "celda", "celda-unitaria": "celda", "cristal": "cristal", "red": "cristal", "compacto": "compacto",
            "esferas": "compacto", "empaquetamiento": "compacto"}


def leer_materiales(wb, carpeta_ra: Path, avisos: list[str]) -> list[dict]:
    """
    Hoja «Materiales»: Nombre | Código COD | Fórmula | Mineral (inglés) | Sección | Tema | Celdas | Representación | Descripción.
    Fila 2 = ejemplo. Solo se usa la Crystallography Open Database (COD, crystallography.net, dominio público).

    Si «Código COD» está vacío se busca por fórmula (+ nombre del mineral) y se avisa qué código se eligió, para
    fijarlo en el Excel si se quiere. Se publican ra/materiales/<id>-celda.glb, -cristal.glb (n×n×n) y -compacto.glb.
    """
    hoja = next((wb[n] for n in wb.sheetnames if _clave(n) == "materiales"), None)
    if hoja is None:
        return []
    try:
        import materiales as mat
    except ImportError as e:
        avisos.append(f"Materiales: falta una librería ({e}); se publican sin materiales.")
        return []
    enc = {_clave(_texto(hoja.cell(1, c).value)): c for c in range(1, hoja.max_column + 1) if hoja.cell(1, c).value}
    col = lambda *n: next((enc[x] for x in n if x in enc), None)  # noqa: E731
    c_nom, c_cod, c_for, c_min = col("nombre"), col("codigo-cod", "cod", "codigo"), col("formula"), col("mineral-ingles", "mineral", "busqueda")
    c_sec, c_tema, c_cel, c_rep, c_desc = col("seccion"), col("tema", "categoria"), col("celdas"), col("representacion"), col("descripcion")
    c_etq = col("etiquetas")
    if not (c_nom and (c_cod or c_for)):
        avisos.append("Materiales: faltan las columnas «Nombre» y «Código COD» o «Fórmula».")
        return []
    carpeta = carpeta_ra / "materiales"
    lista, ids = [], set()
    for fila in range(3, hoja.max_row + 1):  # fila 2 = ejemplo
        val = lambda c: _texto(hoja.cell(fila, c).value) if c else ""  # noqa: E731
        nombre = val(c_nom)
        if not nombre:
            continue
        cod, formula, mineral = re.sub(r"\D", "", val(c_cod)), val(c_for), val(c_min)
        mid = _clave(nombre)[:40]
        if mid in ids:
            avisos.append(f"Materiales, fila {fila}: '{nombre}' está repetido — se omite.")
            continue
        try:
            celdas = max(1, min(int(float(val(c_cel) or 2)), 4))
        except ValueError:
            celdas = 2
        fila_cod = {}
        if not cod:
            clave_res = hashlib.sha1(f"res|{mat.formula_hill(formula)}|{mineral.lower()}".encode()).hexdigest()[:12]
            res = CACHE / f"mat-res-{clave_res}.json"
            if res.is_file():
                fila_cod = json.loads(res.read_text(encoding="utf-8"))
            else:
                try:
                    fila_cod = mat.resolver(formula, mineral)
                except Exception as e:  # noqa: BLE001
                    avisos.append(f"Materiales, fila {fila} ('{nombre}'): {e} — se omite.")
                    continue
                CACHE.mkdir(parents=True, exist_ok=True)
                res.write_text(json.dumps(fila_cod, ensure_ascii=False), encoding="utf-8")
            cod = str(fila_cod.get("file", ""))
            avisos.append(f"Materiales, fila {fila} ('{nombre}'): se usó COD {cod} ({fila_cod.get('mineral') or fila_cod.get('chemname') or ''}"
                          f" {fila_cod.get('formula', '')}). Si quieres fijarlo, escríbelo en «Código COD».")
        firma = hashlib.sha1(f"{mat.VERSION}|{cod}|{celdas}".encode()).hexdigest()[:12]
        cache = CACHE / f"mat-{cod}-{firma}"
        info = cache / "datos.json"
        if not info.is_file():
            try:
                fuente = mat.descargar(cod, CACHE)
                datos = mat.construir(fuente, cache, cod, celdas)
            except mat.ErrorMaterial as e:
                avisos.append(f"Materiales, fila {fila} ('{nombre}', COD {cod}): {e} — se omite.")
                shutil.rmtree(cache, ignore_errors=True)
                continue
            except Exception as e:  # noqa: BLE001
                avisos.append(f"Materiales, fila {fila} ('{nombre}', COD {cod}): no se pudo procesar ({e}) — se omite.")
                shutil.rmtree(cache, ignore_errors=True)
                continue
            info.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
            print(f"   material COD {cod}: {datos['atomos_celda']} átomos por celda")
        datos = json.loads(info.read_text(encoding="utf-8"))
        if formula and fila_cod == {} and datos.get("formula_cod") and not mat._misma_formula(formula, datos["formula_cod"]):
            avisos.append(f"Materiales, fila {fila} ('{nombre}'): la COD {cod} tiene fórmula {datos['formula_cod']}, no {formula}. Revisa el código.")
        carpeta.mkdir(parents=True, exist_ok=True)
        reps = {}
        for rep, d in datos["reps"].items():
            archivo = f"{mid}-{rep}.glb"
            shutil.copy2(cache / d["archivo"], carpeta / archivo)
            reps[rep] = {"archivo": f"materiales/{archivo}", "kb": d["kb"]}
        pedida = REPS_MAT.get(_clave(val(c_rep)), "cristal")
        etiquetas = []
        if val(c_etq):
            try:
                etiquetas, malas = mat.ubicar_etiquetas(mat.descargar(cod, CACHE), datos.get("celdas", celdas), list(datos["reps"]), val(c_etq))
                for m in malas:
                    avisos.append(f"Materiales, fila {fila} ('{nombre}'), etiquetas: {m}.")
            except Exception as e:  # noqa: BLE001
                avisos.append(f"Materiales, fila {fila} ('{nombre}'): no se pudieron ubicar las etiquetas ({e}).")
        datos.update({
            "id": mid, "nombre": nombre, "codigo": cod, "formula": formula or datos.get("formula_cod", ""),
            "seccion": val(c_sec) or SECCIONES_MAT[0], "categoria": val(c_tema) or "Otros",
            "rep": pedida if pedida in reps else next(iter(reps)), "reps": reps, "descripcion": val(c_desc),
            **({"etiquetas": etiquetas} if etiquetas else {}),
        })
        ids.add(mid)
        lista.append(datos)
    if lista:
        print(f"✔ {len(lista)} materiales de la COD")
    return lista



def _modelo_desde_sdf(r: int, nombre: str, fuente: Path, avisos: list[str]) -> tuple[str, Path] | None:
    """Modelo de bolas y barras (.glb) desde un .sdf con coordenadas 3D (para los orbitales de filas sin SMILES)."""
    try:
        import smiles_a_modelo as sm
        from rdkit import Chem, RDLogger
    except ImportError:
        avisos.append("Moléculas: para calcular orbitales hace falta instalar rdkit y trimesh.")
        return None
    RDLogger.DisableLog("rdApp.*")
    texto = fuente.read_bytes()
    firma = hashlib.sha1(b"sdf-v1|" + texto).hexdigest()[:16]
    glb_c = CACHE / f"sdf-{firma}.glb"
    if not glb_c.is_file():
        mol = Chem.MolFromMolFile(str(fuente), removeHs=False)
        if mol is None or not mol.GetNumConformers():
            avisos.append(f"Moléculas, fila {r} ('{nombre}'): el archivo no tiene coordenadas 3D legibles — "
                          "sin orbitales (usa la columna SMILES).")
            return None
        if not any(a.GetSymbol() == "H" for a in mol.GetAtoms()) and any(a.GetTotalNumHs() for a in mol.GetAtoms()):
            avisos.append(f"Moléculas, fila {r} ('{nombre}'): el archivo no tiene hidrógenos — sin orbitales (usa la columna SMILES).")
            return None
        CACHE.mkdir(exist_ok=True)
        sm.a_glb(mol, glb_c)
    return firma, glb_c


def _orbitales(r: int, nombre: str, mid: str, firma_mol: str, sdf_c: Path, glb_c: Path, orb_txt: str, met_txt: str,
               carpeta: Path, avisos: list[str], geometria: str = "MMFF94") -> dict | None:
    """Calcula (o toma de la caché) los orbitales pedidos y copia sus .glb (comprimidos) a moleculas/."""
    try:
        import orbitales as orb
    except ImportError:
        avisos.append("Moléculas: para calcular orbitales hace falta instalar pyscf y scikit-image "
                      "(pip install pyscf scikit-image fast-simplification).")
        return None
    try:
        pedidos = orb.leer_pedidos(orb_txt)
        metodo = orb.leer_metodo(met_txt)[0]
    except orb.ErrorOrbitales as e:
        avisos.append(f"Moléculas, fila {r} ('{nombre}'): {e} — se publica sin orbitales.")
        return None
    firma = hashlib.sha1(f"{orb.VERSION}|{firma_mol}|{metodo}|{','.join(pedidos)}".encode("utf-8")).hexdigest()[:16]
    cache = CACHE / f"orb-{firma}"
    info = cache / "datos.json"
    if not info.is_file():
        cache.mkdir(parents=True, exist_ok=True)
        inicio = time.time()
        try:
            datos = orb.calcular(sdf_c, glb_c, pedidos, metodo, cache, mid, geometria)
        except orb.ErrorOrbitales as e:
            avisos.append(f"Moléculas, fila {r} ('{nombre}'): orbitales — {e}. Se publica sin orbitales.")
            shutil.rmtree(cache, ignore_errors=True)
            return None
        except Exception as e:  # noqa: BLE001
            avisos.append(f"Moléculas, fila {r} ('{nombre}'): no se pudieron calcular los orbitales ({e}).")
            shutil.rmtree(cache, ignore_errors=True)
            return None
        print(f"  · orbitales de {nombre} ({metodo}): {time.time() - inicio:.0f} s")
        info.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
    datos = json.loads(info.read_text(encoding="utf-8"))
    for m in datos["modelos"]:
        comprimido = comprimir((cache / m["archivo"]).read_bytes(), avisos, m["archivo"])
        (carpeta / m["archivo"]).write_bytes(comprimido)
        m["kb"] = max(1, round(len(comprimido) / 1024))
        m["archivo"] = f"moleculas/{m['archivo']}"
    return datos


def leer_rutas(wb, destino: Path, avisos: list[str], temas: list[dict], moleculas: list[dict]) -> list[dict]:
    """Hoja "Rutas": viajes de «RA para aprender química / materiales». Fila 2 = ejemplo.

    Ruta | Orden | Viaje | Activo | Ícono | Introducción | Experiencias | Guía (PDF) | Pregunta n | Opciones n | Correcta n | Explicación n
    Experiencias: una por línea, "Tema: <título>" o "Molécula: <nombre>".
    """
    hoja = next((wb[n] for n in wb.sheetnames if _clave(n) == "rutas"), None)
    if hoja is None:
        return []
    enc = {_clave(_texto(hoja.cell(1, c).value)): c for c in range(1, hoja.max_column + 1) if hoja.cell(1, c).value}

    def celda(r, nombre, crudo=False):
        c = enc.get(nombre)
        if not c:
            return ""
        v = hoja.cell(r, c).value
        return (str(v).strip() if v is not None else "") if crudo else _texto(v)

    temas_por_id = {t["id"]: t for t in temas}
    mols = {}
    for m in moleculas:
        mols.setdefault(_clave(m["nombre"]), m)
        mols.setdefault(m["id"], m)
        mols.setdefault(_clave(re.sub(r"\(.*?\)", "", m["nombre"])), m)

    carpeta_g = destino / "guias"
    rutas: dict[str, dict] = {}
    for r in range(3, hoja.max_row + 1):
        titulo = celda(r, "viaje")
        if not titulo:
            continue
        if _clave(celda(r, "activo") or "si") in ("no", "0", "false"):
            continue  # viaje en preparación (p. ej. faltan sus modelos)
        ruta = celda(r, "ruta") or "Química"
        rid = _clave(ruta)
        try:
            orden = float(celda(r, "orden").replace(",", "."))
        except ValueError:
            orden = 999
            avisos.append(f"Rutas, fila {r}: el orden de '{titulo}' no es un número; va al final.")

        experiencias = []
        for linea in re.split(r"[\r\n;]+", celda(r, "experiencias", crudo=True)):
            if not linea.strip():
                continue
            tipo, _, nombre = linea.partition(":")
            tipo, nombre = _clave(tipo), nombre.strip()
            if tipo == "tema" and _clave(nombre) in temas_por_id:
                experiencias.append({"tipo": "tema", "id": _clave(nombre), "nombre": temas_por_id[_clave(nombre)]["titulo"]})
            elif tipo in ("molecula", "mol") and (_clave(nombre) in mols or _clave(Path(nombre).stem) in mols):
                m = mols.get(_clave(nombre)) or mols[_clave(Path(nombre).stem)]
                experiencias.append({"tipo": "molecula", "id": m["id"], "nombre": m["nombre"]})
            else:
                avisos.append(f"Rutas, fila {r} ('{titulo}'): no encontré «{linea.strip()}» (usa «Tema: título» o «Molécula: nombre», exactos).")

        preguntas = []
        for i in range(1, 10):
            texto = celda(r, f"pregunta-{i}")
            if not texto:
                continue
            opciones = [o.strip() for o in re.split(r"[\r\n]+", celda(r, f"opciones-{i}", crudo=True)) if o.strip()]
            letra = celda(r, f"correcta-{i}").strip().upper()[:1]
            correcta = "ABCDEF".find(letra)
            if len(opciones) < 2 or not (0 <= correcta < len(opciones)):
                avisos.append(f"Rutas, fila {r} ('{titulo}'): la pregunta {i} necesita opciones (una por línea) y la letra correcta.")
                continue
            preguntas.append({"texto": texto, "opciones": opciones, "correcta": correcta,
                              "explicacion": celda(r, f"explicacion-{i}") or None})

        guia = None
        nombre_pdf = celda(r, "guia-pdf")
        if nombre_pdf:
            origen = CARPETA_GUIAS / Path(nombre_pdf).name
            if origen.is_file():
                carpeta_g.mkdir(exist_ok=True)
                shutil.copy2(origen, carpeta_g / origen.name)
                guia = f"ra/guias/{origen.name}"
            else:
                avisos.append(f"Rutas, fila {r} ('{titulo}'): no está el PDF ra/guias/{Path(nombre_pdf).name}.")

        if not experiencias:
            avisos.append(f"Rutas, fila {r} ('{titulo}'): no tiene experiencias válidas — se omite.")
            continue
        if not preguntas:
            avisos.append(f"Rutas, fila {r} ('{titulo}'): no tiene preguntas; se completará con un botón «Terminé».")

        ruta_d = rutas.setdefault(rid, {"id": rid, "nombre": ruta, "titulo": f"RA para aprender {ruta.lower()}", "viajes": []})
        vid = f"{rid}-{_clave(titulo)}"
        if any(v["id"] == vid for v in ruta_d["viajes"]):
            avisos.append(f"Rutas, fila {r}: el viaje '{titulo}' está repetido — se omite.")
            continue
        ruta_d["viajes"].append({
            "id": vid,
            "orden": orden,
            "titulo": titulo,
            "icono": _clave(celda(r, "icono")) or None,
            "intro": celda(r, "introduccion") or None,
            "experiencias": experiencias,
            "guia": guia,
            "preguntas": preguntas,
        })
    for ruta_d in rutas.values():
        ruta_d["viajes"].sort(key=lambda v: v["orden"])
    if rutas:
        print("   rutas: " + ", ".join(f"{r['nombre']} ({len(r['viajes'])} viajes)" for r in rutas.values()))
    return list(rutas.values())


def generar(salida: Path, avisos: list[str]) -> dict | None:
    if not EXCEL_RA.exists():
        return None
    print("\nRealidad Aumentada:")
    wb = load_workbook(EXCEL_RA, data_only=True)
    marcadores, guia = leer_marcadores(wb["Marcadores"], avisos)
    ws = wb["Temas"]

    destino = salida / "ra"
    destino.mkdir(parents=True, exist_ok=True)
    if WEB_RA.is_dir():
        for f in WEB_RA.iterdir():
            if f.is_file():
                shutil.copy2(f, destino / f.name)
    pub = Publicador(destino, avisos)

    encabezados = {_clave(_texto(ws.cell(1, c).value)): c for c in range(1, ws.max_column + 1) if ws.cell(1, c).value}
    col_marc = {
        _texto(ws.cell(1, c).value)[len("Marcador "):].strip().upper(): c
        for c in range(1, ws.max_column + 1)
        if _texto(ws.cell(1, c).value).lower().startswith("marcador ")
    }

    def celda(r, nombre):
        c = encabezados.get(nombre)
        return _texto(ws.cell(r, c).value) if c else ""

    temas, categorias, usados, ids = [], [], set(), set()
    for r in range(3, ws.max_row + 1):  # fila 2 = ejemplo
        titulo = celda(r, "tema")
        if not titulo:
            continue
        categoria = celda(r, "categoria") or "Otros"
        if categoria not in categorias:
            categorias.append(categoria)
        tid = _clave(titulo)
        if tid in ids:
            avisos.append(f"Temas, fila {r}: '{titulo}' está repetido — se omite.")
            continue

        modelos = []
        for mid, c in col_marc.items():
            valor = _texto(ws.cell(r, c).value)
            if not valor:
                continue
            if mid not in marcadores:
                avisos.append(f"Temas, fila {r}: el marcador '{mid}' no está en la hoja Marcadores.")
                continue
            nombre, archivo = separar_nombre(valor)
            if not archivo.lower().split("?")[0].endswith((".glb", ".gltf")):
                # Marcador sin modelo (ej. "Medio ácido"): muestra solo su nombre y sirve para combinar
                nombre = valor.split("|")[0].strip()
                modelos.append({"marcador": mid, "nombre": nombre, "archivo": None, "kb": 0, "animado": False})
                usados.add(mid)
                continue
            info = pub.modelo(archivo)
            if info:
                modelos.append({"marcador": mid, "nombre": nombre, **info})
                usados.add(mid)

        combinaciones = []
        for parte in re.split(r"[;\n]+", celda(r, "combinaciones")):
            if not parte.strip():
                continue
            m = PATRON_COMB.match(parte)
            if not m:
                avisos.append(f"Temas, fila {r}: no entiendo la combinación '{parte.strip()}' (usa A+B = archivo.glb).")
                continue
            ids_m = [x.strip().upper() for x in m.group(1).split("+")]
            faltan = [x for x in ids_m if x not in {mo["marcador"] for mo in modelos}]
            if faltan:
                avisos.append(f"Temas, fila {r}: la combinación usa {', '.join(faltan)} pero ese marcador no tiene modelo.")
                continue
            nombre, archivo = separar_nombre(m.group(2))
            info = pub.modelo(archivo)
            if info:
                combinaciones.append({"marcadores": ids_m, "nombre": nombre, **info})

        if not any(m["archivo"] for m in modelos) and not combinaciones:
            avisos.append(f"Temas, fila {r}: '{titulo}' no tiene ningún modelo — se omite.")
            continue

        def numero(nombre, defecto):
            try:
                return float(celda(r, nombre).replace(",", ".")) if celda(r, nombre) else defecto
            except ValueError:
                avisos.append(f"Temas, fila {r}: '{nombre}' no es un número; se usa {defecto}.")
                return defecto

        nobel = celda(r, "nobel-ano")
        ids.add(tid)
        temas.append({
            "id": tid,
            "categoria": categoria,
            "titulo": titulo,
            "descripcion": celda(r, "descripcion") or None,
            "nobel": int(float(nobel)) if nobel.replace(".", "").isdigit() else None,
            "info": leer_info(celda(r, "info"), avisos, titulo),
            "modelos": modelos,
            "combinaciones": combinaciones,
            "distancia": numero("distancia", 2.5),
            "escala": numero("escala", 1.0),
            "girar": _clave(celda(r, "girar") or "si") not in ("no", "0", "false"),
        })

    # Marcadores: imágenes y PDF
    carpeta_m = destino / "marcadores"
    carpeta_m.mkdir(exist_ok=True)
    lista_m = []
    for mid in sorted(marcadores, key=lambda x: (len(x), x)):
        m = dict(marcadores[mid])
        if m["tipo"] == "codigo":
            imagen_marcador_codigo(m["codigo"], mid, carpeta_m / f"{mid}.png")
            m["imagen"] = f"ra/marcadores/{mid}.png"
        else:
            datos, _ = obtener_archivo(m.pop("patronFuente"), "marcadores")
            if datos is None:
                avisos.append(f"No se encontró el patrón del marcador '{mid}'.")
                continue
            (carpeta_m / f"{mid}.patt").write_bytes(datos)
            m["patron"] = f"ra/marcadores/{mid}.patt"
            img_fuente = m.pop("imagenFuente", "")
            if img_fuente:
                datos_img, _ = obtener_archivo(img_fuente, "marcadores")
                if datos_img:
                    (carpeta_m / f"{mid}.png").write_bytes(datos_img)
                    m["imagen"] = f"ra/marcadores/{mid}.png"
        lista_m.append(m)

    if not guia:
        pdf = pdf_marcadores(lista_m, carpeta_m)
        guia = "ra/marcadores/guia_marcadores.pdf" if pdf else ""

    moleculas = leer_moleculas(wb, destino, avisos)
    rutas = leer_rutas(wb, destino, avisos, temas, moleculas)
    reacciones = leer_reacciones(wb, destino, avisos)
    biomoleculas = leer_biomoleculas(wb, destino, avisos)
    materiales = leer_materiales(wb, destino, avisos)

    ra = {
        "tipoCodigo": TIPO_CODIGO,
        "guia": guia or None,
        "marcadores": lista_m,
        "categorias": categorias,
        "temas": temas,
        "moleculas": moleculas,
        "rutas": rutas,
        "reacciones": reacciones,
        # en el paquete de la app van sin los puntos de referencia (solo los usa manos.html, desde biomoleculas.json)
        "biomoleculas": [{k: v for k, v in b.items() if k != "puntos"} for b in biomoleculas],
        "materiales": [{k: v for k, v in m.items() if k != "puntos"} for m in materiales],
    }
    # el visor de reacciones (reaccion.html) lee su propia lista
    (destino / "reacciones.json").write_text(json.dumps(reacciones, ensure_ascii=False), encoding="utf-8")
    (destino / "biomoleculas.json").write_text(json.dumps(biomoleculas, ensure_ascii=False), encoding="utf-8")
    (destino / "materiales.json").write_text(json.dumps(materiales, ensure_ascii=False), encoding="utf-8")
    (destino / "temas.json").write_text(json.dumps(ra, ensure_ascii=False), encoding="utf-8")
    total_kb = sum(v["kb"] for v in pub.hechos.values() if v)
    faltan_info = sorted({t["titulo"] for t in temas if not t["info"]})
    if faltan_info:
        print(f"   (sin texto de Info: {len(faltan_info)} temas)")
    print(f"✔ {len(temas)} temas de RA · {len([v for v in pub.hechos.values() if v])} modelos ({total_kb / 1024:.1f} MB en total)")
    return ra

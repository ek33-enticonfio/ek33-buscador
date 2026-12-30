"""Listas de precios de distribuidores y almacenes (Excel o CSV).

El equipo sube el archivo a la carpeta privada "listas" de Supabase Storage.
Cada noche el Buscador:
  1. toma los archivos nuevos de la carpeta,
  2. reconoce las columnas (UPC, precio, descripcion, marca, numero de parte, paquete),
  3. guarda los productos como una "tienda" llamada "Lista: <nombre del archivo>",
  4. y los mueve a "procesadas/", para no leerlos dos veces.
Despues el paso de Amazon y el de Keepa los cruzan igual que a las tiendas.

Los precios de un distribuidor son privados: nunca se imprimen en los registros.
"""
import csv
import io
import os
import re
import sys

import requests

from . import config
from .db import DB
from .textos import limpiar_upc, unidades_en_titulo

BUCKET = "listas"

# Nombres de columna que reconocemos (en minusculas, sin signos)
COLUMNAS = {
    "upc": ("upc", "upccode", "gtin", "ean", "barcode", "upcean", "itemupc", "unitupc", "codigodebarras"),
    "precio": ("price", "cost", "unitprice", "unitcost", "wholesale", "wholesaleprice", "yourprice",
               "dealerprice", "netprice", "precio", "costo", "each", "priceeach", "casepriceeach"),
    "titulo": ("description", "productname", "itemdescription", "title", "name", "product", "item",
               "descripcion", "producto"),
    "marca": ("brand", "brandname", "manufacturer", "mfr", "vendor", "marca"),
    "mpn": ("mpn", "partnumber", "mfrpart", "mfrpartnumber", "model", "modelnumber", "sku", "itemnumber",
            "item#", "numerodeparte"),
    "paquete": ("pack", "packsize", "casepack", "qty", "unitspercase", "innerpack", "paquete"),
}


def _clave(t: str) -> str:
    return re.sub(r"[^a-z0-9#]", "", str(t or "").lower())


def _mapear(encabezados: list[str]) -> dict[str, int]:
    claves = [_clave(h) for h in encabezados]
    mapa = {}
    for campo, nombres in COLUMNAS.items():
        for i, c in enumerate(claves):
            if c in nombres or any(c.startswith(n) for n in nombres if len(n) > 4):
                mapa.setdefault(campo, i)
    return mapa


def _num(v) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"\d[\d,]*\.?\d*", str(v))
    return float(m.group(0).replace(",", "")) if m else None


def _filas(nombre: str, contenido: bytes) -> list[list]:
    if nombre.lower().endswith((".xlsx", ".xlsm")):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        return [list(r) for r in ws.iter_rows(values_only=True)]
    texto = contenido.decode("utf-8-sig", errors="replace")
    delim = "\t" if texto[:2000].count("\t") > texto[:2000].count(",") else ","
    return list(csv.reader(io.StringIO(texto), delimiter=delim))


def leer_lista(nombre: str, contenido: bytes) -> list[dict]:
    """Convierte la lista en productos. Busca la fila de encabezados en las primeras 30 filas."""
    filas = _filas(nombre, contenido)
    inicio, mapa = None, {}
    for i, f in enumerate(filas[:30]):
        m = _mapear([str(x or "") for x in f])
        if "precio" in m and ("upc" in m or "mpn" in m) and "titulo" in m:
            inicio, mapa = i, m
            break
    if inicio is None:
        return []
    productos = []
    for f in filas[inicio + 1:]:
        def col(c):
            i = mapa.get(c)
            return f[i] if i is not None and i < len(f) else None
        precio = _num(col("precio"))
        titulo = str(col("titulo") or "").strip()
        if not precio or precio <= 0 or not titulo:
            continue
        mpn = str(col("mpn") or "").strip() or None
        paquete = int(_num(col("paquete")) or 0) or None
        productos.append({
            "sku_tienda": (mpn or str(col("upc") or "") or titulo)[:200],
            "url": None, "titulo": titulo[:500],
            "marca": (str(col("marca") or "").strip() or None),
            "upc": limpiar_upc(col("upc")), "mpn": mpn,
            "unidades_paquete": unidades_en_titulo(titulo) or 1,
            "categoria": f"caja de {paquete}" if paquete and paquete > 1 else None,
            "precio": round(precio, 2), "envio": 0.0, "en_stock": None, "en_liquidacion": False,
        })
    return productos


class Storage:
    def __init__(self):
        self.url = config.SUPABASE_URL.rstrip("/") + "/storage/v1"
        self.h = {"apikey": config.SUPABASE_SERVICE_KEY,
                  "Authorization": f"Bearer {config.SUPABASE_SERVICE_KEY}"}

    def asegurar_carpeta(self) -> bool:
        """Crea la carpeta privada 'listas' si no existe. Devuelve True si la creo."""
        r = requests.get(f"{self.url}/bucket/{BUCKET}", headers=self.h, timeout=60)
        if r.ok:
            return False
        requests.post(f"{self.url}/bucket", headers=self.h, timeout=60,
                      json={"id": BUCKET, "name": BUCKET, "public": False}).raise_for_status()
        return True

    def nuevos(self) -> list[str]:
        r = requests.post(f"{self.url}/object/list/{BUCKET}", headers=self.h, timeout=60,
                          json={"prefix": "", "limit": 100, "sortBy": {"column": "name", "order": "asc"}})
        r.raise_for_status()
        return [o["name"] for o in r.json()
                if o.get("id") and o["name"].lower().endswith((".csv", ".tsv", ".txt", ".xlsx", ".xlsm"))]

    def bajar(self, nombre: str) -> bytes:
        r = requests.get(f"{self.url}/object/{BUCKET}/{nombre}", headers=self.h, timeout=120)
        r.raise_for_status()
        return r.content

    def archivar(self, nombre: str) -> None:
        requests.post(f"{self.url}/object/move", headers=self.h, timeout=60, json={
            "bucketId": BUCKET, "sourceKey": nombre, "destinationKey": f"procesadas/{nombre}"}).raise_for_status()


def main() -> int:
    from .main import guardar_productos
    db, st = DB(), Storage()
    if st.asegurar_carpeta():
        print("Listas: carpeta privada 'listas' creada en Supabase Storage")
    try:
        archivos = st.nuevos()
    except requests.HTTPError as e:
        print(f"Listas: no se pudo leer la carpeta '{BUCKET}' ({e.response.status_code}); se salta")
        return 0
    for nombre in archivos:
        productos = leer_lista(nombre, st.bajar(nombre))
        tienda_nombre = "Lista: " + os.path.splitext(nombre)[0][:60]
        db.upsert("tiendas", {"nombre": tienda_nombre, "nicho": "Distribuidor", "fuente": "lista",
                              "activa": False, "cobra_impuesto": False,
                              "notas": "Lista de precios subida por el equipo"},
                  on_conflict="nombre", devolver=False)
        tienda = db.tienda(tienda_nombre)
        total = sum(guardar_productos(db, tienda, productos[i:i + 500]) for i in range(0, len(productos), 500))
        st.archivar(nombre)
        con_upc = sum(1 for p in productos if p["upc"])
        print(f"Listas: un archivo con {total} productos ({con_upc} con UPC) guardado"
              if total else "Listas: un archivo sin columnas reconocibles (falta UPC o precio); se archivo igual")
    if not archivos:
        print("Listas: no hay archivos nuevos")
    return 0


if __name__ == "__main__":
    sys.exit(main())

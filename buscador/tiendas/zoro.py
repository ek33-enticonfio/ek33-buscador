"""Zoro (zoro.com) - nicho Herramientas.

La web de Zoro tiene proteccion anti-robots (DataDome), asi que NO se lee la
web. El catalogo entra solo por el archivo de productos del programa de
afiliados de Zoro en CJ Affiliate, cuando CJ apruebe a EK33.

CJ entrega el archivo en formato "Google Shopping" (CSV/TSV, a veces .gz o
.zip) con columnas como: ID, TITLE, LINK, PRICE, SALE_PRICE, BRAND, GTIN,
MPN, AVAILABILITY, SHIPPING. Este lector acepta esos nombres en mayuscula o
minuscula y con o sin prefijo "g:".
"""
import csv
import gzip
import io
import re
import zipfile

from ..textos import limpiar_upc, unidades_en_titulo

NOMBRE = "Zoro"


def _abrir(contenido: bytes) -> str:
    if contenido[:2] == b"\x1f\x8b":
        contenido = gzip.decompress(contenido)
    elif contenido[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(contenido)) as z:
            contenido = z.read(z.namelist()[0])
    return contenido.decode("utf-8-sig", errors="replace")


def _precio(v: str | None) -> float | None:
    if not v:
        return None
    m = re.search(r"\d[\d,]*\.?\d*", v)
    return float(m.group(0).replace(",", "")) if m else None


def leer_archivo(contenido: bytes):
    """Lee el archivo de productos de CJ y devuelve productos (dict)."""
    texto = _abrir(contenido)
    primera = texto.splitlines()[0] if texto else ""
    delim = "\t" if primera.count("\t") > primera.count(",") else ","
    lector = csv.DictReader(io.StringIO(texto), delimiter=delim)
    for fila in lector:
        f = {re.sub(r"^g:", "", (k or "").strip().lower()): (v or "").strip() for k, v in fila.items()}
        titulo = f.get("title") or f.get("name")
        precio = _precio(f.get("sale_price")) or _precio(f.get("price"))
        if not titulo or precio is None:
            continue
        disp = (f.get("availability") or "").lower()
        envio = _precio(f.get("shipping")) or 0.0
        yield {
            "sku_tienda": f.get("id") or f.get("sku") or f.get("link"),
            "url": f.get("link") or f.get("buy_url"),
            "titulo": titulo,
            "marca": f.get("brand") or f.get("manufacturer") or None,
            "upc": limpiar_upc(f.get("gtin") or f.get("upc") or f.get("ean")),
            "mpn": f.get("mpn") or None,
            "unidades_paquete": unidades_en_titulo(titulo) or 1,
            "categoria": f.get("product_type") or f.get("google_product_category") or None,
            "precio": round(precio, 2),
            "envio": round(envio, 2),
            "en_stock": ("in stock" in disp or "in_stock" in disp) if disp else None,
            "en_liquidacion": "clearance" in (f.get("custom_label_0", "") + f.get("product_type", "")).lower(),
        }

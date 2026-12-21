"""Valley Vet Supply (valleyvet.com) - nicho Mascotas (caballos, ganado, aseo).

Fuente: sitemap publico + paginas de producto. Su robots.txt permite las
paginas de producto y bloquea carrito, cuenta, busqueda y filtros; eso se
respeta. Se va despacio (config.SEGUNDOS_ENTRE_PAGINAS) y sin iniciar sesion.
Si la tienda bloquea (403/429 repetidos), se detiene y se avisa: no se evita.
"""
import json
import re
import time
from xml.etree import ElementTree as ET

import requests
from bs4 import BeautifulSoup

from .. import config
from ..textos import limpiar_upc, unidades_en_titulo

NOMBRE = "Valley Vet"
BASE = "https://www.valleyvet.com"
SITEMAP = f"{BASE}/xmlsitemap.php"
_PROHIBIDO = ("/account.php", "/cart.php", "/checkout", "/finishorder.php", "/login.php",
              "/orderstatus.php", "/wishlist.php", "/search.php", "/admin/", "_bc_fsnf=1",
              "/thank-you", "/order-confirmation", "/remote.php", "/productimage.php")
_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}


class Bloqueado(Exception):
    """La tienda nos esta bloqueando: parar y avisar."""


def _sesion() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": config.USER_AGENT, "Accept-Language": "en-US"})
    return s


def permitido(url: str) -> bool:
    return url.startswith(BASE) and not any(p in url for p in _PROHIBIDO)


def _get(s: requests.Session, url: str) -> requests.Response:
    r = s.get(url, timeout=30)
    if r.status_code in (403, 429, 503):
        raise Bloqueado(f"{r.status_code} en {url}")
    return r


# ---------------------------------------------------------------- sitemap
def urls_de_productos(s: requests.Session | None = None) -> list[tuple[str, str | None]]:
    """Devuelve [(url, lastmod)] de los sitemaps de productos."""
    s = s or _sesion()
    raiz = ET.fromstring(_get(s, SITEMAP).content)
    hijos = [loc.text.strip() for loc in raiz.findall("sm:sitemap/sm:loc", _NS)]
    if not hijos:                       # sitemap plano
        hijos = [SITEMAP]
    salida = []
    for sm_url in hijos:
        if "type=products" not in sm_url and sm_url != SITEMAP:
            continue                    # solo productos (no categorias, marcas, paginas)
        time.sleep(config.SEGUNDOS_ENTRE_PAGINAS)
        xml = ET.fromstring(_get(s, sm_url).content)
        for u in xml.findall("sm:url", _NS):
            loc = u.findtext("sm:loc", default="", namespaces=_NS).strip()
            lm = u.findtext("sm:lastmod", default=None, namespaces=_NS)
            if loc and permitido(loc):
                salida.append((loc, lm))
    return salida


# --------------------------------------------------------- pagina producto
def _jsonld_productos(soup: BeautifulSoup) -> list[dict]:
    out = []
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data])
        for it in items:
            if isinstance(it, dict) and "Product" in str(it.get("@type", "")):
                out.append(it)
    return out


def _num(v) -> float | None:
    if v is None:
        return None
    m = re.search(r"\d[\d,]*\.?\d*", str(v))
    return float(m.group(0).replace(",", "")) if m else None


def leer_producto(html: str, url: str) -> dict | None:
    """Saca los datos del producto de una pagina. None si no es producto."""
    soup = BeautifulSoup(html, "lxml")
    prods = _jsonld_productos(soup)
    p = prods[0] if prods else {}

    titulo = p.get("name") or (soup.find("h1").get_text(strip=True) if soup.find("h1") else None)
    if not titulo:
        return None

    marca = p.get("brand")
    if isinstance(marca, dict):
        marca = marca.get("name")
    sku = p.get("sku")
    mpn = p.get("mpn")
    upc = next((p.get(k) for k in ("gtin12", "gtin13", "gtin14", "gtin", "upc") if p.get(k)), None)

    oferta = p.get("offers") or {}
    if isinstance(oferta, list):
        oferta = oferta[0] if oferta else {}
    if oferta.get("@type") == "AggregateOffer":
        precio = _num(oferta.get("lowPrice"))
    else:
        precio = _num(oferta.get("price"))
    disponibilidad = str(oferta.get("availability", ""))

    # Respaldo con las etiquetas que BigCommerce pone en la pagina
    def meta(prop):
        t = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"itemprop": prop})
        return t.get("content") if t else None

    precio = precio or _num(meta("product:price:amount")) or _num(meta("price"))
    if not upc:
        tag = soup.find(attrs={"data-product-upc": True})
        upc = tag["data-product-upc"] if tag else None
    if not upc:
        m = re.search(r"\bUPC[:\s#]*([0-9]{8,14})\b", soup.get_text(" ", strip=True))
        upc = m.group(1) if m else None
    if not sku:
        tag = soup.find(attrs={"data-product-sku": True})
        sku = tag["data-product-sku"] if tag else None
    if not marca:
        marca = meta("product:brand")

    if precio is None:
        return None

    migas = [a.get_text(strip=True) for a in soup.select("nav.breadcrumbs a, ol.breadcrumbs a")]
    texto = soup.get_text(" ", strip=True).lower()
    return {
        "sku_tienda": str(sku or url.rstrip("/").rsplit("/", 1)[-1]),
        "url": url,
        "titulo": titulo.strip(),
        "marca": (marca or "").strip() or None,
        "upc": limpiar_upc(upc),
        "mpn": (str(mpn).strip() if mpn else None),
        "unidades_paquete": unidades_en_titulo(titulo) or 1,
        "categoria": " > ".join(migas[1:]) if len(migas) > 1 else None,
        "precio": round(precio, 2),
        "envio": 0.0,                    # se ajusta cuando sepamos su politica de envio
        "en_stock": ("instock" in disponibilidad.lower()) if disponibilidad else ("out of stock" not in texto),
        "en_liquidacion": ("clearance" in texto[:5000]),
    }


def leer_paginas(urls: list[str], s: requests.Session | None = None):
    """Recorre las URLs despacio. Devuelve (url, producto|None, error|None)."""
    s = s or _sesion()
    bloqueos = 0
    for url in urls:
        if not permitido(url):
            yield url, None, "no permitido por robots.txt"
            continue
        try:
            r = _get(s, url)
            bloqueos = 0
            if r.status_code == 404:
                yield url, None, "404"
            else:
                yield url, leer_producto(r.text, url), None
        except Bloqueado as e:
            bloqueos += 1
            if bloqueos >= 3:
                raise                       # 3 bloqueos seguidos: parar y avisar
            yield url, None, str(e)
            time.sleep(60)
        except requests.RequestException as e:
            yield url, None, f"red: {e}"
        time.sleep(config.SEGUNDOS_ENTRE_PAGINAS)

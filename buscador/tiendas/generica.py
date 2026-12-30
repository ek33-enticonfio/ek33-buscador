"""Lector general para tiendas con sitemap publico y paginas de producto.

Sirve para cualquier tienda que:
  - declare su sitemap en robots.txt (o tenga /sitemap.xml), y
  - publique en cada pagina de producto los datos estandar de schema.org
    (JSON-LD "Product" con precio y GTIN/UPC).

Reglas de cortesia (encargo de Orlando):
  - Antes de cada pagina se consulta el robots.txt de la tienda; lo que
    prohibe no se visita.
  - Una pagina cada config.SEGUNDOS_ENTRE_PAGINAS (o mas, si la tienda pide
    Crawl-delay).
  - Sin iniciar sesion. User-Agent honesto que dice quienes somos.
  - Si la tienda bloquea (403/429/503) 3 veces seguidas, se detiene y se
    avisa. No se intenta evitar el bloqueo.
"""
import gzip
import json
import re
import time
from urllib import robotparser
from urllib.parse import urlparse
from xml.etree import ElementTree as ET

import requests
from bs4 import BeautifulSoup

from .. import config
from ..textos import limpiar_upc, unidades_en_titulo

_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
_NO_PRODUCTO = ("/category", "/categories", "/c/", "/brand", "/brands", "/blog", "/search",
                "/cart", "/account", "/login", "/pages/", "/collections/", "/help", "/about",
                "/store-", "/stores/", "/locations", "/careers", "/contact")


class Bloqueado(Exception):
    """La tienda nos esta bloqueando: parar y avisar."""


class Tienda:
    def __init__(self, base: str, sitemap: str | None = None):
        self.base = base.rstrip("/")
        self.host = urlparse(self.base).netloc
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": config.USER_AGENT, "Accept-Language": "en-US"})
        self.rp = robotparser.RobotFileParser()
        self.sitemap = sitemap
        self.pausa = config.SEGUNDOS_ENTRE_PAGINAS
        self.descartes: dict[str, int] = {}
        self.sitemaps_leidos = 0
        self._cargar_robots()

    # ------------------------------------------------------------ robots
    def _cargar_robots(self) -> None:
        r = self.s.get(self.base + "/robots.txt", timeout=30)
        if r.status_code in (403, 429, 503):
            raise Bloqueado(f"{r.status_code} en robots.txt")
        final = urlparse(r.url)
        if final.netloc and final.netloc != self.host:      # la tienda redirige a otro dominio suyo
            self.base = f"{final.scheme}://{final.netloc}"
            self.host = final.netloc
        texto = r.text if r.ok else ""
        self.rp.parse(texto.splitlines())
        demora = self.rp.crawl_delay(config.USER_AGENT) or self.rp.crawl_delay("*")
        if demora:
            self.pausa = max(self.pausa, float(demora))
        if not self.sitemap:
            encontrados = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", texto)
            self.sitemap = encontrados[0] if encontrados else self.base + "/sitemap.xml"

    def permitido(self, url: str) -> bool:
        host = urlparse(url).netloc
        mismo = host == self.host or host.removeprefix("www.") == self.host.removeprefix("www.")
        return mismo and self.rp.can_fetch(config.USER_AGENT, url)

    def _get(self, url: str) -> requests.Response:
        r = self.s.get(url, timeout=30)
        if r.status_code in (403, 429, 503):
            raise Bloqueado(f"{r.status_code} en {url}")
        return r

    # ----------------------------------------------------------- sitemap
    @staticmethod
    def _xml(contenido: bytes) -> ET.Element:
        if contenido[:2] == b"\x1f\x8b":
            contenido = gzip.decompress(contenido)
        return ET.fromstring(contenido)

    def urls_de_productos(self, limite: int = 200_000) -> list[tuple[str, str | None]]:
        """[(url, lastmod)] de los productos que el sitemap declara."""
        pendientes, vistos, salida = [self.sitemap], set(), []
        while pendientes and len(salida) < limite:
            sm = pendientes.pop(0)
            if sm in vistos:
                continue
            vistos.add(sm)
            self.sitemaps_leidos += 1
            time.sleep(self.pausa)
            raiz = self._xml(self._get(sm).content)
            hijos = [e.text.strip() for e in raiz.findall("sm:sitemap/sm:loc", _NS) if e.text]
            if hijos:
                prod = [h for h in hijos if "product" in h.lower()]
                # Si el indice separa productos, solo esos; si no, todos (se filtra por URL)
                pendientes.extend(prod or [h for h in hijos if not any(
                    k in h.lower() for k in ("categor", "brand", "blog", "page", "post", "image", "video"))])
                continue
            for u in raiz.findall("sm:url", _NS):
                loc = (u.findtext("sm:loc", default="", namespaces=_NS) or "").strip()
                if not loc:
                    continue
                if any(k in loc.lower() for k in _NO_PRODUCTO):
                    self.descartes["no parece producto"] = self.descartes.get("no parece producto", 0) + 1
                elif not self.permitido(loc):
                    self.descartes["robots/dominio"] = self.descartes.get("robots/dominio", 0) + 1
                else:
                    salida.append((loc, u.findtext("sm:lastmod", default=None, namespaces=_NS)))
        return salida[:limite]

    # ------------------------------------------------------- paginas
    def leer_paginas(self, urls: list[str]):
        """Recorre las URLs despacio. Devuelve (url, producto|None, error|None)."""
        bloqueos = 0
        for url in urls:
            if not self.permitido(url):
                yield url, None, "prohibido por robots.txt"
                continue
            try:
                r = self._get(url)
                bloqueos = 0
                if r.status_code >= 400:
                    yield url, None, str(r.status_code)
                else:
                    prod = leer_producto(r.text, url)
                    es_shopify = "/products/" in url and "shopify" in r.text[:200000].lower()
                    if es_shopify and (prod is None or not prod.get("upc")):
                        prod = self._shopify(url) or prod      # Shopify trae el codigo de barras en .js
                    yield url, prod, None
            except Bloqueado as e:
                bloqueos += 1
                if bloqueos >= 3:
                    raise
                yield url, None, str(e)
                time.sleep(60)
            except requests.RequestException as e:
                yield url, None, f"red: {type(e).__name__}"
            time.sleep(self.pausa)


    def _shopify(self, url: str) -> dict | None:
        """Tiendas Shopify: datos publicos del producto en <url>.js (precio, codigo de barras)."""
        js = url.split("?")[0].rstrip("/") + ".js"
        if not self.permitido(js):
            return None
        time.sleep(self.pausa)
        r = self._get(js)
        if r.status_code >= 400:
            return None
        try:
            return leer_shopify(r.json(), url)
        except ValueError:
            return None


def leer_shopify(d: dict, url: str) -> dict | None:
    variantes = d.get("variants") or []
    v = next((x for x in variantes if x.get("barcode")), variantes[0] if variantes else None)
    if not v or not d.get("title"):
        return None
    precio = (v.get("price") or 0) / 100
    if precio <= 0:
        return None
    titulo = d["title"] + (f" - {v['title']}" if v.get("title") and v["title"] != "Default Title" else "")
    return {
        "sku_tienda": str(v.get("sku") or v.get("id"))[:200], "url": url, "titulo": titulo[:500],
        "marca": d.get("vendor") or None, "upc": limpiar_upc(v.get("barcode")),
        "mpn": v.get("sku") or None, "unidades_paquete": unidades_en_titulo(titulo) or 1,
        "categoria": d.get("type") or None, "precio": round(precio, 2), "envio": 0.0,
        "en_stock": bool(v.get("available")), "en_liquidacion": False,
    }


# --------------------------------------------------- pagina de producto
def _jsonld_productos(soup: BeautifulSoup) -> list[dict]:
    out = []
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        pila = data if isinstance(data, list) else [data]
        while pila:
            it = pila.pop(0)
            if not isinstance(it, dict):
                continue
            if "@graph" in it:
                pila.extend(it["@graph"])
            tipo = it.get("@type", "")
            tipo = tipo if isinstance(tipo, str) else " ".join(map(str, tipo))
            if "ProductGroup" in tipo:
                variantes = it.get("hasVariant", []) or []
                for v in variantes:              # las variantes heredan marca del grupo
                    if isinstance(v, dict) and not v.get("brand") and it.get("brand"):
                        v["brand"] = it["brand"]
                pila.extend(variantes)
                if not variantes:
                    out.append(it)
            elif "Product" in tipo:
                out.append(it)
    return out


def _num(v) -> float | None:
    if v is None:
        return None
    m = re.search(r"\d[\d,]*\.?\d*", str(v))
    return float(m.group(0).replace(",", "")) if m else None


def leer_producto(html: str, url: str) -> dict | None:
    """Datos del producto de una pagina. None si no es producto o no hay precio."""
    soup = BeautifulSoup(html, "lxml")
    prods = _jsonld_productos(soup)
    # Si hay varias variantes, se toma la primera que tenga GTIN
    p = next((x for x in prods if any(x.get(k) for k in ("gtin12", "gtin13", "gtin14", "gtin", "upc"))),
             prods[0] if prods else {})

    titulo = p.get("name") or (soup.find("h1").get_text(strip=True) if soup.find("h1") else None)
    if not titulo:
        return None
    marca = p.get("brand")
    if isinstance(marca, dict):
        marca = marca.get("name")
    elif isinstance(marca, list) and marca:
        marca = marca[0].get("name") if isinstance(marca[0], dict) else marca[0]
    sku = p.get("sku") or p.get("productID")
    mpn = p.get("mpn")
    upc = next((p.get(k) for k in ("gtin12", "gtin13", "gtin14", "gtin", "upc") if p.get(k)), None)

    oferta = p.get("offers") or {}
    if isinstance(oferta, list):
        oferta = oferta[0] if oferta else {}
    precio = _num(oferta.get("lowPrice") if oferta.get("@type") == "AggregateOffer" else oferta.get("price"))
    if precio is None and isinstance(oferta.get("priceSpecification"), dict):
        precio = _num(oferta["priceSpecification"].get("price"))
    disponibilidad = str(oferta.get("availability", ""))

    def meta(prop):
        t = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"itemprop": prop})
        return t.get("content") if t else None

    precio = precio or _num(meta("product:price:amount")) or _num(meta("price"))
    if not upc:
        tag = soup.find(attrs={"data-product-upc": True}) or soup.find(attrs={"itemprop": "gtin12"})
        upc = (tag.get("data-product-upc") or tag.get("content") or tag.get_text(strip=True)) if tag else None
    if not upc:
        m = re.search(r"\b(?:UPC|GTIN)\b[^0-9]{0,20}([0-9]{11,14})\b", soup.get_text(" ", strip=True))
        upc = m.group(1) if m else None
    if not marca:
        marca = meta("product:brand")
    if precio is None or precio <= 0:
        return None

    migas = [a.get_text(strip=True) for a in soup.select(
        "nav.breadcrumbs a, ol.breadcrumbs a, .breadcrumb a, [class*=breadcrumb] a")]
    texto = soup.get_text(" ", strip=True).lower()
    return {
        "sku_tienda": str(sku or url.rstrip("/").rsplit("/", 1)[-1])[:200],
        "url": url,
        "titulo": titulo.strip()[:500],
        "marca": (str(marca).strip() or None) if marca else None,
        "upc": limpiar_upc(upc),
        "mpn": (str(mpn).strip() if mpn else None),
        "unidades_paquete": unidades_en_titulo(titulo) or 1,
        "categoria": " > ".join(migas[1:])[:300] if len(migas) > 1 else None,
        "precio": round(precio, 2),
        "envio": 0.0,
        "en_stock": ("instock" in disponibilidad.lower().replace("_", "")) if disponibilidad
                    else ("out of stock" not in texto),
        "en_liquidacion": ("clearance" in texto[:5000]),
    }

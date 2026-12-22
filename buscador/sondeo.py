"""Sondeo de tiendas: ¿se puede leer su catalogo sin cuenta ni aprobacion?

Para cada tienda hace POCAS peticiones, despacio y con un User-Agent honesto:
  1. robots.txt (y si prohibe todo a cualquier robot)
  2. el primer sitemap que declara
  3. una pagina de producto sacada del sitemap
y mira si la pagina trae precio y UPC/GTIN. No evita bloqueos: si una tienda
responde 403/429 se anota como "bloquea" y se pasa a la siguiente.
"""
import json
import re
import sys
import time
from urllib.parse import urljoin
from xml.etree import ElementTree as ET

import requests
from bs4 import BeautifulSoup

from . import config

TIENDAS = {
    "Acme Tools": "https://www.acmetools.com",
    "Toolbarn": "https://www.toolbarn.com",
    "Northern Tool": "https://www.northerntool.com",
    "Ohio Power Tool": "https://www.ohiopowertool.com",
    "Global Industrial": "https://www.globalindustrial.com",
    "SupplyHouse": "https://www.supplyhouse.com",
    "PexUniverse": "https://www.pexuniverse.com",
    "Leslie's": "https://lesliespool.com",
    "InTheSwim": "https://www.intheswim.com",
    "MatterHackers": "https://www.matterhackers.com",
    "Printed Solid": "https://www.printedsolid.com",
    "Jeffers": "https://www.jefferspet.com",
    "Tractor Supply": "https://www.tractorsupply.com",
    "Chewy": "https://www.chewy.com",
    "B&H Photo": "https://www.bhphotovideo.com",
    "Adorama": "https://www.adorama.com",
    "Jameco": "https://www.jameco.com",
    "Vitacost": "https://www.vitacost.com",
    "Swanson": "https://www.swansonvitamins.com",
    "iHerb": "https://www.iherb.com",
    "Vitamin Shoppe": "https://www.vitaminshoppe.com",
    "Bodybuilding.com": "https://www.bodybuilding.com",
    "Heartland Vet Supply": "https://www.heartlandvetsupply.com",
}
NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
PAUSA = 3


def _get(s, url):
    time.sleep(PAUSA)
    return s.get(url, timeout=25, allow_redirects=True)


def _prohibe_todo(robots: str) -> bool:
    grupo, todo = False, False
    for linea in robots.splitlines():
        l = linea.split("#")[0].strip().lower()
        if l.startswith("user-agent:"):
            grupo = l.split(":", 1)[1].strip() == "*"
        elif grupo and l.replace(" ", "") == "disallow:/":
            todo = True
    return todo


def _locs(xml_bytes):
    raiz = ET.fromstring(xml_bytes)
    hijos = [e.text.strip() for e in raiz.findall("sm:sitemap/sm:loc", NS) if e.text]
    urls = [e.text.strip() for e in raiz.findall("sm:url/sm:loc", NS) if e.text]
    return hijos, urls


def _parece_producto(url: str) -> bool:
    u = url.lower()
    return any(k in u for k in ("/p/", "/product", "/i/", "/pd/", "/item", "-p-", "/dp/", ".html", "/sku")) \
        and not any(k in u for k in ("/category", "/c/", "/brand", "/blog", "/search"))


def sondear(nombre: str, base: str, s: requests.Session) -> dict:
    r = {"tienda": nombre, "robots": None, "sitemap": None, "producto": None,
         "precio": False, "upc": False, "veredicto": ""}
    try:
        rb = _get(s, base + "/robots.txt")
        r["robots"] = rb.status_code
        if rb.status_code in (403, 429, 503):
            r["veredicto"] = "bloquea"
            return r
        robots = rb.text if rb.ok else ""
        if _prohibe_todo(robots):
            r["veredicto"] = "robots.txt prohibe todo"
            return r
        sitemaps = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", robots) or [base + "/sitemap.xml"]
        sm = _get(s, sitemaps[0])
        r["sitemap"] = sm.status_code
        if sm.status_code in (403, 429, 503):
            r["veredicto"] = "bloquea el sitemap"
            return r
        if not sm.ok:
            r["veredicto"] = "sin sitemap accesible"
            return r
        hijos, urls = _locs(sm.content)
        intentos = 0
        while not urls and hijos and intentos < 3:
            prod = [h for h in hijos if "product" in h.lower()] or hijos
            sm2 = _get(s, prod[0])
            intentos += 1
            if sm2.status_code in (403, 429, 503):
                r["veredicto"] = "bloquea el sitemap"
                return r
            hijos, urls = _locs(sm2.content) if sm2.ok else ([], [])
        candidatas = [u for u in urls if _parece_producto(u)] or urls
        if not candidatas:
            r["veredicto"] = "sitemap sin productos"
            return r
        pg = _get(s, candidatas[len(candidatas) // 2])
        r["producto"] = pg.status_code
        if pg.status_code in (403, 429, 503):
            r["veredicto"] = "bloquea las paginas de producto"
            return r
        if not pg.ok:
            r["veredicto"] = f"pagina de producto {pg.status_code}"
            return r
        soup = BeautifulSoup(pg.text, "lxml")
        texto = pg.text
        for tag in soup.find_all("script", type="application/ld+json"):
            t = tag.string or ""
            if '"price"' in t or '"lowPrice"' in t:
                r["precio"] = True
            if re.search(r'"gtin(8|12|13|14)?"\s*:\s*"\d{8,14}"', t) or '"upc"' in t.lower():
                r["upc"] = True
        if not r["precio"]:
            r["precio"] = bool(soup.find("meta", attrs={"property": "product:price:amount"}) or
                               soup.find(attrs={"itemprop": "price"}))
        if not r["upc"]:
            r["upc"] = bool(re.search(r"\b(UPC|GTIN)\b[^0-9]{0,20}\d{11,14}", texto))
        if r["precio"] and r["upc"]:
            r["veredicto"] = "SIRVE: precio + UPC"
        elif r["precio"]:
            r["veredicto"] = "a medias: precio sin UPC"
        else:
            r["veredicto"] = "no se ve el precio (carga con JavaScript)"
    except Exception as e:  # noqa: BLE001
        r["veredicto"] = f"error: {type(e).__name__}"
    return r


def main() -> int:
    s = requests.Session()
    s.headers.update({"User-Agent": config.USER_AGENT, "Accept-Language": "en-US"})
    filas = []
    for nombre, base in TIENDAS.items():
        f = sondear(nombre, base, s)
        filas.append(f)
        print(f"SONDEO | {f['tienda']} | robots {f['robots']} | sitemap {f['sitemap']} | "
              f"producto {f['producto']} | precio {f['precio']} | upc {f['upc']} | {f['veredicto']}",
              flush=True)
    print("SONDEO_JSON " + json.dumps(filas))
    return 0


if __name__ == "__main__":
    sys.exit(main())

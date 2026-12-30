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

# Primera ronda (21-dic): 23 tiendas. Segunda ronda (30-dic): lista grande por nicho.
# Tercera ronda (30-dic): distribuidores que Jesus ya verifico como REAL en "Agente – Distribuidores"
# (no se incluyen los de "Distribuidores descartados").
DISTRIBUIDORES_REAL = {
    "Meyer Distributing": "https://www.meyerdistributing.com", "JC Sales": "https://www.jcsalesweb.com",
    "GJ Parts and More": "https://gjparts.com", "FCP Euro": "https://www.fcpeuro.com",
    "Imperial Brady": "https://www.imperialbrady.com", "PiShop.us": "https://www.pishop.us",
    "Arduino Store USA": "https://store-usa.arduino.cc", "Flytec Computers": "https://flyteccomputers.com",
    "DoubleRadius": "https://shopdoubleradius.com", "WAV Online": "https://www.wavonline.com",
    "Streakwave": "https://www.streakwave.com", "Intcomex": "https://www.intcomex.com",
    "First Alert Store": "https://www.firstalertstore.com", "MEDCO Tools": "https://www.medcocorp.com",
    "Notions Marketing": "https://www.notionsmarketing.com", "Emery Jensen": "https://emeryjensendistribution.com",
    "RS Americas": "https://us.rs-online.com", "United Refrigeration": "https://www.uri.com",
    "Bradley Caldwell": "https://www.bradleycaldwell.com", "TME US": "https://www.tme.com",
    "Neuco": "https://www.neuco.com", "Arrow": "https://www.arrow.com",
    "SCP Pool": "https://www.scppool.com", "Poolweb": "https://www.poolweb.com",
    "Rokland": "https://store.rokland.com", "Onlinecomponents": "https://www.onlinecomponents.com",
    "Micro Swiss": "https://store.micro-swiss.com", "Snapmaker": "https://www.snapmaker.com",
    "GL.iNet Store": "https://store.gl-inet.com", "Slice Engineering": "https://www.sliceengineering.com",
    "DFRobot": "https://www.dfrobot.com", "Larson Company": "https://www.galarson.com",
    "Digilent": "https://digilent.com", "Technimark": "https://technimark-inc.com",
    "CPS Products": "https://www.cpsproducts.com", "Poolmaster": "https://www.poolmaster.com",
    "Vampire Tools": "https://www.vampiretools.com", "Hagen": "https://hagen.com",
    "Water Tech (Pool Blaster)": "https://watertechcorp.com", "Teakhaus": "https://teakhaus.com",
    "E3D": "https://e3d-online.com", "Bosch Tools": "https://www.boschtools.com",
    "Shoppex": "https://shoppexcorp.com", "Upsell Wholesale": "https://upsellwholesale.com",
    "CWR Distribution": "https://cwrdistribution.com", "Choice Wholesale": "https://choicewholesalellc.com",
}

TIENDAS = {
    # --- Herramientas e industrial
    "ToolNut": "https://www.toolnut.com", "ToolUp": "https://www.toolup.com",
    "CPO Outlets": "https://www.cpooutlets.com", "Rockler": "https://www.rockler.com",
    "Woodcraft": "https://www.woodcraft.com", "Harbor Freight": "https://www.harborfreight.com",
    "MSC Direct": "https://www.mscdirect.com", "Grainger": "https://www.grainger.com",
    "Fastenal": "https://www.fastenal.com", "Tooltopia": "https://www.tooltopia.com",
    "Contractors Direct": "https://www.contractorsdirect.com", "Tools Plus": "https://www.tools-plus.com",
    "Coastal Tool": "https://www.coastaltool.com", "Industrial Supply (KBC)": "https://www.kbctools.com",
    "Hillman / Ace (Ace Hardware)": "https://www.acehardware.com", "Do it Best": "https://www.doitbest.com",
    "True Value": "https://www.truevalue.com", "Menards": "https://www.menards.com",
    "Lee Valley": "https://www.leevalley.com", "Eastwood": "https://www.eastwood.com",
    # --- Electronica
    "SparkFun": "https://www.sparkfun.com", "Adafruit": "https://www.adafruit.com",
    "DigiKey": "https://www.digikey.com", "Mouser": "https://www.mouser.com",
    "Newark": "https://www.newark.com", "All Electronics": "https://www.allelectronics.com",
    "Parts Express": "https://www.parts-express.com", "Monoprice": "https://www.monoprice.com",
    "Crutchfield": "https://www.crutchfield.com", "Micro Center": "https://www.microcenter.com",
    "Newegg": "https://www.newegg.com", "Abt": "https://www.abt.com",
    "World Wide Stereo": "https://www.worldwidestereo.com", "Electronic Express": "https://www.electronicexpress.com",
    "Full Compass": "https://www.fullcompass.com", "Sweetwater": "https://www.sweetwater.com",
    # --- HVAC, plomeria, repuestos de electrodomesticos, filtros
    "Build.com": "https://www.build.com", "PlumbersStock": "https://www.plumbersstock.com",
    "HVACDirect": "https://hvacdirect.com", "Sylvane": "https://www.sylvane.com",
    "PlumbingSupply.com": "https://www.plumbingsupply.com", "eFilters": "https://www.efilters.net",
    "Filterbuy": "https://filterbuy.com", "Discount Filters": "https://www.discountfilters.com",
    "Faucet Depot": "https://www.faucetdepot.com", "Ferguson": "https://www.ferguson.com",
    "RepairClinic": "https://www.repairclinic.com", "AppliancePartsPros": "https://www.appliancepartspros.com",
    "PartSelect": "https://www.partselect.com", "Plumbing Overstock": "https://www.plumbingoverstock.com",
    # --- Piscina
    "PoolSupplyWorld": "https://www.poolsupplyworld.com", "PoolSupplies.com": "https://www.poolsupplies.com",
    "Doheny's": "https://www.doheny.com", "Pool Supply Unlimited": "https://www.poolsupplyunlimited.com",
    "PoolZoom": "https://www.poolzoom.com", "INYO Pools": "https://www.inyopools.com",
    "Pool and Spa": "https://www.poolandspa.com", "Pool Supplies Superstore": "https://www.poolsuppliessuperstore.com",
    # --- Impresion 3D
    "Atomic Filament": "https://atomicfilament.com", "Proto-pasta": "https://www.proto-pasta.com",
    "Polymaker": "https://us.polymaker.com", "Elegoo": "https://us.elegoo.com",
    "Anycubic": "https://store.anycubic.com", "Creality": "https://store.creality.com",
    "Bambu Lab": "https://us.store.bambulab.com", "Filament One": "https://www.filamentone.com",
    "3D Universe": "https://shop3duniverse.com", "Push Plastic": "https://www.pushplastic.com",
    # --- Mascotas, caballos y granja (sin comida ni medicinas)
    "Petco": "https://www.petco.com", "PetSmart": "https://www.petsmart.com",
    "EntirelyPets": "https://www.entirelypets.com", "PetMountain": "https://www.petmountain.com",
    "Revival Animal Health": "https://www.revivalanimal.com", "State Line Tack": "https://www.statelinetack.com",
    "Dover Saddlery": "https://www.doversaddlery.com", "SmartPak": "https://www.smartpakequine.com",
    "FarmTek": "https://www.farmtek.com", "Premier 1 Supplies": "https://www.premier1supplies.com",
    "KV Vet Supply": "https://www.kvsupply.com", "Nasco Farm & Ranch": "https://www.enasco.com",
    "Hamilton Products": "https://www.hamiltonproducts.com", "Chicken Supply (Strombergs)": "https://www.strombergschickens.com",
    "Big Dee's Tack": "https://www.bigdweb.com", "PetEdge": "https://www.petedge.com",
    # --- Hogar y patio
    "BJ's": "https://www.bjs.com", "Kohl's": "https://www.kohls.com",
    "Bed Bath & Beyond": "https://www.bedbathandbeyond.com", "QVC": "https://www.qvc.com",
    "HSN": "https://www.hsn.com", "Gardener's Supply": "https://www.gardeners.com",
    "Plow & Hearth": "https://www.plowhearth.com", "Lamps Plus": "https://www.lampsplus.com",
    "Hayneedle (Walmart)": "https://www.hayneedle.com", "Kitchen Collection": "https://www.kitchencollection.com",
    "Sur La Table": "https://www.surlatable.com", "Webstaurant": "https://www.webstaurantstore.com",
    "KaTom": "https://www.katom.com", "Restaurant Depot": "https://www.restaurantdepot.com",
    # --- Suplementos y salud
    "GNC": "https://www.gnc.com", "LuckyVitamin": "https://www.luckyvitamin.com",
    "Puritan's Pride": "https://www.puritan.com", "A1Supplements": "https://www.a1supplements.com",
    "Allstar Health": "https://www.allstarhealth.com", "eVitamins": "https://www.evitamins.com",
    "Piping Rock": "https://www.pipingrock.com", "Netrition": "https://www.netrition.com",
    "Muscle & Strength": "https://www.muscleandstrength.com", "Supplement Hunt": "https://supplementhunt.com",
    "Walgreens": "https://www.walgreens.com", "CVS": "https://www.cvs.com",
    "Ulta": "https://www.ulta.com", "Sally Beauty": "https://www.sallybeauty.com",
    "Dermstore": "https://www.dermstore.com", "Beautylish": "https://www.beautylish.com",
    "Kroger": "https://www.kroger.com", "Meijer": "https://www.meijer.com",
    # --- Oficina
    "Staples": "https://www.staples.com", "Office Depot": "https://www.officedepot.com",
    "Quill": "https://www.quill.com", "Shoplet": "https://www.shoplet.com",
    # --- Autopartes y motor
    "AutoZone": "https://www.autozone.com", "Advance Auto Parts": "https://shop.advanceautoparts.com",
    "O'Reilly": "https://www.oreillyauto.com", "CarParts.com": "https://www.carparts.com",
    "Summit Racing": "https://www.summitracing.com", "JEGS": "https://www.jegs.com",
    "Partzilla": "https://www.partzilla.com", "Jack's Small Engines": "https://www.jackssmallengines.com",
    # --- Deportes, camping y juguetes
    "Sportsman's Warehouse": "https://www.sportsmans.com", "Scheels": "https://www.scheels.com",
    "Camping World": "https://www.campingworld.com", "Academy": "https://www.academy.com",
    "Fat Brain Toys": "https://www.fatbraintoys.com", "Learning Express": "https://learningexpress.com",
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
        sitemaps.sort(key=lambda u: 0 if "product" in u.lower() else 1)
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
    parte, partes = (int(x) for x in (sys.argv[1] if len(sys.argv) > 1 else "0/1").split("/"))
    s = requests.Session()
    s.headers.update({"User-Agent": config.USER_AGENT, "Accept-Language": "en-US"})
    filas = []
    fuente = DISTRIBUIDORES_REAL if (len(sys.argv) > 2 and sys.argv[2] == "distribuidores") else TIENDAS
    lista = [kv for i, kv in enumerate(fuente.items()) if i % partes == parte]
    for nombre, base in lista:
        f = sondear(nombre, base, s)
        filas.append(f)
        print(f"SONDEO | {f['tienda']} | robots {f['robots']} | sitemap {f['sitemap']} | "
              f"producto {f['producto']} | precio {f['precio']} | upc {f['upc']} | {f['veredicto']}",
              flush=True)
    print("SONDEO_JSON " + json.dumps(filas))
    return 0


if __name__ == "__main__":
    sys.exit(main())

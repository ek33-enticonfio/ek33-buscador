"""Corrida del Buscador.

Uso:
  python -m buscador.main sitemap  --tienda "Valley Vet"      # llena la cola de paginas
  python -m buscador.main catalogo --tienda "Valley Vet"      # lee N paginas de la cola
  python -m buscador.main zoro --archivo feed.csv.gz          # carga el archivo de CJ
  python -m buscador.main amazon --max 400                    # primer filtro (SP-API)
  python -m buscador.main keepa --max 200                     # segundo filtro + ganadores
"""
import argparse
import datetime as dt
import sys

from . import config
from .db import DB
from .reglas import Candidato, evaluar, pasa_primer_filtro
from .textos import es_comida_o_medicina, es_hazmat, upc_12


def _hoy() -> str:
    return dt.date.today().isoformat()


def guardar_productos(db: DB, tienda: dict, productos: list[dict]) -> int:
    """Guarda productos y su precio de hoy. Devuelve cuantos guardo."""
    if not productos:
        return 0
    ahora = dt.datetime.now(dt.timezone.utc).isoformat()
    filas = []
    for p in productos:
        excl = tienda.get("excluir_comida_medicina") and es_comida_o_medicina(p["titulo"], p.get("categoria"))
        filas.append({
            "tienda_id": tienda["id"], "sku_tienda": p["sku_tienda"], "url": p["url"],
            "titulo": p["titulo"], "marca": p.get("marca"), "upc": p.get("upc"), "mpn": p.get("mpn"),
            "unidades_paquete": p.get("unidades_paquete") or 1, "categoria": p.get("categoria"),
            "excluido": bool(excl), "motivo_exclusion": "comida o medicina" if excl else None,
            "ultima_vez": ahora,
        })
    guardados = db.upsert("productos_tienda", filas, on_conflict="tienda_id,sku_tienda")
    ids = {g["sku_tienda"]: g["id"] for g in guardados}
    precios = [{
        "producto_tienda_id": ids[p["sku_tienda"]], "fecha": _hoy(), "precio": p["precio"],
        "envio": p.get("envio") or 0, "en_stock": p.get("en_stock"),
        "en_liquidacion": bool(p.get("en_liquidacion")),
    } for p in productos if p["sku_tienda"] in ids]
    db.upsert("precios_tienda", precios, on_conflict="producto_tienda_id,fecha", devolver=False)
    return len(guardados)


# ------------------------------------------------------------- tiendas
def cmd_sitemap(db: DB, nombre: str) -> None:
    from .tiendas import valleyvet
    tienda = db.tienda(nombre)
    urls = valleyvet.urls_de_productos()
    for i in range(0, len(urls), 500):
        db.upsert("cola_urls", [{"tienda_id": tienda["id"], "url": u, "lastmod": lm}
                                for u, lm in urls[i:i + 500]],
                  on_conflict="tienda_id,url", devolver=False)
    print(f"{nombre}: {len(urls)} paginas de producto en la cola")


def cmd_catalogo(db: DB, nombre: str, maximo: int | None) -> None:
    from .tiendas import valleyvet
    tienda = db.tienda(nombre)
    n = maximo or tienda.get("paginas_por_noche") or 600
    cola = db.select("cola_urls", {"tienda_id": f"eq.{tienda['id']}", "select": "id,url",
                                   "order": "ultima_visita.asc.nullsfirst", "limit": n})
    corrida = db.insert("corridas", {"tienda_id": tienda["id"]})
    lote, revisados, errores = [], 0, []
    try:
        for url, prod, err in valleyvet.leer_paginas([c["url"] for c in cola]):
            revisados += 1
            estado = "error" if err else ("ok" if prod else "no_producto")
            db.update("cola_urls", {"tienda_id": f"eq.{tienda['id']}", "url": f"eq.{url}"},
                      {"ultima_visita": dt.datetime.now(dt.timezone.utc).isoformat(), "estado": estado})
            if err:
                errores.append(err)
            if prod:
                lote.append(prod)
            if len(lote) >= 50:
                guardar_productos(db, tienda, lote)
                lote = []
    except valleyvet.Bloqueado as e:
        errores.append(f"BLOQUEADO, se detuvo: {e}")
    finally:
        guardar_productos(db, tienda, lote)
        db.update("corridas", {"id": f"eq.{corrida['id']}"}, {
            "fin": dt.datetime.now(dt.timezone.utc).isoformat(),
            "productos_revisados": revisados, "errores": "; ".join(errores[:20]) or None})
    print(f"{nombre}: {revisados} paginas revisadas, {len(errores)} errores")


def cmd_zoro(db: DB, archivo: str) -> None:
    from .tiendas import zoro
    tienda = db.tienda(zoro.NOMBRE)
    with open(archivo, "rb") as f:
        productos = list(zoro.leer_archivo(f.read()))
    total = sum(guardar_productos(db, tienda, productos[i:i + 500]) for i in range(0, len(productos), 500))
    print(f"Zoro: {total} productos cargados")


# ------------------------------------------------------- primer filtro
def cmd_amazon(db: DB, maximo: int) -> None:
    """Busca en Amazon los productos con UPC que aun no estan pareados."""
    from .amazon import SPAPI
    api = SPAPI()
    pendientes = db.select("productos_tienda", {
        "select": "id,upc,titulo,unidades_paquete,tienda_id,coincidencias(id)",
        "upc": "not.is.null", "excluido": "is.false", "coincidencias": "is.null",
        "order": "ultima_vez.desc", "limit": maximo})
    for i in range(0, len(pendientes), 20):
        grupo = pendientes[i:i + 20]
        encontrados = api.buscar_por_upc([upc_12(p["upc"]) for p in grupo])
        for p in grupo:
            for item in encontrados.get(p["upc"], []):
                asin = item["asin"]
                ofe = api.ofertas(asin)
                fees = api.comisiones(asin, ofe["buy_box"]) if ofe["buy_box"] else {}
                db.upsert("amazon_productos", {**item, "upc": p["upc"], **ofe, **fees,
                          "actualizado": dt.datetime.now(dt.timezone.utc).isoformat()},
                          on_conflict="asin", devolver=False)
                paquete_ok = None if item.get("unidades_paquete") is None else \
                    item["unidades_paquete"] == (p.get("unidades_paquete") or 1)
                db.upsert("coincidencias", {"producto_tienda_id": p["id"], "asin": asin,
                          "metodo": "upc", "paquete_ok": paquete_ok},
                          on_conflict="producto_tienda_id,asin", devolver=False)
    print(f"Amazon: {len(pendientes)} productos buscados por UPC")


# ---------------------------------------------- segundo filtro y ganadores
def cmd_keepa(db: DB, maximo: int) -> None:
    from .amazon import SPAPI
    from .keepa import Keepa
    kp, api = Keepa(), SPAPI()
    filas = db.select("coincidencias", {"select": (
        "producto_tienda_id,asin,paquete_ok,"
        "productos_tienda(id,titulo,categoria,unidades_paquete,tienda_id,"
        "tiendas(cobra_impuesto),precios_tienda(precio,envio,fecha)),"
        "amazon_productos(*)"), "limit": 5000})
    exclusiones = {(e["tipo"], e["valor"].lower()) for e in db.select("exclusiones", {"select": "tipo,valor"})}

    finalistas = []
    for f in filas:
        pt, az = f["productos_tienda"], f["amazon_productos"]
        if not pt or not az or not pt.get("precios_tienda"):
            continue
        precio = max(pt["precios_tienda"], key=lambda x: x["fecha"])
        c = Candidato(
            precio_tienda=float(precio["precio"]), envio_tienda=float(precio.get("envio") or 0),
            cobra_impuesto=(pt.get("tiendas") or {}).get("cobra_impuesto", True),
            unidades_tienda=pt.get("unidades_paquete") or 1,
            buy_box=_f(az.get("buy_box")), comision=_f(az.get("comision")),
            tarifa_fba=_f(az.get("tarifa_fba")), peso_lb=_f(az.get("peso_lb")),
            unidades_amazon=az.get("unidades_paquete"), vendedores=az.get("vendedores"),
            es_hazmat=es_hazmat(az.get("titulo"), pt.get("titulo")),
            excluido_por_lista=("asin", f["asin"].lower()) in exclusiones or
                               ("marca", (az.get("marca") or "").lower()) in exclusiones,
        )
        if pasa_primer_filtro(c):
            finalistas.append((f, c))

    ganadores = 0
    for f, c in finalistas[:maximo]:
        h = kp.producto(f["asin"])
        if h is None:
            break                                   # sin tokens: sigue manana
        db.upsert("keepa_historial", {"asin": f["asin"], "fecha": _hoy(),
                  **{k: h[k] for k in ("bb_promedio_90", "amazon_bb_pct_90", "ganadores_bb_90", "ventas_mes")}},
                  on_conflict="asin,fecha", devolver=False)
        for k in ("bb_promedio_90", "amazon_bb_pct_90", "ventas_mes", "marca_gana_bb"):
            setattr(c, k, h[k])
        res = evaluar(c)
        if not res.pasa:
            continue
        if f.get("paquete_ok") is False:
            continue                                # paquete distinto: va a revision manual
        riesgos = res.riesgos + (["paquete dudoso"] if f.get("paquete_ok") is None and "paquete dudoso" not in res.riesgos else [])
        db.upsert("ganadores", {
            "fecha": _hoy(), "producto_tienda_id": f["producto_tienda_id"], "asin": f["asin"],
            "precio_tienda": c.precio_tienda, "envio_tienda": c.envio_tienda,
            "costo_total": res.costo_total, "buy_box": c.buy_box, "bb_promedio_90": c.bb_promedio_90,
            "comision": c.comision, "tarifa_fba": c.tarifa_fba, "ganancia_u": res.ganancia,
            "roi": res.roi, "ventas_mes": c.ventas_mes, "vendedores": c.vendedores,
            "amazon_bb_pct_90": c.amazon_bb_pct_90, "desbloqueado": api.restriccion(f["asin"]),
            "riesgos": ", ".join(riesgos) or None,
        }, on_conflict="fecha,producto_tienda_id,asin", devolver=False)
        ganadores += 1
    print(f"Keepa: {len(finalistas)} finalistas, {ganadores} ganadores. Tokens: {kp.tokens_restantes}")


def cmd_prueba_amazon(asin: str) -> None:
    """Prueba de conexion con SP-API (solo lectura) sobre un ASIN."""
    from .amazon import SPAPI
    api = SPAPI()
    ofe = api.ofertas(asin)
    print("Ofertas:", ofe)
    if ofe["buy_box"]:
        print("Comisiones:", api.comisiones(asin, ofe["buy_box"]))
    print("Restriccion EK33:", api.restriccion(asin))


def _f(v):
    return float(v) if v is not None else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="buscador")
    ap.add_argument("paso", choices=["sitemap", "catalogo", "zoro", "amazon", "keepa", "prueba_amazon"])
    ap.add_argument("--tienda", default="Valley Vet")
    ap.add_argument("--max", type=int, default=None)
    ap.add_argument("--archivo")
    ap.add_argument("--asin", default="B084X5V8RR")
    a = ap.parse_args(argv)
    if a.paso == "prueba_amazon":
        cmd_prueba_amazon(a.asin)
        return 0
    db = DB()
    if a.paso == "sitemap":
        cmd_sitemap(db, a.tienda)
    elif a.paso == "catalogo":
        cmd_catalogo(db, a.tienda, a.max)
    elif a.paso == "zoro":
        cmd_zoro(db, a.archivo)
    elif a.paso == "amazon":
        cmd_amazon(db, a.max or 400)
    elif a.paso == "keepa":
        cmd_keepa(db, a.max or 200)
    return 0


if __name__ == "__main__":
    sys.exit(main())

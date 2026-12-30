"""Corrida del Buscador.

Uso:
  python -m buscador.main catalogo --tienda "Acme Tools"   # lee N paginas (llena la cola si hace falta)
  python -m buscador.main sitemap  --tienda "Acme Tools"   # vuelve a leer el sitemap
  python -m buscador.main amazon                            # primer filtro (SP-API)
  python -m buscador.main keepa                             # segundo filtro + ganadores
  python -m buscador.main zoro --archivo feed.csv.gz        # carga el archivo de CJ (cuando aprueben)

Los registros (que en un repositorio publico cualquiera puede ver) muestran
SOLO cantidades: nunca precios, ASIN ni datos de Amazon. Los datos completos
quedan en Supabase, que es privado.
"""
import argparse
import datetime as dt
import sys

from .db import DB
from .reglas import Candidato, evaluar, pasa_primer_filtro
from .textos import es_comida_o_medicina, es_hazmat, unidades_en_titulo, upc_12


_COLS_AMAZON = ("asin", "upc", "titulo", "marca", "unidades_paquete", "categoria", "ranking", "peso_lb",
                "buy_box", "vendedores", "amazon_vende", "comision", "tarifa_fba", "actualizado")


def _hoy() -> str:
    return dt.date.today().isoformat()


def _ahora() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def guardar_productos(db: DB, tienda: dict, productos: list[dict]) -> int:
    """Guarda productos y su precio de hoy. Devuelve cuantos guardo."""
    if not productos:
        return 0
    vistos, unicos = set(), []
    for p in productos:                       # un SKU una vez por lote
        if p["sku_tienda"] not in vistos:
            vistos.add(p["sku_tienda"])
            unicos.append(p)
    propia = (tienda.get("marca_propia") or "").lower()
    filas = []
    for p in unicos:
        motivo = None
        if tienda.get("excluir_comida_medicina") and es_comida_o_medicina(p["titulo"], p.get("categoria")):
            motivo = "comida o medicina"
        elif propia and propia in (p.get("marca") or "").lower():
            motivo = "marca propia de la tienda"
        filas.append({
            "tienda_id": tienda["id"], "sku_tienda": p["sku_tienda"], "url": p["url"],
            "titulo": p["titulo"], "marca": p.get("marca"), "upc": p.get("upc"), "mpn": p.get("mpn"),
            "unidades_paquete": p.get("unidades_paquete") or 1, "categoria": p.get("categoria"),
            "excluido": motivo is not None, "motivo_exclusion": motivo, "ultima_vez": _ahora(),
        })
    guardados = db.upsert("productos_tienda", filas, on_conflict="tienda_id,sku_tienda")
    ids = {g["sku_tienda"]: g["id"] for g in guardados}
    # Solo se guarda un precio cuando cambia (ahorra espacio: el plan gratis tiene 500 MB)
    anteriores = {}
    if ids:
        for fila in db.select("precios_tienda", {
                "select": "producto_tienda_id,precio,en_stock,fecha",
                "producto_tienda_id": f"in.({','.join(str(i) for i in ids.values())})",
                "order": "fecha.desc"}):
            anteriores.setdefault(fila["producto_tienda_id"], fila)
    precios = []
    for p in unicos:
        pid = ids.get(p["sku_tienda"])
        if pid is None:
            continue
        ant = anteriores.get(pid)
        if ant and float(ant["precio"]) == float(p["precio"]) and ant.get("en_stock") == p.get("en_stock"):
            continue
        precios.append({"producto_tienda_id": pid, "fecha": _hoy(), "precio": p["precio"],
                        "envio": p.get("envio") or 0, "en_stock": p.get("en_stock"),
                        "en_liquidacion": bool(p.get("en_liquidacion"))})
    db.upsert("precios_tienda", precios, on_conflict="producto_tienda_id,fecha", devolver=False)
    return len(guardados)


# ------------------------------------------------------------- tiendas
def _lector(tienda: dict):
    from .tiendas.generica import Tienda
    return Tienda(tienda["url"], tienda.get("sitemap"))


def cmd_sitemap(db: DB, nombre: str) -> int:
    tienda = db.tienda(nombre)
    lector = _lector(tienda)
    urls = list(dict.fromkeys(lector.urls_de_productos()))          # sin repetidos (mismo url y fecha)
    vistos, unicas = set(), []
    for u, lm in urls:
        if u not in vistos:
            vistos.add(u)
            unicas.append((u, lm))
    urls = unicas
    print(f"{nombre}: sitio {lector.base}, sitemap {lector.sitemap}, {lector.sitemaps_leidos} sitemaps leidos, "
          f"descartes {lector.descartes}")
    for i in range(0, len(urls), 500):
        db.upsert("cola_urls", [{"tienda_id": tienda["id"], "url": u, "lastmod": lm}
                                for u, lm in urls[i:i + 500]],
                  on_conflict="tienda_id,url", devolver=False)
    print(f"{nombre}: {len(urls)} paginas de producto en la cola")
    return len(urls)


def cmd_catalogo(db: DB, nombre: str, maximo: int | None) -> None:
    from .tiendas.generica import Bloqueado
    tienda = db.tienda(nombre)
    corrida = db.insert("corridas", {"tienda_id": tienda["id"]})
    n = maximo or tienda.get("paginas_por_noche") or 2500
    revisados, guardados, errores = 0, 0, []
    try:
        lector = _lector(tienda)
        cola = db.select("cola_urls", {"tienda_id": f"eq.{tienda['id']}", "select": "url,ultima_visita",
                                       "order": "ultima_visita.asc.nullsfirst", "limit": n})
        sin_pendientes = not cola or cola[0].get("ultima_visita") is not None
        if sin_pendientes or dt.date.today().weekday() == 0:      # cola vacia, o lunes (productos nuevos)
            cmd_sitemap(db, nombre)
            cola = db.select("cola_urls", {"tienda_id": f"eq.{tienda['id']}", "select": "url,ultima_visita",
                                           "order": "ultima_visita.asc.nullsfirst", "limit": n})
        lote, muestras_no_producto = [], []
        for url, prod, err in lector.leer_paginas([c["url"] for c in cola]):
            revisados += 1
            if not err and not prod and len(muestras_no_producto) < 3:
                muestras_no_producto.append(url)
            try:
                db.update("cola_urls", {"tienda_id": f"eq.{tienda['id']}", "url": f"eq.{url}"},
                          {"ultima_visita": _ahora(), "estado": "error" if err else ("ok" if prod else "no_producto")})
            except Exception as e:  # noqa: BLE001  (la base fallo despues de reintentar: seguir)
                errores.append(f"base: {type(e).__name__}")
            if err:
                errores.append(err)
            if prod:
                lote.append(prod)
            if len(lote) >= 50:
                guardados += guardar_productos(db, tienda, lote)
                lote = []
        guardados += guardar_productos(db, tienda, lote)
        if muestras_no_producto:
            print(f"{nombre}: ejemplos de paginas sin datos de producto: {muestras_no_producto}")
    except Bloqueado as e:
        errores.append(f"BLOQUEADO, se detuvo: {e}")
    finally:
        db.update("corridas", {"id": f"eq.{corrida['id']}"}, {
            "fin": _ahora(), "productos_revisados": revisados,
            "errores": "; ".join(errores[:20]) or None})
    print(f"{nombre}: {revisados} paginas revisadas, {guardados} productos guardados, {len(errores)} errores")
    if errores:
        print(f"{nombre}: primeros errores: {errores[:3]}")
    if any(e.startswith("BLOQUEADO") for e in errores):
        print(f"{nombre}: la tienda bloqueo al Buscador; se detuvo sin insistir.")


def cmd_zoro(db: DB, archivo: str) -> None:
    from .tiendas import zoro
    tienda = db.tienda(zoro.NOMBRE)
    with open(archivo, "rb") as f:
        productos = list(zoro.leer_archivo(f.read()))
    total = sum(guardar_productos(db, tienda, productos[i:i + 500]) for i in range(0, len(productos), 500))
    print(f"Zoro: {total} productos cargados")


# ------------------------------------------------------- primer filtro
def cmd_amazon(db: DB, maximo: int, max_mpn: int = 1500) -> None:
    """Busca en Amazon (por UPC) los productos que aun no se han buscado."""
    from .amazon import SPAPI
    api = SPAPI()
    pendientes = db.select("productos_tienda", {
        "select": "id,upc,unidades_paquete", "upc": "not.is.null", "excluido": "is.false",
        "buscado_amazon": "is.null", "order": "ultima_vez.desc", "limit": maximo})
    encontrados_total, asins_nuevos = 0, {}
    for i in range(0, len(pendientes), 20):
        grupo = pendientes[i:i + 20]
        try:
            encontrados = api.buscar_por_upc([upc_12(p["upc"]) for p in grupo])
        except Exception as e:  # noqa: BLE001
            print(f"Amazon: error en un grupo de catalogo ({type(e).__name__}); sigue")
            continue
        for p in grupo:
            for item in encontrados.get(p["upc"], []):
                encontrados_total += 1
                asins_nuevos[item["asin"]] = {**item, "upc": p["upc"]}
                paquete_ok = None if item.get("unidades_paquete") is None else \
                    item["unidades_paquete"] == (p.get("unidades_paquete") or 1)
                fila = {**item, "upc": p["upc"], "actualizado": _ahora()}
                db.upsert("amazon_productos", {k: fila[k] for k in _COLS_AMAZON if k in fila},
                          on_conflict="asin", devolver=False)
                db.upsert("coincidencias", {"producto_tienda_id": p["id"], "asin": item["asin"],
                          "metodo": "upc", "paquete_ok": paquete_ok},
                          on_conflict="producto_tienda_id,asin", devolver=False)
        db.update("productos_tienda", {"id": f"in.({','.join(str(p['id']) for p in grupo)})"},
                  {"buscado_amazon": _ahora()})

    # Productos SIN UPC: buscar por marca + numero de parte (menos exacto; va con riesgo)
    sin_upc = db.select("productos_tienda", {
        "select": "id,marca,mpn,unidades_paquete", "upc": "is.null", "mpn": "not.is.null",
        "marca": "not.is.null", "excluido": "is.false", "buscado_amazon": "is.null",
        "order": "ultima_vez.desc", "limit": max_mpn})
    por_mpn = 0
    for p in sin_upc:
        try:
            items = api.buscar_por_mpn(p["marca"], p["mpn"])
        except Exception as e:  # noqa: BLE001
            print(f"Amazon: error en busqueda por numero de parte ({type(e).__name__}); sigue")
            items = []
        for item in items[:1]:
            por_mpn += 1
            asins_nuevos[item["asin"]] = {**item, "upc": None}
            fila = {**item, "actualizado": _ahora()}
            db.upsert("amazon_productos", {k: fila[k] for k in _COLS_AMAZON if k in fila},
                      on_conflict="asin", devolver=False)
            db.upsert("coincidencias", {"producto_tienda_id": p["id"], "asin": item["asin"],
                      "metodo": "marca_mpn", "paquete_ok": None},
                      on_conflict="producto_tienda_id,asin", devolver=False)
        db.update("productos_tienda", {"id": f"eq.{p['id']}"}, {"buscado_amazon": _ahora()})
    if sin_upc:
        print(f"Amazon: {len(sin_upc)} productos sin UPC buscados por marca y numero de parte, {por_mpn} encontrados")

    # Precios y comisiones por lotes de 20
    asins = list(asins_nuevos)
    con_precio = 0
    for i in range(0, len(asins), 20):
        lote = asins[i:i + 20]
        try:
            ofertas = api.ofertas_lote(lote)
            fees = api.comisiones_lote({a: o["buy_box"] for a, o in ofertas.items() if o.get("buy_box")})
        except Exception as e:  # noqa: BLE001
            print(f"Amazon: error en un lote de precios ({type(e).__name__}); sigue")
            continue
        filas = []
        for a in lote:
            if a in ofertas:
                con_precio += 1 if ofertas[a].get("buy_box") else 0
                fila = {**asins_nuevos[a], **ofertas[a], **fees.get(a, {}), "actualizado": _ahora()}
                filas.append({k: fila.get(k) for k in _COLS_AMAZON})   # mismas columnas en todo el lote
        db.upsert("amazon_productos", filas, on_conflict="asin", devolver=False)
    print(f"Amazon: {len(pendientes)} productos buscados por UPC, {encontrados_total} encontrados, "
          f"{con_precio} con Buy Box")


# ---------------------------------------------- segundo filtro y ganadores
def cmd_keepa(db: DB, maximo: int) -> None:
    from .amazon import SPAPI
    from .keepa import Keepa
    kp, api = Keepa(), SPAPI()
    print(f"Keepa: llave OK, {kp.estado()} tokens disponibles")
    filas = db.select("coincidencias", {"select": (
        "producto_tienda_id,asin,paquete_ok,metodo,"
        "productos_tienda(id,titulo,categoria,unidades_paquete,tienda_id,excluido,"
        "tiendas(cobra_impuesto),precios_tienda(precio,envio,fecha)),"
        "amazon_productos(*)"), "order": "producto_tienda_id.asc"})
    exclusiones = {(e["tipo"], e["valor"].lower()) for e in db.select("exclusiones", {"select": "tipo,valor"})}
    hace7 = (dt.date.today() - dt.timedelta(days=7)).isoformat()
    ya_vistos = {k["asin"] for k in db.select("keepa_historial", {"select": "asin", "fecha": f"gte.{hace7}"})}

    finalistas = []
    for f in filas:
        pt, az = f["productos_tienda"], f["amazon_productos"]
        if not pt or not az or pt.get("excluido") or not pt.get("precios_tienda") or f["asin"] in ya_vistos:
            continue
        precio = max(pt["precios_tienda"], key=lambda x: x["fecha"])
        c = Candidato(
            precio_tienda=float(precio["precio"]), envio_tienda=float(precio.get("envio") or 0),
            cobra_impuesto=(pt.get("tiendas") or {}).get("cobra_impuesto", True),
            unidades_tienda=pt.get("unidades_paquete") or 1,
            buy_box=_f(az.get("buy_box")), comision=_f(az.get("comision")),
            tarifa_fba=_f(az.get("tarifa_fba")), peso_lb=_f(az.get("peso_lb")),
            unidades_amazon=max(az.get("unidades_paquete") or 1, unidades_en_titulo(az.get("titulo")) or 1)
                            if (az.get("unidades_paquete") or unidades_en_titulo(az.get("titulo"))) else None,
            vendedores=az.get("vendedores"),
            titulo_tienda=pt.get("titulo"), titulo_amazon=az.get("titulo"),
            es_hazmat=es_hazmat(az.get("titulo"), pt.get("titulo")),
            excluido_por_lista=("asin", f["asin"].lower()) in exclusiones or
                               ("marca", (az.get("marca") or "").lower()) in exclusiones,
        )
        if pasa_primer_filtro(c) and f.get("paquete_ok") is not False:
            finalistas.append((evaluar(c).ganancia or 0, f, c))
    finalistas.sort(key=lambda x: -x[0])          # primero los de mas ganancia

    revisados = ganadores = 0
    for _, f, c in finalistas[:maximo]:
        h = kp.producto(f["asin"], espera_max=0)
        if h is None:
            break                                   # sin tokens: sigue en la proxima corrida
        revisados += 1
        db.upsert("keepa_historial", {"asin": f["asin"], "fecha": _hoy(),
                  **{k: h[k] for k in ("bb_promedio_90", "amazon_bb_pct_90", "ganadores_bb_90", "ventas_mes")}},
                  on_conflict="asin,fecha", devolver=False)
        for k in ("bb_promedio_90", "amazon_bb_pct_90", "ventas_mes", "marca_gana_bb"):
            setattr(c, k, h[k])
        res = evaluar(c)
        if not res.pasa:
            continue
        riesgos = list(res.riesgos)
        if f.get("metodo") == "marca_mpn":
            riesgos.append("pareado por numero de parte (confirmar que es el mismo)")
        if f.get("paquete_ok") is None and "paquete dudoso" not in riesgos:
            riesgos.append("paquete dudoso")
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
    print(f"Keepa: {len(finalistas)} finalistas, {revisados} revisados con Keepa, {ganadores} ganadores")


def cmd_prueba_amazon(asin: str) -> None:
    """Prueba de conexion con SP-API (solo lectura). Solo dice si funciona."""
    from .amazon import SPAPI
    api = SPAPI()
    ofe = api.ofertas(asin)
    fees = api.comisiones(asin, ofe["buy_box"]) if ofe["buy_box"] else {}
    api.restriccion(asin)
    print("SP-API: conexion OK" if ofe.get("buy_box") and fees else "SP-API: conecto, pero faltan datos")


def _f(v):
    return float(v) if v is not None else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="buscador")
    ap.add_argument("paso", choices=["sitemap", "catalogo", "zoro", "amazon", "keepa", "prueba_amazon"])
    ap.add_argument("--tienda", default="Acme Tools")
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
        cmd_amazon(db, a.max or 20000)
    elif a.paso == "keepa":
        cmd_keepa(db, a.max or 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())

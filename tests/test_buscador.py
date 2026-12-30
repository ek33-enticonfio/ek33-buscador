import gzip

from buscador.reglas import Candidato, costo_total, evaluar, pasa_primer_filtro
from buscador.textos import es_comida_o_medicina, limpiar_upc, unidades_en_titulo, upc_12
from buscador.tiendas import generica, zoro


def bueno(**kw):
    base = dict(precio_tienda=20.0, envio_tienda=0, cobra_impuesto=True, unidades_tienda=1,
                buy_box=45.0, comision=6.75, tarifa_fba=5.50, peso_lb=1.0, unidades_amazon=1,
                vendedores=6, bb_promedio_90=44.0, amazon_bb_pct_90=0.0, ventas_mes=120)
    base.update(kw)
    return Candidato(**base)


def test_costo_total_formula():
    # 20 + 7 % impuesto (1.40) + 1 lb x 0.50 + prep 0.30 = 22.20
    assert costo_total(bueno()) == 22.20


def test_ganador_pasa():
    r = evaluar(bueno())
    assert r.pasa, r.motivos
    assert r.ganancia == round(45 - 6.75 - 5.50 - 22.20, 2)  # 10.55
    assert r.roi > 0.20
    assert r.puntaje == round(r.ganancia * 120 / 6, 2)


def test_filtros_descartan():
    assert not evaluar(bueno(buy_box=36.0)).pasa                    # ganancia < 6
    assert not evaluar(bueno(ventas_mes=20)).pasa                   # pocas ventas
    assert not evaluar(bueno(amazon_bb_pct_90=0.5)).pasa            # Amazon domina
    assert not evaluar(bueno(vendedores=2)).pasa                    # muy pocos vendedores
    assert not evaluar(bueno(vendedores=40)).pasa                   # demasiados
    assert not evaluar(bueno(bb_promedio_90=30.0)).pasa             # Buy Box inflado
    assert not evaluar(bueno(es_comida_o_medicina=True)).pasa


def test_riesgos_no_descartan():
    r = evaluar(bueno(precio_tienda=20.0, buy_box=60.0, bb_promedio_90=58.0, es_hazmat=True))
    assert r.pasa
    assert "hazmat" in r.riesgos and "precio fuera de Amazon" in r.riesgos


def test_paquete_distinto_sube_costo():
    # Amazon vende paquete de 6, la tienda de 1: hay que comprar 6
    assert costo_total(bueno(unidades_amazon=6)) > 6 * 20


def test_primer_filtro_sin_keepa():
    assert pasa_primer_filtro(bueno(ventas_mes=None, amazon_bb_pct_90=None, bb_promedio_90=None))
    assert not pasa_primer_filtro(bueno(buy_box=30.0))


def test_textos():
    assert limpiar_upc("0 12345-67890 5") == "12345678905"
    assert upc_12("12345678905") == "012345678905"
    assert limpiar_upc("abc") is None
    assert unidades_en_titulo("Fly Mask, Pack of 6") == 6
    assert unidades_en_titulo("Hoof Pick 12-Pack") == 12
    assert unidades_en_titulo("Grooming Brush") is None
    assert es_comida_o_medicina("Ivermectin Paste Dewormer")
    assert not es_comida_o_medicina("Horse Grooming Brush Set")


HTML_VV = """
<html><head>
<script type="application/ld+json">{"@context":"https://schema.org","@type":"Product",
 "name":"Professional's Choice Grooming Brush","sku":"VV-12345","mpn":"PC-GB1",
 "gtin12":"012345678905","brand":{"@type":"Brand","name":"Professional's Choice"},
 "offers":{"@type":"Offer","price":"14.99","priceCurrency":"USD",
 "availability":"https://schema.org/InStock"}}</script></head>
<body><nav class="breadcrumbs"><a>Home</a><a>Horse</a><a>Grooming</a></nav>
<h1>Professional's Choice Grooming Brush</h1></body></html>"""


def test_generica_lee_producto():
    p = generica.leer_producto(HTML_VV, "https://www.jefferspet.com/p/grooming-brush")
    assert p["upc"] == "12345678905"
    assert p["precio"] == 14.99
    assert p["marca"] == "Professional's Choice"
    assert p["sku_tienda"] == "VV-12345"
    assert p["en_stock"] is True
    assert p["categoria"] == "Horse > Grooming"


def test_generica_variantes_y_graph():
    html = """<script type="application/ld+json">{"@graph":[{"@type":"WebPage"},
    {"@type":"ProductGroup","name":"Creatine","hasVariant":[
      {"@type":"Product","name":"Creatine 500g","sku":"CR500","gtin13":"0631656703344",
       "brand":"Optimum Nutrition","offers":{"@type":"Offer","price":"29.99",
       "availability":"https://schema.org/InStock"}}]}]}</script><h1>Creatine</h1>"""
    p = generica.leer_producto(html, "https://www.bodybuilding.com/store/creatine")
    assert p["precio"] == 29.99 and p["upc"] == "631656703344" and p["marca"] == "Optimum Nutrition"


def test_generica_sin_precio_no_es_producto():
    assert generica.leer_producto("<h1>Blog</h1>", "https://x.com/blog") is None


def test_zoro_lee_archivo_cj():
    csv_txt = ("ID\tTITLE\tLINK\tPRICE\tSALE_PRICE\tBRAND\tGTIN\tMPN\tAVAILABILITY\n"
               "G123\tDEWALT Drill Bit Set, 14 pc\thttps://www.zoro.com/i/G123/\t29.99 USD\t\tDEWALT\t028877123456\tDW1354\tin stock\n")
    filas = list(zoro.leer_archivo(gzip.compress(csv_txt.encode())))
    assert len(filas) == 1
    f = filas[0]
    assert f["precio"] == 29.99 and f["marca"] == "DEWALT" and f["upc"] == "28877123456"
    assert f["unidades_paquete"] == 14 and f["en_stock"] is True


def test_db_select_pagina_mas_de_1000(monkeypatch):
    from buscador.db import DB

    class Resp:
        status_code = 200

        def __init__(self, filas): self.filas = filas
        def raise_for_status(self): pass
        def json(self): return self.filas

    total = 2350
    llamadas = []

    def falso_get(url, params=None, timeout=None):
        llamadas.append(params)
        desde, n = params["offset"], params["limit"]
        return Resp([{"i": i} for i in range(desde, min(desde + n, total))])

    db = DB(url="https://x.supabase.co", key="k")
    monkeypatch.setattr(db.s, "get", falso_get)
    assert len(db.select("t")) == 2350 and len(llamadas) == 3
    llamadas.clear()
    assert len(db.select("t", {"limit": 1500})) == 1500 and len(llamadas) == 2


def test_pareo_dudoso_descarta():
    from buscador.reglas import parecido_titulos
    # Kamar: pegamento en la tienda vs detectores en Amazon
    assert parecido_titulos("Extra Kamar Adhesive 4.1oz", "Kamar Heatmount Detectors") < 0.5
    assert parecido_titulos("DEWALT 4-1/2 in. Cutting Wheel DW8062", "DEWALT DW8062 4-1/2 in. cutting wheel") >= 0.5
    # Candado de $26 con Buy Box de $710
    r = evaluar(bueno(precio_tienda=25.99, buy_box=710.0, bb_promedio_90=708.0, comision=106.0))
    assert not r.pasa and any("probable" in m for m in r.motivos)
    # Paquete de 3 en Amazon contra 1 en la tienda sube el costo y deja de ganar
    r = evaluar(bueno(precio_tienda=8.99, buy_box=26.97, bb_promedio_90=26.7, comision=4.05,
                      tarifa_fba=5.06, unidades_amazon=3))
    assert not r.pasa


def test_sin_ventas_en_keepa_no_pasa():
    r = evaluar(bueno(ventas_mes=None, amazon_bb_pct_90=0.0))
    assert not r.pasa and "sin dato de ventas en Keepa" in r.motivos


def test_normalizar_numero_de_parte():
    from buscador.amazon import _normalizar_parte
    assert _normalizar_parte("DW-8062 ") == _normalizar_parte("dw8062")
    assert _normalizar_parte("11104") in _normalizar_parte("Hougen 11104 RotaCut 5/16 in.")


def test_shopify_js():
    d = {"title": "JET 321860 Lathe", "vendor": "JET", "type": "Lathes",
         "variants": [{"id": 1, "title": "Default Title", "price": 129999, "barcode": "662528322145",
                       "sku": "321860", "available": True}]}
    p = generica.leer_shopify(d, "https://www.toolnut.com/products/jet-321860-lathe")
    assert p["precio"] == 1299.99 and p["upc"] == "662528322145" and p["marca"] == "JET"


def test_lista_distribuidor_csv():
    from buscador.listas import leer_lista
    csv_txt = ("Distribuidor X - lista de precios\n\nItem #,Description,Brand,UPC,Case Pack,Unit Price\n"
               "A-100,Widget Grande,Acme,012345678905,12,$4.25\n,Sin precio,Acme,012345678912,6,\n")
    ps = leer_lista("lista.csv", csv_txt.encode())
    assert len(ps) == 1 and ps[0]["precio"] == 4.25 and ps[0]["upc"] == "12345678905" and ps[0]["mpn"] == "A-100"

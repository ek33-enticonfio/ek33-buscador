"""Calculo de ganancia, ROI y filtros de EK33.

Formulas (las mismas del repreciador):
  costo total  = precio tienda + envio tienda + impuesto + envio a Amazon + prep
  ganancia     = Buy Box - comision - FBA - costo total
  ROI          = ganancia / costo total
"""
from dataclasses import dataclass, field

from .config import REGLAS


@dataclass
class Candidato:
    # Tienda
    precio_tienda: float
    envio_tienda: float = 0.0
    cobra_impuesto: bool = True
    unidades_tienda: int = 1
    # Amazon
    buy_box: float | None = None
    comision: float | None = None          # $ por unidad (de la API de comisiones)
    tarifa_fba: float | None = None        # $ por unidad
    peso_lb: float | None = None
    unidades_amazon: int | None = None
    vendedores: int | None = None
    # Keepa (90 dias)
    bb_promedio_90: float | None = None
    amazon_bb_pct_90: float | None = None
    ventas_mes: int | None = None
    marca_gana_bb: bool | None = None
    # Pareo (para detectar producto o paquete distinto)
    titulo_tienda: str | None = None
    titulo_amazon: str | None = None
    # Exclusiones
    es_comida_o_medicina: bool = False
    es_hazmat: bool = False
    excluido_por_lista: bool = False


@dataclass
class Resultado:
    costo_total: float | None = None
    ganancia: float | None = None
    roi: float | None = None
    pasa: bool = False
    motivos: list[str] = field(default_factory=list)   # por que NO pasa
    riesgos: list[str] = field(default_factory=list)   # se marca, no descarta
    puntaje: float = 0.0                                # ganancia mensual estimada


_RUIDO = {"the", "and", "with", "for", "of", "in", "x", "inch", "pack", "count", "ct", "oz", "size", "a", "to"}


def parecido_titulos(a: str, b: str) -> float:
    """Que parte de las palabras del titulo mas corto aparece en el otro (0 a 1)."""
    import re
    pa = {w for w in re.findall(r"[a-z0-9]+", a.lower()) if w not in _RUIDO and len(w) > 1}
    pb = {w for w in re.findall(r"[a-z0-9]+", b.lower()) if w not in _RUIDO and len(w) > 1}
    if not pa or not pb:
        return 1.0
    return len(pa & pb) / min(len(pa), len(pb))


def costo_total(c: Candidato, r: dict = REGLAS) -> float:
    """Costo de UNA unidad tal como se vende en Amazon."""
    # Si Amazon vende paquete de N y la tienda vende de 1, hay que comprar N.
    factor = 1.0
    if c.unidades_amazon and c.unidades_tienda and c.unidades_amazon != c.unidades_tienda:
        factor = c.unidades_amazon / c.unidades_tienda
    compra = (c.precio_tienda + (c.envio_tienda or 0.0)) * factor
    impuesto = c.precio_tienda * factor * r["impuesto"] if c.cobra_impuesto else 0.0
    envio_amz = (c.peso_lb or 1.0) * r["envio_amazon_por_lb"]
    return round(compra + impuesto + envio_amz + r["prep_por_unidad"], 2)


def evaluar(c: Candidato, r: dict = REGLAS) -> Resultado:
    res = Resultado()

    if c.buy_box is None or c.comision is None or c.tarifa_fba is None:
        res.motivos.append("faltan datos de Amazon")
        return res

    res.costo_total = costo_total(c, r)
    res.ganancia = round(c.buy_box - c.comision - c.tarifa_fba - res.costo_total, 2)
    res.roi = round(res.ganancia / res.costo_total, 4) if res.costo_total > 0 else None

    # --- Filtros duros -------------------------------------------------
    if res.ganancia < r["ganancia_min"]:
        res.motivos.append(f"ganancia {res.ganancia:.2f} < {r['ganancia_min']:.2f}")
    if res.roi is None or res.roi < r["roi_min"]:
        res.motivos.append(f"ROI {0 if res.roi is None else res.roi:.0%} < {r['roi_min']:.0%}")
    if c.ventas_mes is None and c.amazon_bb_pct_90 is not None:      # ya paso por Keepa y no hay dato
        res.motivos.append("sin dato de ventas en Keepa")
    if c.ventas_mes is not None and c.ventas_mes < r["ventas_mes_min"]:
        res.motivos.append(f"ventas/mes {c.ventas_mes} < {r['ventas_mes_min']}")
    if c.amazon_bb_pct_90 is not None and c.amazon_bb_pct_90 > r["amazon_bb_pct_max"]:
        res.motivos.append(f"Amazon con {c.amazon_bb_pct_90:.0%} del Buy Box")
    if c.vendedores is not None and not (r["vendedores_min"] <= c.vendedores <= r["vendedores_max"]):
        res.motivos.append(f"{c.vendedores} vendedores (fuera de {r['vendedores_min']}-{r['vendedores_max']})")
    if c.marca_gana_bb:
        res.motivos.append("la marca gana el Buy Box")
    if c.bb_promedio_90 is not None and c.bb_promedio_90 < c.buy_box * (1 - r["bb_caida_max"]):
        res.motivos.append("Buy Box inflado: promedio 90 d mas de 15 % por debajo")
    if c.es_comida_o_medicina:
        res.motivos.append("comida o medicina")
    if c.excluido_por_lista:
        res.motivos.append("en No volver a mostrar / descartados")
    # Pareo dudoso (lecciones del 29-dic: paquetes y variantes distintos)
    if c.buy_box > c.precio_tienda * r["ratio_precio_max"]:
        res.motivos.append(f"Buy Box {c.buy_box / c.precio_tienda:.1f} veces el precio de la tienda: "
                           "probable paquete o producto distinto")
    if c.titulo_tienda and c.titulo_amazon and parecido_titulos(c.titulo_tienda, c.titulo_amazon) < r["parecido_min"]:
        res.motivos.append("los titulos no coinciden: probable producto distinto")

    # --- Riesgos (se marcan, no descartan) -----------------------------
    if c.es_hazmat:
        res.riesgos.append("hazmat")
    if c.precio_tienda < c.buy_box * r["riesgo_precio_tienda"]:
        res.riesgos.append("precio fuera de Amazon")
    if c.unidades_amazon is None:
        res.riesgos.append("paquete dudoso")
    if c.ventas_mes is None or c.amazon_bb_pct_90 is None or c.bb_promedio_90 is None:
        res.riesgos.append("sin historial de Keepa")

    res.pasa = not res.motivos
    if res.pasa:
        ventas = c.ventas_mes or 0
        vend = max(c.vendedores or 1, 1)
        res.puntaje = round(res.ganancia * ventas / vend, 2)
    return res


def pasa_primer_filtro(c: Candidato, r: dict = REGLAS) -> bool:
    """Filtro barato (solo datos de Amazon, sin Keepa) para decidir a quien
    se le gasta un token de Keepa: ganancia y ROI con el Buy Box de hoy."""
    res = evaluar(Candidato(**{**c.__dict__, "ventas_mes": None, "amazon_bb_pct_90": None,
                               "bb_promedio_90": None, "marca_gana_bb": None}), r)
    pareo_malo = any("probable" in m for m in res.motivos)
    return res.ganancia is not None and res.ganancia >= r["ganancia_min"] and \
        res.roi is not None and res.roi >= r["roi_min"] and not c.es_comida_o_medicina and not pareo_malo

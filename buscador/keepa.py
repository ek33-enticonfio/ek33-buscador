"""Segundo filtro: Keepa (solo finalistas).

Con la suscripcion actual entra 1 token por minuto (unos 1,440 al dia). Una
consulta de producto con stats y buybox cuesta varios tokens, asi que se
consulta solo lo que ya paso el primer filtro, y el programa espera cuando
se acaban los tokens en vez de gastar de mas.
"""
import time

import requests

from . import config

URL = "https://api.keepa.com/product"


class Keepa:
    def __init__(self):
        if not config.KEEPA_API_KEY:
            raise RuntimeError("Falta KEEPA_API_KEY (GitHub Secrets)")
        self.tokens_restantes = None

    def estado(self) -> int | None:
        """Tokens disponibles (esta consulta no gasta tokens)."""
        r = requests.get("https://api.keepa.com/token", params={"key": config.KEEPA_API_KEY}, timeout=30)
        r.raise_for_status()
        self.tokens_restantes = r.json().get("tokensLeft")
        return self.tokens_restantes

    def producto(self, asin: str, espera_max: int = 900) -> dict | None:
        inicio = time.time()
        while True:
            r = requests.get(URL, params={
                "key": config.KEEPA_API_KEY, "domain": 1, "asin": asin,
                "stats": 90, "buybox": 1, "history": 0,
            }, timeout=60)
            if r.status_code == 429:                    # sin tokens: esperar
                if time.time() - inicio > espera_max:
                    return None
                time.sleep(60)
                continue
            r.raise_for_status()
            j = r.json()
            self.tokens_restantes = j.get("tokensLeft")
            prods = j.get("products") or []
            return resumir(prods[0]) if prods else None


def _centavos(v) -> float | None:
    return round(v / 100, 2) if isinstance(v, (int, float)) and v > 0 else None


def resumir(p: dict) -> dict:
    st = p.get("stats") or {}
    # avg90 es una lista por tipo de precio; el indice 18 es BUY_BOX_SHIPPING
    avg90 = st.get("avg90") or []
    bb90 = _centavos(avg90[18]) if len(avg90) > 18 else None
    amazon_pct = None
    bbs = st.get("buyBoxStats") or {}
    if bbs:
        amazon = bbs.get("ATVPDKIKX0DER", {})
        amazon_pct = round((amazon.get("percentageWon") or 0) / 100, 4)
    marca = (p.get("brand") or "").strip().lower()
    marca_gana = None
    if bbs and marca:
        # Si el vendedor que mas gana el BB tiene el nombre de la marca, la marca gana el BB
        nombres = p.get("sellerIdsLowestFBA")  # no trae nombres; se marca solo si lo sabemos
        marca_gana = None if nombres is None else None
    return {
        "bb_promedio_90": bb90,
        "amazon_bb_pct_90": amazon_pct if amazon_pct is not None else 0.0 if bbs else None,
        "ganadores_bb_90": len(bbs) if bbs else None,
        "ventas_mes": p.get("monthlySold") if p.get("monthlySold") else (st.get("salesRankDrops30") or None),
        "marca_gana_bb": marca_gana,
    }

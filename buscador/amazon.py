"""Primer filtro: API de Amazon (SP-API), app privada de EK33.

Roles pedidos: Listing de producto + Precios. Solo LEE:
  - Catalog Items 2022-04-01: buscar ASIN por UPC, marca, paquete, ranking, peso.
  - Product Pricing v0 getItemOffers: Buy Box de hoy y numero de vendedores.
  - Product Fees v0: comision + tarifa FBA al precio del Buy Box.
  - Listings Restrictions 2021-08-01: si EK33 puede vender el ASIN.
Nunca crea ni cambia listings, precios ni inventario.
"""
import time

import requests

from . import config

LWA_URL = "https://api.amazon.com/auth/o2/token"


class SPAPI:
    def __init__(self):
        if not (config.SPAPI_CLIENT_ID and config.SPAPI_CLIENT_SECRET and config.SPAPI_REFRESH_TOKEN):
            raise RuntimeError("Faltan las llaves de SP-API (GitHub Secrets)")
        self.s = requests.Session()
        self._token, self._vence = None, 0.0

    # ------------------------------------------------------------ auth
    def _access_token(self) -> str:
        if self._token and time.time() < self._vence - 60:
            return self._token
        r = requests.post(LWA_URL, data={
            "grant_type": "refresh_token",
            "refresh_token": config.SPAPI_REFRESH_TOKEN,
            "client_id": config.SPAPI_CLIENT_ID,
            "client_secret": config.SPAPI_CLIENT_SECRET,
        }, timeout=30)
        r.raise_for_status()
        j = r.json()
        self._token, self._vence = j["access_token"], time.time() + j.get("expires_in", 3600)
        return self._token

    def _call(self, metodo: str, ruta: str, pausa: float, **kw) -> dict:
        """Llama a la API respetando el limite de velocidad (reintenta en 429)."""
        for intento in range(5):
            r = self.s.request(metodo, config.SPAPI_ENDPOINT + ruta, timeout=30,
                               headers={"x-amz-access-token": self._access_token(),
                                        "Content-Type": "application/json"}, **kw)
            time.sleep(pausa)
            if r.status_code == 429:
                time.sleep(2 ** intento * 2)
                continue
            if r.status_code == 404:
                return {}
            r.raise_for_status()
            return r.json()
        raise RuntimeError(f"SP-API sigue limitando: {ruta}")

    # --------------------------------------------------------- catalogo
    def buscar_por_upc(self, upcs: list[str]) -> dict[str, list[dict]]:
        """Hasta 20 UPC por llamada. Devuelve {upc: [items]}."""
        j = self._call("GET", "/catalog/2022-04-01/items", pausa=0.5, params={
            "identifiers": ",".join(upcs[:20]),
            "identifiersType": "UPC",
            "marketplaceIds": config.MARKETPLACE_ID,
            "includedData": "summaries,attributes,salesRanks,identifiers",
            "pageSize": 20,
        })
        salida: dict[str, list[dict]] = {}
        for it in j.get("items", []):
            ids = [i.get("identifier", "").lstrip("0")
                   for g in it.get("identifiers", []) for i in g.get("identifiers", [])]
            datos = _resumen_catalogo(it)
            for u in upcs:
                if u.lstrip("0") in ids:
                    salida.setdefault(u.lstrip("0"), []).append(datos)
        return salida

    def buscar_por_mpn(self, marca: str, mpn: str) -> list[dict]:
        """Busca por marca + numero de parte. Solo acepta items cuyo numero de
        parte o modelo coincide exacto (sin espacios ni guiones), o cuyo titulo lo trae."""
        j = self._call("GET", "/catalog/2022-04-01/items", pausa=0.5, params={
            "keywords": mpn, "brandNames": marca, "marketplaceIds": config.MARKETPLACE_ID,
            "includedData": "summaries,attributes,salesRanks,identifiers", "pageSize": 5,
        })
        limpio = _normalizar_parte(mpn)
        salida = []
        for it in j.get("items", []):
            attrs = it.get("attributes", {}) or {}
            partes = [v.get("value") for k in ("part_number", "model_number")
                      for v in (attrs.get(k) or []) if isinstance(v, dict)]
            titulo = ((it.get("summaries") or [{}])[0].get("itemName") or "")
            if any(_normalizar_parte(p) == limpio for p in partes if p) or \
                    limpio in _normalizar_parte(titulo):
                salida.append(_resumen_catalogo(it))
        return salida

    # ----------------------------------------------------------- precios
    def ofertas(self, asin: str) -> dict:
        j = self._call("GET", f"/products/pricing/v0/items/{asin}/offers", pausa=2.1, params={
            "MarketplaceId": config.MARKETPLACE_ID, "ItemCondition": "New"})
        return _resumen_ofertas(j.get("payload", {}))

    def ofertas_lote(self, asins: list[str]) -> dict[str, dict]:
        """Hasta 20 ASIN por llamada (getItemOffersBatch, 1 llamada cada 10 s)."""
        reqs = [{"uri": f"/products/pricing/v0/items/{a}/offers", "method": "GET",
                 "MarketplaceId": config.MARKETPLACE_ID, "ItemCondition": "New"} for a in asins[:20]]
        j = self._call("POST", "/batches/products/pricing/v0/itemOffers", pausa=10.5, json={"requests": reqs})
        salida = {}
        for r in j.get("responses", []) or []:
            asin = (r.get("request") or {}).get("Asin") or ((r.get("body") or {}).get("payload") or {}).get("ASIN")
            if asin and (r.get("status") or {}).get("statusCode") == 200:
                salida[asin] = _resumen_ofertas((r.get("body") or {}).get("payload") or {})
        return salida

    def comisiones_lote(self, precios: dict[str, float]) -> dict[str, dict]:
        """Hasta 20 ASIN por llamada (getMyFeesEstimates)."""
        cuerpo = [{"IdType": "ASIN", "IdValue": a, "FeesEstimateRequest": {
            "MarketplaceId": config.MARKETPLACE_ID, "IsAmazonFulfilled": True,
            "PriceToEstimateFees": {"ListingPrice": {"CurrencyCode": "USD", "Amount": round(p, 2)}},
            "Identifier": f"ek33-{a}"}} for a, p in list(precios.items())[:20]]
        j = self._call("POST", "/products/fees/v0/feesEstimate", pausa=2.1, json=cuerpo)
        salida = {}
        for r in (j if isinstance(j, list) else []):
            asin = (r.get("FeesEstimateIdentifier") or {}).get("IdValue")
            if asin and r.get("Status") == "Success":
                salida[asin] = _resumen_comisiones((r.get("FeesEstimate") or {}).get("FeeDetailList", []))
        return salida

    def comisiones(self, asin: str, precio: float) -> dict:
        j = self._call("POST", f"/products/fees/v0/items/{asin}/feesEstimate", pausa=1.1, json={
            "FeesEstimateRequest": {
                "MarketplaceId": config.MARKETPLACE_ID,
                "IsAmazonFulfilled": True,
                "PriceToEstimateFees": {"ListingPrice": {"CurrencyCode": "USD", "Amount": precio}},
                "Identifier": f"ek33-{asin}",
            }})
        detalle = (j.get("payload", {}).get("FeesEstimateResult", {})
                   .get("FeesEstimate", {}).get("FeeDetailList", []))
        return _resumen_comisiones(detalle)

    # ---------------------------------------------------- restricciones
    def restriccion(self, asin: str) -> str:
        """'si' (abierto), 'solicitar' (restringido) o 'por revisar'."""
        if not config.SELLER_ID:
            return "por revisar"
        j = self._call("GET", "/listings/2021-08-01/restrictions", pausa=0.25, params={
            "asin": asin, "sellerId": config.SELLER_ID,
            "marketplaceIds": config.MARKETPLACE_ID, "conditionType": "new_new"})
        return "solicitar" if j.get("restrictions") else "si"


def _normalizar_parte(v: str) -> str:
    import re
    return re.sub(r"[^a-z0-9]", "", str(v).lower())


def _resumen_ofertas(p: dict) -> dict:
    resumen = p.get("Summary", {}) or {}
    bb = None
    for b in resumen.get("BuyBoxPrices", []) or []:
        if b.get("condition", "").lower() == "new":
            bb = float(b["LandedPrice"]["Amount"])
    vendedores = sum(n.get("OfferCount", 0) for n in resumen.get("NumberOfOffers", []) or []
                     if n.get("condition", "").lower() == "new")
    amazon_vende = any(o.get("SellerId") == "ATVPDKIKX0DER" for o in p.get("Offers", []) or [])
    return {"buy_box": bb, "vendedores": vendedores or None, "amazon_vende": amazon_vende}


def _resumen_comisiones(detalle: list) -> dict:
    comision = fba = 0.0
    for d in detalle or []:
        monto = float((d.get("FinalFee") or {}).get("Amount", 0) or 0)
        if d.get("FeeType") in ("ReferralFee", "VariableClosingFee"):
            comision += monto
        elif d.get("FeeType") in ("FBAFees", "FBAPerUnitFulfillmentFee"):
            fba += monto
    return {"comision": round(comision, 2), "tarifa_fba": round(fba, 2)}


def _resumen_catalogo(it: dict) -> dict:
    asin = it.get("asin")
    s = (it.get("summaries") or [{}])[0]
    attrs = it.get("attributes", {}) or {}

    def attr(nombre):
        v = attrs.get(nombre)
        return v[0].get("value") if isinstance(v, list) and v and isinstance(v[0], dict) else None

    unidades = attr("number_of_items") or attr("item_package_quantity")
    peso = None
    pw = attrs.get("item_package_weight") or attrs.get("item_weight")
    if isinstance(pw, list) and pw:
        v, u = pw[0].get("value"), (pw[0].get("unit") or "").lower()
        if v is not None:
            peso = float(v) * (2.20462 if "kilo" in u else 0.0625 if "ounce" in u else 0.00220462 if u == "grams" else 1)
    ranking = None
    for g in it.get("salesRanks", []) or []:
        for r in g.get("displayGroupRanks", []) or []:
            ranking = r.get("rank")
            break
    return {
        "asin": asin,
        "titulo": s.get("itemName"),
        "marca": s.get("brand") or s.get("brandName"),
        "unidades_paquete": int(unidades) if unidades else None,
        "categoria": s.get("websiteDisplayGroupName") or s.get("websiteDisplayGroup"),
        "ranking": ranking,
        "peso_lb": round(peso, 3) if peso else None,
    }

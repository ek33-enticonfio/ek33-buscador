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

    # ----------------------------------------------------------- precios
    def ofertas(self, asin: str) -> dict:
        j = self._call("GET", f"/products/pricing/v0/items/{asin}/offers", pausa=2.1, params={
            "MarketplaceId": config.MARKETPLACE_ID, "ItemCondition": "New"})
        p = j.get("payload", {})
        resumen = p.get("Summary", {})
        bb = None
        for b in resumen.get("BuyBoxPrices", []) or []:
            if b.get("condition", "").lower() == "new":
                bb = float(b["LandedPrice"]["Amount"])
        vendedores = sum(n.get("OfferCount", 0) for n in resumen.get("NumberOfOffers", []) or []
                         if n.get("condition", "").lower() == "new")
        amazon_vende = any(o.get("SellerId") == "ATVPDKIKX0DER" for o in p.get("Offers", []) or [])
        return {"buy_box": bb, "vendedores": vendedores or None, "amazon_vende": amazon_vende}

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
        comision = fba = 0.0
        for d in detalle:
            monto = float(d.get("FinalFee", {}).get("Amount", 0))
            if d.get("FeeType") == "ReferralFee":
                comision += monto
            elif d.get("FeeType") in ("FBAFees", "FBAPerUnitFulfillmentFee"):
                fba += monto
            elif d.get("FeeType") == "VariableClosingFee":
                comision += monto
        return {"comision": round(comision, 2), "tarifa_fba": round(fba, 2)}

    # ---------------------------------------------------- restricciones
    def restriccion(self, asin: str) -> str:
        """'si' (abierto), 'solicitar' (restringido) o 'por revisar'."""
        if not config.SELLER_ID:
            return "por revisar"
        j = self._call("GET", "/listings/2021-08-01/restrictions", pausa=0.25, params={
            "asin": asin, "sellerId": config.SELLER_ID,
            "marketplaceIds": config.MARKETPLACE_ID, "conditionType": "new_new"})
        return "solicitar" if j.get("restrictions") else "si"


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

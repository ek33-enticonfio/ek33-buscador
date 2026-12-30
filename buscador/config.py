"""Configuracion del Buscador.

Las llaves NUNCA van en el codigo: se leen de variables de entorno, que en
GitHub Actions vienen de Settings -> Secrets -> Actions (las pega Orlando).
"""
import os

# Supabase
SUPABASE_URL = os.environ.get("SUPABASE_URL", "https://rcnaztfwwrmngnxuavjf.supabase.co")
SUPABASE_SERVICE_KEY = os.environ.get("SUPABASE_SERVICE_KEY", "")

# Amazon SP-API (app privada de EK33, region Norteamerica)
SPAPI_CLIENT_ID = os.environ.get("SPAPI_CLIENT_ID", "")
SPAPI_CLIENT_SECRET = os.environ.get("SPAPI_CLIENT_SECRET", "")
SPAPI_REFRESH_TOKEN = os.environ.get("SPAPI_REFRESH_TOKEN", "")
SPAPI_ENDPOINT = "https://sellingpartnerapi-na.amazon.com"
MARKETPLACE_ID = "ATVPDKIKX0DER"          # Amazon.com
SELLER_ID = os.environ.get("SPAPI_SELLER_ID", "")

# Keepa (token incluido en la suscripcion actual: 1 por minuto)
KEEPA_API_KEY = os.environ.get("KEEPA_API_KEY", "")

# Identificacion honesta del robot ante las tiendas (contacto: el sitio web)
USER_AGENT = os.environ.get("BUSCADOR_USER_AGENT", "EK33-Buscador/1.0 (+https://www.ek33llc.com)")
SEGUNDOS_ENTRE_PAGINAS = float(os.environ.get("SEGUNDOS_ENTRE_PAGINAS", "3"))

# Reglas de EK33 (encargo de Orlando y Jesus, 21-dic-2026)
REGLAS = {
    "ganancia_min": 6.00,          # $ por unidad
    "roi_min": 0.20,               # 20 %
    "ventas_mes_min": 50,
    "amazon_bb_pct_max": 0.30,     # Amazon con <= 30 % del Buy Box en 90 dias
    "vendedores_min": 3,
    "vendedores_max": 25,
    "bb_caida_max": 0.15,          # promedio 90 d no mas de 15 % por debajo del actual
    "impuesto": 0.07,              # si la tienda no acepta el certificado de reventa FL
    "envio_amazon_por_lb": 0.50,
    "prep_por_unidad": 0.30,
    "riesgo_precio_tienda": 0.70,  # tienda < 70 % del Buy Box = riesgo de perder BB
    "max_ganadores_dia": 30,
    "ratio_precio_max": 3.0,       # Buy Box > 3 veces el precio de la tienda = pareo dudoso
    "parecido_min": 0.5,           # al menos la mitad de las palabras del titulo deben coincidir
    "dias_sin_repetir": 14,
    "subida_para_repetir": 2.00,   # se repite antes de 14 d solo si la ganancia sube > $2
}

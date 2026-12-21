# EK33 Buscador

Busca productos en tiendas y los compara contra Amazon. Corre solo de lunes a
sábado de madrugada (GitHub Actions) y guarda todo en Supabase.

## Cómo funciona

1. **Catálogo de la tienda** (`buscador/tiendas/`): Valley Vet por sitemap (despacio,
   respetando robots.txt); Zoro solo por el archivo de afiliados de CJ (su web tiene
   protección anti-robots y no se lee).
2. **Primer filtro, Amazon SP-API** (`buscador/amazon.py`): ASIN por UPC, Buy Box,
   vendedores, comisión y FBA. Solo lectura.
3. **Segundo filtro, Keepa** (`buscador/keepa.py`): historial de 90 días, solo para
   los finalistas (1 token/min de la suscripción actual).
4. **Reglas de EK33** (`buscador/reglas.py`): ganancia ≥ $6/u, ROI ≥ 20 %, ≥ 50
   ventas/mes, Amazon ≤ 30 % del Buy Box, 3–25 vendedores, Buy Box estable, sin
   comida ni medicina. Riesgos (hazmat, precio fuera de Amazon, paquete dudoso) se
   marcan, no descartan.
5. **Ganadores** quedan en la tabla `ganadores` para pasar a la pestaña
   "Agente – Comparador".

## Secretos (GitHub → Settings → Secrets → Actions)

Los pega Orlando. Nunca van en el código ni en el chat.

| Secreto | Qué es |
|---|---|
| `SUPABASE_URL` | URL del proyecto Supabase |
| `SUPABASE_SERVICE_KEY` | llave service_role de Supabase |
| `SPAPI_CLIENT_ID`, `SPAPI_CLIENT_SECRET` | credenciales LWA de la app "EK33 Buscador" |
| `SPAPI_REFRESH_TOKEN` | token de autorización de la app para la cuenta de EK33 |
| `SPAPI_SELLER_ID` | ID de vendedor de EK33 (para consultar restricciones) |
| `KEEPA_API_KEY` | llave de API de Keepa |

## Base de datos

Correr en el editor SQL de Supabase, en orden: `db/schema.sql`, `db/002_cola_y_tiendas.sql`, `db/003_permisos_service_role.sql`.

## Pruebas

```
pip install -r requirements.txt
python -m pytest -q
```

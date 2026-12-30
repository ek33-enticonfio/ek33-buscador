"""Cliente minimo de Supabase (PostgREST) con la llave de servicio."""
import time

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from . import config


class DB:
    def __init__(self, url: str | None = None, key: str | None = None):
        self.url = (url or config.SUPABASE_URL).rstrip("/") + "/rest/v1"
        key = key or config.SUPABASE_SERVICE_KEY
        if not key:
            raise RuntimeError("Falta SUPABASE_SERVICE_KEY (se pega en GitHub Secrets)")
        self.s = requests.Session()
        # Supabase gratis a veces corta la conexion: reintentar en vez de cortar la corrida
        reintentos = Retry(total=6, connect=6, read=6, backoff_factor=2,
                           status_forcelist=(502, 503, 504, 520, 522, 524),
                           allowed_methods=frozenset({"GET", "POST", "PATCH", "DELETE"}))
        self.s.mount("https://", HTTPAdapter(max_retries=reintentos))
        self.s.headers.update({
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        })

    def select(self, tabla: str, params: dict | None = None) -> list[dict]:
        """Trae filas paginando de 1000 en 1000 (Supabase nunca devuelve mas de
        1000 por consulta). Respeta 'limit' si viene; sin 'limit' trae todo."""
        params = dict(params or {})
        tope = int(params.pop("limit")) if "limit" in params else None
        salida, desde = [], 0
        while True:
            pagina = 1000 if tope is None else min(1000, tope - len(salida))
            if pagina <= 0:
                break
            for intento in range(4):                       # 500 = la base estaba ocupada: esperar y repetir
                r = self.s.get(f"{self.url}/{tabla}", params={**params, "limit": pagina, "offset": desde},
                               timeout=120)
                if r.status_code != 500:
                    break
                time.sleep(15 * (intento + 1))
            r.raise_for_status()
            filas = r.json()
            salida.extend(filas)
            if len(filas) < pagina:
                break
            desde += len(filas)
        return salida

    def upsert(self, tabla: str, filas: list[dict] | dict, on_conflict: str | None = None,
               devolver: bool = True) -> list[dict]:
        if isinstance(filas, dict):
            filas = [filas]
        if not filas:
            return []
        params = {"on_conflict": on_conflict} if on_conflict else {}
        prefer = "resolution=merge-duplicates," + ("return=representation" if devolver else "return=minimal")
        r = self.s.post(f"{self.url}/{tabla}", params=params, json=filas,
                        headers={"Prefer": prefer}, timeout=120)
        r.raise_for_status()
        return r.json() if devolver else []

    def insert(self, tabla: str, fila: dict) -> dict:
        r = self.s.post(f"{self.url}/{tabla}", json=fila,
                        headers={"Prefer": "return=representation"}, timeout=60)
        r.raise_for_status()
        return r.json()[0]

    def update(self, tabla: str, filtro: dict, cambios: dict) -> None:
        r = self.s.patch(f"{self.url}/{tabla}", params=filtro, json=cambios, timeout=60)
        r.raise_for_status()

    def tienda(self, nombre: str) -> dict:
        filas = self.select("tiendas", {"nombre": f"eq.{nombre}", "select": "*"})
        if not filas:
            raise RuntimeError(f"La tienda {nombre} no esta en la tabla tiendas")
        return filas[0]

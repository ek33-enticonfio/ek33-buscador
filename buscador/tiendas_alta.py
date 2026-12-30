"""Alta de tiendas desde db/tiendas.json y lista de tiendas activas para la corrida.

  python -m buscador.tiendas_alta alta     # crea o actualiza las tiendas del archivo
  python -m buscador.tiendas_alta lista    # imprime la lista JSON de tiendas activas (para GitHub)
"""
import json
import os
import sys

from .db import DB

ARCHIVO = os.path.join(os.path.dirname(__file__), "..", "db", "tiendas.json")


def alta(db: DB) -> None:
    with open(ARCHIVO, encoding="utf-8") as f:
        tiendas = json.load(f)
    filas = [{
        "nombre": t["nombre"], "nicho": t["nicho"], "url": t["url"], "fuente": "sitemap", "activa": True,
        "excluir_comida_medicina": bool(t.get("excluir_comida_medicina")),
        "marca_propia": t.get("marca_propia"), "paginas_por_noche": t.get("paginas_por_noche", 2500),
    } for t in tiendas]
    db.upsert("tiendas", filas, on_conflict="nombre", devolver=False)
    print(f"Tiendas: {len(filas)} dadas de alta o actualizadas")


def lista(db: DB) -> None:
    activas = db.select("tiendas", {"select": "nombre", "activa": "is.true", "fuente": "eq.sitemap",
                                     "order": "id.asc"})
    nombres = [t["nombre"] for t in activas]
    salida = os.environ.get("GITHUB_OUTPUT")
    if salida:
        with open(salida, "a", encoding="utf-8") as f:
            f.write(f"tiendas={json.dumps(nombres)}\n")
    print(f"Tiendas activas: {len(nombres)}")


if __name__ == "__main__":
    db = DB()
    {"alta": alta, "lista": lista}[sys.argv[1]](db)

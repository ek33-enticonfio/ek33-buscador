"""Ayudas de texto: UPC, tamano de paquete y exclusiones por palabra."""
import re

_PACK_PATTERNS = [
    r"\b(?:pack|pk|package|case|box|set)\s*(?:of\s*)?(\d{1,4})\b",
    r"\b(\d{1,4})\s*[- ]?(?:pack|pk|ct|count|pcs|pieces|piece|pc|units?)\b",
    r"\b(\d{1,4})\s*/\s*(?:pk|pack|case|box|bx|cs)\b",
    r"\b(?:qty|quantity)\s*[:]?\s*(\d{1,4})\b",
]

# Comida y medicinas: el encargo las excluye (mascotas: nada de comida ni medicinas)
_EXCLUIR = [
    r"\bdewormer\b", r"\bivermectin\b", r"\bvaccine\b", r"\bantibiotic", r"\bpenicillin\b",
    r"\bprescription\b", r"\brx\b", r"\bmedicat", r"\binjectable\b", r"\binjection\b",
    r"\bpharmacy\b", r"\bdog food\b", r"\bcat food\b", r"\bhorse feed\b", r"\bfeed\b",
    r"\bkibble\b", r"\btreats?\b", r"\bsupplement\b", r"\bpaste\b.*\bworm",
    r"\bflea\b.*\btick\b.*\b(chew|tablet)", r"\btablets?\b", r"\bcapsules?\b",
]
_HAZMAT = [r"\baerosol\b", r"\bflammable\b", r"\bspray paint\b", r"\bpropane\b",
           r"\blithium\b", r"\bbattery\b", r"\bfuel\b", r"\bsolvent\b", r"\bbleach\b",
           r"\binsecticide\b", r"\bpesticide\b", r"\bfly spray\b"]


def limpiar_upc(valor: str | None) -> str | None:
    """Solo digitos, sin ceros a la izquierda. Acepta UPC-A, EAN-13 y GTIN-14."""
    if not valor:
        return None
    d = re.sub(r"\D", "", str(valor))
    if not 8 <= len(d.lstrip("0")) <= 14 or len(d) > 14:
        return None
    d = d.lstrip("0")
    return d or None


def upc_12(valor: str | None) -> str | None:
    """Version de 12 digitos (con ceros) para buscar en Amazon."""
    u = limpiar_upc(valor)
    if not u:
        return None
    return u.zfill(12) if len(u) <= 12 else u.zfill(13)


def unidades_en_titulo(titulo: str | None) -> int | None:
    if not titulo:
        return None
    t = titulo.lower()
    for p in _PACK_PATTERNS:
        m = re.search(p, t)
        if m:
            n = int(m.group(1))
            if 1 <= n <= 1000:
                return n
    return None


def es_comida_o_medicina(*textos: str | None) -> bool:
    t = " ".join(x for x in textos if x).lower()
    return any(re.search(p, t) for p in _EXCLUIR)


def es_hazmat(*textos: str | None) -> bool:
    t = " ".join(x for x in textos if x).lower()
    return any(re.search(p, t) for p in _HAZMAT)

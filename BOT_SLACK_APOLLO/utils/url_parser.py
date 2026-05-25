import re
from typing import Optional, Tuple, List
from urllib.parse import unquote, urlparse

# Apollo maneja URLs con hash routing: app.apollo.io/#/contacts/{id}
# Tambien puede usar aliases como /people/{id} para contactos.
_APOLLO_RECORD_RE = re.compile(
    r"(?:^|/)(contacts|people|accounts|organizations|companies)/([A-Za-z0-9_-]+)(?:$|[/?#])",
    re.IGNORECASE,
)
_ROUTE_RECORD_TYPES = {
    "contacts": "contact",
    "people": "contact",
    "accounts": "account",
    "organizations": "account",
    "companies": "account",
}

# Slack a veces envuelve URLs en <URL|texto> o solo <URL>
_SLACK_URL_RE = re.compile(r"<(https?://[^|>]+)(?:\|[^>]*)?>|https?://[^\s<>]+")
_TRAILING_URL_PUNCTUATION = ".,;:)]}'\""


def _clean_urls_from_slack(text: str) -> List[str]:
    """Extrae URLs crudas del texto de Slack (maneja el formato <URL|label>)."""
    urls = []
    for match in _SLACK_URL_RE.finditer(text):
        # Si es <URL|label>, el grupo 1 tiene la URL limpia
        url = match.group(1) if match.group(1) else match.group(0)
        urls.append(url.strip().strip(_TRAILING_URL_PUNCTUATION))
    return urls


def parse_apollo_url(url: str) -> Optional[Tuple[str, str]]:
    """
    Dado un string de URL, retorna (tipo, id) o None.
    tipo es 'contact' o 'account'.
    """
    parsed_url = urlparse(url)
    if parsed_url.netloc.lower() != "app.apollo.io":
        return None

    route_candidates = [
        unquote(parsed_url.fragment),
        unquote(parsed_url.path),
    ]

    for route in route_candidates:
        m = _APOLLO_RECORD_RE.search(route)
        if m:
            route_type = m.group(1).lower()
            return (_ROUTE_RECORD_TYPES[route_type], m.group(2))

    return None


def extract_apollo_records(text: str) -> List[Tuple[str, str]]:
    """
    Extrae todos los (tipo, id) de Apollo únicos desde un texto de mensaje de Slack.
    Preserva el orden de aparición y elimina duplicados.
    """
    results: List[Tuple[str, str]] = []
    seen: set = set()

    for url in _clean_urls_from_slack(text):
        parsed = parse_apollo_url(url)
        if parsed and parsed not in seen:
            seen.add(parsed)
            results.append(parsed)

    return results


def build_apollo_url(record_type: str, record_id: str) -> str:
    """Construye la URL de Apollo para un contacto o cuenta."""
    plural = "contacts" if record_type == "contact" else "accounts"
    return f"https://app.apollo.io/#/{plural}/{record_id}"

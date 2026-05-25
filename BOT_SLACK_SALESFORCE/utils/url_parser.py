import re
from typing import List, Optional, Tuple
from urllib.parse import urlparse

_SLACK_URL_RE = re.compile(r"<(https?://[^|>]+)(?:\|[^>]*)?>|https?://\S+")
_SALESFORCE_HOST_RE = re.compile(r"(^|\.)((salesforce|force)\.com)$", re.IGNORECASE)
_LIGHTNING_RECORD_RE = re.compile(
    r"/lightning/r/([^/]+)/([A-Za-z0-9]{15,18})(?:/|$)",
    re.IGNORECASE,
)
_CLASSIC_RECORD_RE = re.compile(r"/([A-Za-z0-9]{15,18})(?:\b|/|\?|#|$)")

_OBJECT_BY_PREFIX = {
    "001": "Account",
    "00Q": "Lead",
}


def _clean_urls_from_slack(text: str) -> List[str]:
    urls = []
    for match in _SLACK_URL_RE.finditer(text):
        url = match.group(1) if match.group(1) else match.group(0)
        urls.append(url)
    return urls


def infer_salesforce_object(record_id: str) -> Optional[str]:
    return _OBJECT_BY_PREFIX.get(record_id[:3])


def _is_salesforce_host(hostname: str) -> bool:
    return bool(_SALESFORCE_HOST_RE.search(hostname))


def _extract_record_from_url(url: str) -> Optional[Tuple[str, str, str]]:
    parsed = urlparse(url)
    if not parsed.hostname or not _is_salesforce_host(parsed.hostname):
        return None

    lightning_match = _LIGHTNING_RECORD_RE.search(parsed.path)
    if lightning_match:
        object_type = lightning_match.group(1)
        record_id = lightning_match.group(2)
        return object_type, record_id, url

    classic_match = _CLASSIC_RECORD_RE.search(parsed.path)
    if classic_match:
        record_id = classic_match.group(1)
        return infer_salesforce_object(record_id) or "record", record_id, url

    return None


def extract_salesforce_records(text: str) -> List[Tuple[str, str, str]]:
    results: List[Tuple[str, str, str]] = []
    seen: set[Tuple[str, str, str]] = set()

    for url in _clean_urls_from_slack(text):
        record = _extract_record_from_url(url)
        if not record:
            continue

        if record not in seen:
            seen.add(record)
            results.append(record)

    return results

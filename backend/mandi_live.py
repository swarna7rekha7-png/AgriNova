
import hashlib
import json
import logging
import threading
import time
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from urllib.error import URLError

BASE_URL = "https://data.opentelugu.org"
INDEX_URL = f"{BASE_URL}/v1/index.json"

TIMEOUT = 20
MAX_FILE_SIZE = 20 * 1024 * 1024
CACHE_SECONDS = 900

logger = logging.getLogger("agrinova.mandi")

STATE_KEYS = {
    "Andhra Pradesh": "ap",
    "Telangana": "tg",
}

_cache = {}
_cache_lock = threading.Lock()


class MandiFeedError(Exception):
    pass


def _download(url):
    request = Request(
        url,
        headers={
            "User-Agent": "AgriNova/1.0",
            "Accept": "application/json",
        },
    )

    try:
        with urlopen(request, timeout=TIMEOUT) as response:
            data = response.read(MAX_FILE_SIZE + 1)

        if len(data) > MAX_FILE_SIZE:
            raise MandiFeedError("Feed exceeds the maximum permitted size.")

        return data

    except (URLError, TimeoutError, OSError) as exc:
        raise MandiFeedError(f"Feed download failed: {exc}") from exc


def _get_revision(state):
    key = STATE_KEYS.get(state)

    if not key:
        raise MandiFeedError(f"Unsupported state: {state}")

    try:
        index = json.loads(_download(INDEX_URL).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MandiFeedError("Invalid feed index JSON.") from exc

    mandi_kind = index.get("kinds", {}).get("mandi-prices")

    if not isinstance(mandi_kind, dict):
        raise MandiFeedError("Mandi prices not found in feed index.")

    revision = mandi_kind.get("keys", {}).get(key)

    if not isinstance(revision, dict):
        raise MandiFeedError(f"No feed revision found for {state}.")

    path = revision.get("path")
    expected_hash = revision.get("sha256")
    expected_size = revision.get("size")

    if (
        not isinstance(path, str)
        or not path.startswith(f"/v1/mandi-prices/{key}.r")
        or not path.endswith(".json")
    ):
        raise MandiFeedError("Invalid published feed path.")

    if not isinstance(expected_hash, str) or len(expected_hash) != 64:
        raise MandiFeedError("Invalid published SHA-256.")

    if not isinstance(expected_size, int) or expected_size <= 0:
        raise MandiFeedError("Invalid published file size.")

    status = revision.get("status")

    if status not in ("checked", "provisional"):
        raise MandiFeedError(f"Unusable feed status: {status}")

    return {
        "url": BASE_URL + path,
        "sha256": expected_hash.lower(),
        "size": expected_size,
        "status": status,
        "revision": revision.get("revision"),
        "date": revision.get("date"),
        "key": key,
    }


def fetch_state_feed(state):
    revision = _get_revision(state)
    raw = _download(revision["url"])

    if len(raw) != revision["size"]:
        raise MandiFeedError("Feed file size verification failed.")

    actual_hash = hashlib.sha256(raw).hexdigest()

    if actual_hash != revision["sha256"]:
        raise MandiFeedError("Feed SHA-256 verification failed.")

    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MandiFeedError("Invalid mandi feed JSON.") from exc

    if not isinstance(payload, dict):
        raise MandiFeedError("Unexpected feed structure.")

    if payload.get("kind") != "mandi-prices":
        raise MandiFeedError("Feed identity verification failed.")

    if payload.get("key") != revision["key"]:
        raise MandiFeedError("Feed state verification failed.")

    if payload.get("revision") != revision["revision"]:
        raise MandiFeedError("Feed revision verification failed.")

    data = payload.get("data")

    if not isinstance(data, dict):
        raise MandiFeedError("Feed price data is not an object.")

    prices = data.get("prices")

    if not isinstance(prices, list):
        raise MandiFeedError("Feed price records are missing.")

    return {
        "state": state,
        "source": "Open Telugu AGMARKNET mirror",
        "source_type": "independent third-party mirror",
        "source_url": revision["url"],
        "status": revision["status"],
        "revision": revision["revision"],
        "date": revision["date"],
        "checked": payload.get("checked"),
        "taken": payload.get("taken"),
        "unit": data.get("unit"),
        "data": data,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }


def get_state_feed(state, force_refresh=False):
    now = time.time()

    with _cache_lock:
        cached = _cache.get(state)

        if (
            cached
            and not force_refresh
            and now - cached["cached_at"] < CACHE_SECONDS
        ):
            return cached["feed"]

    feed = fetch_state_feed(state)

    with _cache_lock:
        _cache[state] = {
            "feed": feed,
            "cached_at": time.time(),
        }

    return feed


def get_live_mandi_records(force_refresh=False):
    records = []
    errors = {}
    feed_status = {}

    for state in STATE_KEYS:
        try:
            feed = get_state_feed(state, force_refresh=force_refresh)

            feed_status[state] = {
                "available": True,
                "revision": feed["revision"],
                "date": feed["date"],
                "status": feed["status"],
                "fetched_at": feed["fetched_at"],
                "source": feed["source"],
            }

            if feed["status"] != "checked":
                errors[state] = "Feed is provisional; records were not imported."
                continue

            for item in feed["data"]["prices"]:
                if not isinstance(item, dict):
                    continue

                district = str(item.get("district") or "").strip()
                market = str(item.get("market") or "").strip()
                commodity = str(item.get("commodity") or "").strip()

                if not district or not market or not commodity:
                    continue

                def number(value):
                    try:
                        result = float(value)
                        if result != result or abs(result) == float("inf"):
                            return None
                        return result
                    except (TypeError, ValueError):
                        return None

                minimum = number(item.get("min"))
                maximum = number(item.get("max"))
                modal = number(item.get("modal"))

                date_value = str(item.get("date") or "").strip()

                if not date_value:
                    continue

                records.append({
                    "state": state,
                    "district": district,
                    "market": market,
                    "commodity": commodity,
                    "variety": str(item.get("variety") or "").strip(),
                    "grade": str(item.get("grade") or "").strip(),
                    "arrival_date": date_value,
                    "minimum_price": minimum,
                    "maximum_price": maximum,
                    "modal_price": modal,
                    "source": "Open Telugu AGMARKNET mirror",
                    "source_type": "third-party mirror",
                    "source_url": feed["source_url"],
                    "source_revision": feed["revision"],
                    "price_unit": feed["unit"],
                    "record_id": item.get("id"),
                })

        except MandiFeedError as exc:
            logger.warning("Mandi feed unavailable for %s: %s", state, exc)
            errors[state] = str(exc)

        except Exception:
            logger.exception("Unexpected mandi feed error for %s", state)
            errors[state] = "Unexpected feed processing error."

    return {
        "records": records,
        "errors": errors,
        "feed_status": feed_status,
        "source_note": (
            "Supplementary recent observations are republished by Open Telugu "
            "from AGMARKNET. Open Telugu is an independent third-party publisher, "
            "not a Government of India API."
        ),
    }


def get_feed_status(force_refresh=False):
    result = get_live_mandi_records(force_refresh=force_refresh)

    return {
        "success": bool(result["feed_status"]),
        "feeds": result["feed_status"],
        "errors": result["errors"],
        "records_available": len(result["records"]),
        "source_note": result["source_note"],
    }

from decimal import Decimal, InvalidOperation
from hashlib import sha256
from urllib.parse import urlencode

from django.conf import settings
from django.core.cache import cache

from .providers import ProviderError, request_json

NUTRIENTS = {"kcal": "energy-kcal_100g", "protein": "proteins_100g",
             "carbs": "carbohydrates_100g", "fat": "fat_100g"}
FIELDS = "code,product_name,nutriments,serving_quantity,serving_quantity_unit"


def totals(entries):
    entries = list(entries)
    result = {}
    for name in NUTRIENTS:
        known = [getattr(row, name) * row.grams / 100 for row in entries
                 if getattr(row, name) is not None]
        result[name] = {
            "value": round(sum(known), 1) if known else None,
            "missing": len(entries) - len(known),
        }
    return result


def normalized_number(value, maximum):
    try:
        number = Decimal(str(value))
        if number.is_finite() and 0 <= number <= maximum:
            return str(round(number, 2))
    except InvalidOperation:
        pass
    return ""


def discover(query):
    barcode = query.isascii() and query.isdigit()
    if barcode and not 8 <= len(query) <= 14:
        raise ProviderError("Enter an 8 to 14 digit barcode.")
    key = "off:" + sha256(query.casefold().encode()).hexdigest()
    cached = cache.get(key)
    if cached is not None:
        return cached
    # Reserve one of the shared request slots before contacting Open Food Facts.
    limit = 15 if barcode else 10
    for slot in range(limit):
        if cache.add(f"off-slot:{barcode}:{slot}", True, 60):
            break
    else:
        raise ProviderError("Food lookup is busy. Try again in a minute or log food manually.")
    headers = {"User-Agent": "PersonalGymTrackV2/1.0 (" + (
        settings.OPEN_FOOD_FACTS_CONTACT or "https://github.com/Job-SJ/PERSONALGYMTRACKV2"
    ) + ")"}
    origin = "https://world.openfoodfacts.org"
    if barcode:
        url = f"{origin}/api/v2/product/{query}.json?" + urlencode({"fields": FIELDS})
    else:
        url = "https://search.openfoodfacts.org/search?" + urlencode({
            "q": query, "page_size": 12, "fields": FIELDS,
        })
    try:
        response = request_json(url, headers=headers)
    except ProviderError as error:
        if not barcode or error.status != 404:
            raise
        response = {}
    products = [response.get("product")] if barcode else response.get("hits")
    if not isinstance(products, list):
        raise ProviderError("Open Food Facts returned an unexpected response.")
    results = []
    for row in products[:12]:
        if not isinstance(row, dict) or not row.get("product_name"):
            continue
        code = str(row.get("code", ""))
        if not (code.isascii() and code.isdigit() and 8 <= len(code) <= 14):
            continue
        nutrients = row.get("nutriments")
        if not isinstance(nutrients, dict):
            nutrients = {}
        result = {"name": str(row["product_name"])[:150], "barcode": code}
        for field, remote in NUTRIENTS.items():
            result[field] = normalized_number(nutrients.get(remote), 1000 if field == "kcal" else 100)
        serving = ""
        if row.get("serving_quantity_unit") == "g":
            serving = normalized_number(row.get("serving_quantity"), 10000)
        result["grams"] = serving if serving and Decimal(serving) > 0 else "100"
        results.append(result)
    cache.set(key, results, timeout=(86400 if barcode else 3600) if results else 300)
    return results

"""Exact minimum-chain cover over found evidence, with explicit manual assignments."""
from hashlib import sha256
from itertools import combinations

from retailers import commercial_result, shopping_product

STRATEGIES = {"fewest", "lowest", "balanced"}


def product_key(name):
    return sha256(name.encode("utf-8")).hexdigest()[:16]


def purchase_plan(shopping, stored, retailers, pins=None, *, language="it", ignore_stale_pins=False,
                  strategy="fewest", price_for=None):
    pins = pins or {}
    products = {item["name"]: shopping_product(item, language) for item in shopping}
    requested = list(dict.fromkeys((stored or {}).get("requested", [])))
    requested = [name for name in requested if name in products]
    preferred = set((stored or {}).get("preferred", []))
    stores = {store["id"]: store for store in retailers}
    candidates = {name: {} for name in requested}
    listings = {name: {} for name in requested}
    for search in (stored or {}).get("searches", []):
        name = search.get("product")
        if name not in candidates:
            continue
        for raw in search.get("results", []):
            hit = commercial_result(raw, products[name], retailers, language=language)
            if not hit:
                continue
            hit["queried_at"] = search.get("queried_at", "")
            listings[name].setdefault(hit["url"], hit)
    for name, matches in listings.items():
        for hit in matches.values():
            sid = hit["retailer_id"]
            previous = candidates[name].get(sid)
            if previous is None:
                candidates[name][sid] = hit
                continue
            if hit["evidence_type"] != previous["evidence_type"]:
                if hit["evidence_type"] == "product_page":
                    candidates[name][sid] = hit
            elif price_for:
                price, old_price = price_for(name, hit), price_for(name, previous)
                if price is not None and (old_price is None or (strategy != "fewest" and price < old_price)):
                    candidates[name][sid] = hit
    eligible = {}
    for name, options in candidates.items():
        product_pages = {key: hit for key, hit in options.items() if hit["evidence_type"] == "product_page"}
        relevant = product_pages or options
        primary = {key: hit for key, hit in relevant.items() if key in preferred}
        eligible[name] = relevant if strategy == "lowest" and price_for else primary or relevant
    # Manual choices can select any found candidate, including a fallback retailer.
    for name, store_id in pins.items():
        if name not in candidates or store_id not in candidates[name]:
            if ignore_stale_pins:
                continue
            raise ValueError("La tienda elegida no tiene una ficha pertinente para ese producto. Vuelve a revisar los resultados.")
        eligible[name] = {store_id: candidates[name][store_id]}
    coverable = [name for name in requested if eligible[name]]
    ids = sorted({store_id for name in coverable for store_id in eligible[name]})
    prices = {(name, sid): price_for(name, hit) for name in coverable for sid, hit in eligible[name].items()} if price_for else {}
    if not any(price is not None for price in prices.values()):
        strategy = "fewest"

    def pick(name, combo):
        def rank(sid):
            price = prices.get((name, sid))
            evidence = eligible[name][sid]["evidence_type"] != "product_page"
            fallback = (evidence, sid not in preferred, sid)
            return (price is None, price or 0, *fallback) if strategy != "fewest" and prices else fallback
        return min((sid for sid in combo if sid in eligible[name]), key=rank)

    best = ()
    # Enumerate retailer combinations since the cart can have many more products.
    for size in range(1, len(ids) + 1) if strategy != "lowest" else ():
        choices = [combo for combo in combinations(ids, size) if all(set(combo) & eligible[name].keys() for name in coverable)]
        if choices:
            def score(combo):
                weak = sum(not any(eligible[name][sid]["evidence_type"] == "product_page" for sid in combo if sid in eligible[name]) for name in coverable)
                fallback = (weak, sum(sid not in preferred for sid in combo), combo)
                if strategy == "balanced" and prices:
                    totals = [prices.get((name, pick(name, combo))) for name in coverable]
                    return sum(value is None for value in totals), sum(value or 0 for value in totals), *fallback
                return fallback
            best = min(choices, key=score)
            break
    assignments = {name: pick(name, best or ids) for name in coverable}
    groups = []
    for sid in sorted(set(assignments.values())):
        entries = [{**item, "hit": candidates[item["name"]][sid], "key": product_key(item["name"])} for item in shopping if assignments.get(item["name"]) == sid]
        if entries:
            groups.append({"store": stores[sid], "items": entries})
    rows = [{"name": name, "term": products[name], "key": product_key(name), "candidates": candidates[name],
             "listings": list(listings[name].values()), "selected": assignments.get(name),
             "pinned": pins.get(name) if pins.get(name) in candidates[name] else None,
             "hit": candidates[name].get(assignments.get(name))} for name in requested]
    return {"groups": groups, "rows": rows, "assignments": assignments, "covered": len(assignments),
            "total": len(requested), "missing": [name for name in requested if not candidates[name]],
            "unsearched": [name for name in dict.fromkeys(item["name"] for item in shopping) if name not in requested],
            "store_count": len(groups)}

import math
from typing import Any

from fastapi import HTTPException, status


EARTH_RADIUS_METERS = 6_371_000.0


def haversine_distance_meters(
    lat1: float,
    lon1: float,
    lat2: float,
    lon2: float,
) -> float:
    """Calculate great-circle distance in meters between two WGS84 coordinates."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)

    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * (math.sin(d_lambda / 2.0) ** 2)
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return EARTH_RADIUS_METERS * c


def validate_coordinates(latitude: float | None, longitude: float | None) -> tuple[float, float]:
    """Validate latitude and longitude ranges."""
    if latitude is None or longitude is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Latitude and longitude are required.",
        )
    try:
        lat = float(latitude)
        lng = float(longitude)
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid latitude or longitude.",
        )

    if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lng <= 180.0):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Coordinates out of valid range.",
        )
    if math.isnan(lat) or math.isnan(lng):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid coordinates.",
        )
    return lat, lng


def is_flash_help_category_name(name: str | None) -> bool:
    """Match Flash Help category names case-insensitively without hard-coded IDs."""
    normalized = " ".join(str(name or "").strip().lower().replace("_", " ").split())
    return normalized == "flash help" or "flash help" in normalized


def parse_numeric_price(raw_price: Any) -> float:
    """Extract numeric rupee amount from values like '₹300', '300', or 300.0."""
    if raw_price is None:
        return 0.0
    if isinstance(raw_price, (int, float)):
        return float(raw_price)
    cleaned = "".join(ch for ch in str(raw_price) if ch.isdigit() or ch == ".")
    if not cleaned:
        return 0.0
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


def parse_tax_percent(raw_tax: Any) -> float:
    """Parse tax percentage from values like '5%', '5', or None."""
    if raw_tax is None:
        return 0.0
    cleaned = str(raw_tax).replace("%", "").strip()
    if not cleaned:
        return 0.0
    try:
        return max(0.0, float(cleaned))
    except ValueError:
        return 0.0


def _derive_service_types(services: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Derive ordered unique service types dynamically from a list of services."""
    type_map: dict[str, dict[str, Any]] = {}
    for svc in services:
        raw_type = str(svc.get("service_type") or "").strip()
        if not raw_type:
            continue
        existing = type_map.get(raw_type)
        icon = svc.get("category_icon_url") or None
        order = svc.get("category_order")
        order_val = int(order) if order is not None else 9999
        if existing is None:
            type_map[raw_type] = {
                "value": raw_type,
                "label": raw_type,
                "icon_url": icon,
                "banner_url": svc.get("service_type_banner_url") or None,
                "order": order_val,
                "main_category_id": svc.get("main_category_id"),
            }
        else:
            if not existing["icon_url"] and icon:
                existing["icon_url"] = icon
            if not existing["banner_url"] and svc.get("service_type_banner_url"):
                existing["banner_url"] = svc.get("service_type_banner_url")
            if order_val < existing["order"]:
                existing["order"] = order_val

    result = list(type_map.values())
    result.sort(key=lambda item: (item["order"], item["label"].lower()))
    return result


def fetch_flash_help_catalogue(client: Any) -> dict[str, Any]:
    """
    Fetch Flash Help categories, service types, and services from the Admin-managed
    main_categories, services, and flash_help_hub_services tables.
    Never returns unrelated regular cleaning services.
    """
    mc_resp = (
        client.table("main_categories")
        .select("*")
        .order("sort_order", desc=False)
        .execute()
    )
    all_categories = mc_resp.data or []

    mapped_category_ids: set[str] = set()
    try:
        map_resp = (
            client.table("flash_help_hub_services")
            .select("category_id")
            .eq("is_active", True)
            .execute()
        )
        for row in map_resp.data or []:
            cid = row.get("category_id")
            if cid:
                mapped_category_ids.add(str(cid))
    except Exception:
        # Catalogue still loads from main_categories + services if hub mappings table is absent.
        pass

    fh_categories = [
        cat
        for cat in all_categories
        if is_flash_help_category_name(cat.get("name"))
        or str(cat.get("id") or "") in mapped_category_ids
    ]
    fh_category_ids = [str(cat["id"]) for cat in fh_categories if cat.get("id")]

    if not fh_category_ids:
        return {
            "categories": [],
            "service_types": [],
            "services": [],
            "category_ids": [],
        }

    svc_resp = (
        client.table("services")
        .select("*")
        .in_("main_category_id", fh_category_ids)
        .order("category_order", desc=False)
        .order("sort_order", desc=False)
        .execute()
    )
    fh_services = svc_resp.data or []
    service_types = _derive_service_types(fh_services)

    return {
        "categories": fh_categories,
        "service_types": service_types,
        "services": fh_services,
        "category_ids": fh_category_ids,
    }


def _serialize_hub(hub: dict[str, Any], distance_meters: float) -> dict[str, Any]:
    return {
        "id": str(hub["id"]),
        "building_name": hub.get("building_name") or "",
        "address": hub.get("address") or "",
        "latitude": float(hub["latitude"]),
        "longitude": float(hub["longitude"]),
        "radius_meters": int(round(float(hub["radius_meters"]))),
        "distance_meters": round(distance_meters, 2),
        "configured_female_partner_count": int(
            hub.get("configured_female_partner_count") or 0
        ),
        "is_active": bool(hub.get("is_active")),
    }


def evaluate_flash_help_availability(
    client: Any,
    latitude: float,
    longitude: float,
) -> dict[str, Any]:
    """
    Determine whether the customer's coordinates fall inside any active Flash Help hub
    using the Haversine distance and Admin-configured radius_meters.
    """
    lat, lng = validate_coordinates(latitude, longitude)

    hubs_resp = (
        client.table("flash_help_hubs")
        .select("*")
        .eq("is_active", True)
        .execute()
    )
    active_hubs = hubs_resp.data or []

    covering_hubs: list[tuple[float, dict[str, Any]]] = []
    for hub in active_hubs:
        hub_lat = hub.get("latitude")
        hub_lng = hub.get("longitude")
        raw_radius = hub.get("radius_meters")
        if hub_lat is None or hub_lng is None or raw_radius is None:
            continue
        try:
            radius_meters = float(raw_radius)
            h_lat = float(hub_lat)
            h_lng = float(hub_lng)
        except (TypeError, ValueError):
            continue
        if radius_meters <= 0:
            continue

        dist = haversine_distance_meters(lat, lng, h_lat, h_lng)
        if dist <= radius_meters:
            covering_hubs.append((dist, hub))

    if not covering_hubs:
        return {
            "available": False,
            "reason": "OUTSIDE_SERVICE_AREA",
            "hub": None,
            "eligible_hubs": [],
            "categories": [],
            "service_types": [],
            "services": [],
            "mapped_service_ids": [],
        }

    covering_hubs.sort(key=lambda item: (item[0], str(item[1].get("id") or "")))
    catalogue = fetch_flash_help_catalogue(client)
    fh_services_by_id = {
        str(svc["id"]): svc for svc in catalogue["services"] if svc.get("id")
    }
    fh_categories_by_id = {
        str(cat["id"]): cat for cat in catalogue["categories"] if cat.get("id")
    }

    covering_hub_ids = [str(hub["id"]) for _, hub in covering_hubs if hub.get("id")]
    mappings_resp = (
        client.table("flash_help_hub_services")
        .select("*")
        .in_("hub_id", covering_hub_ids)
        .eq("is_active", True)
        .execute()
    )
    mapping_rows = mappings_resp.data or []

    services_by_hub: dict[str, list[dict[str, Any]]] = {hid: [] for hid in covering_hub_ids}
    seen_per_hub: dict[str, set[str]] = {hid: set() for hid in covering_hub_ids}

    for row in mapping_rows:
        hid = str(row.get("hub_id") or "")
        sid = str(row.get("service_id") or "")
        cid = str(row.get("category_id") or "")
        if hid not in services_by_hub or not sid or sid in seen_per_hub[hid]:
            continue
        svc = fh_services_by_id.get(sid)
        if not svc:
            continue
        if cid and svc.get("main_category_id") and str(svc["main_category_id"]) != cid:
            continue
        seen_per_hub[hid].add(sid)
        services_by_hub[hid].append(svc)

    eligible_entries: list[tuple[float, dict[str, Any], list[dict[str, Any]]]] = []
    for dist, hub in covering_hubs:
        hid = str(hub.get("id") or "")
        mapped_svcs = services_by_hub.get(hid, [])
        if mapped_svcs:
            eligible_entries.append((dist, hub, mapped_svcs))

    if not eligible_entries:
        return {
            "available": False,
            "reason": "NO_ACTIVE_SERVICES_MAPPED",
            "hub": None,
            "eligible_hubs": [_serialize_hub(h, d) for d, h in covering_hubs],
            "categories": [],
            "service_types": [],
            "services": [],
            "mapped_service_ids": [],
        }

    # Closest eligible covering hub with active mapped services
    best_dist, best_hub, best_services = eligible_entries[0]
    best_services_sorted = sorted(
        best_services,
        key=lambda s: (
            int(s["category_order"]) if s.get("category_order") is not None else 9999,
            int(s["sort_order"]) if s.get("sort_order") is not None else 9999,
            str(s.get("title") or "").lower(),
        ),
    )

    used_cat_ids = {
        str(s.get("main_category_id"))
        for s in best_services_sorted
        if s.get("main_category_id")
    }
    hub_categories = [
        fh_categories_by_id[cid]
        for cid in catalogue["category_ids"]
        if cid in used_cat_ids and cid in fh_categories_by_id
    ]

    return {
        "available": True,
        "reason": "ELIGIBLE_HUB_FOUND",
        "hub": _serialize_hub(best_hub, best_dist),
        "eligible_hubs": [_serialize_hub(h, d) for d, h, _ in eligible_entries],
        "categories": hub_categories,
        "service_types": _derive_service_types(best_services_sorted),
        "services": best_services_sorted,
        "mapped_service_ids": [str(s["id"]) for s in best_services_sorted],
    }


def _resolve_trusted_coupon_discount(
    client: Any,
    coupon_code: str | None,
    promotional_banner_id: str | None,
    phone_number: str | None,
    trusted_items: list[dict[str, Any]],
) -> float:
    """Compute trusted discount amount from DB coupons, promotional banners, or offers."""
    subtotal = sum(
        parse_numeric_price(item["price"]) * int(item.get("quantity") or 1)
        for item in trusted_items
    )
    original_subtotal = sum(
        (
            parse_numeric_price(item.get("original_price"))
            if parse_numeric_price(item.get("original_price")) > 0
            else parse_numeric_price(item["price"])
        )
        * int(item.get("quantity") or 1)
        for item in trusted_items
    )

    if promotional_banner_id:
        try:
            b_resp = (
                client.table("promotional_banners")
                .select("id, offer_percentage, is_active")
                .eq("id", promotional_banner_id)
                .eq("is_active", True)
                .maybe_single()
                .execute()
            )
            if b_resp and b_resp.data:
                pct = float(b_resp.data.get("offer_percentage") or 0)
                if pct > 0:
                    return round((original_subtotal * pct) / 100.0, 2)
        except Exception:
            pass

    if coupon_code:
        clean_code = coupon_code.strip()
        try:
            c_resp = (
                client.table("coupons")
                .select("*")
                .ilike("coupon_code", clean_code)
                .eq("is_active", True)
                .eq("is_used", False)
                .limit(1)
                .execute()
            )
            if c_resp and c_resp.data:
                c_row = c_resp.data[0]
                coupon_phone = c_row.get("phone_number")
                phone_ok = True
                if coupon_phone and phone_number:
                    p1 = "".join(filter(str.isdigit, str(phone_number)))[-10:]
                    p2 = "".join(filter(str.isdigit, str(coupon_phone)))[-10:]
                    if p1 and p2 and p1 != p2:
                        phone_ok = False
                if phone_ok:
                    fixed_amt = float(c_row.get("discount_amount") or 0)
                    pct = float(
                        c_row.get("discount_percentage") or c_row.get("discount_p") or 0
                    )
                    if fixed_amt > 0:
                        return round(min(subtotal, fixed_amt), 2)
                    if pct > 0:
                        return round((original_subtotal * pct) / 100.0, 2)
        except Exception:
            pass

    # Check active offers matching service titles
    try:
        o_resp = (
            client.table("offers")
            .select("title, offer_percentage")
            .eq("is_offer_enabled", True)
            .execute()
        )
        offers_by_title = {
            str(o.get("title") or "").strip().lower(): float(o.get("offer_percentage") or 0)
            for o in (o_resp.data or [])
        }
        offer_discount = 0.0
        for item in trusted_items:
            pct = offers_by_title.get(str(item.get("title") or "").strip().lower(), 0.0)
            if pct > 0:
                base = (
                    parse_numeric_price(item.get("original_price"))
                    if parse_numeric_price(item.get("original_price")) > 0
                    else parse_numeric_price(item["price"])
                )
                offer_discount += (base * int(item.get("quantity") or 1) * pct) / 100.0
        if offer_discount > 0:
            return round(offer_discount, 2)
    except Exception:
        pass

    return 0.0


def validate_and_enrich_flash_help_booking(
    client: Any,
    payload: Any,
    target_user_id: str,
) -> dict[str, Any]:
    """
    Validate Flash Help booking requests against Admin-managed tables on the backend.

    Returns {"is_flash_help": False} for regular bookings so regular booking flow is
    completely untouched. For Flash Help bookings, enforces:
      - No mixing of Flash Help and regular services
      - Valid customer latitude/longitude
      - Active Flash Help hub & Haversine distance <= hub.radius_meters
      - Active hub-service mapping in flash_help_hub_services
      - Trusted service pricing, duration, and total amount from DB
    """
    raw_services = payload.services or []
    requested_ids = [
        str(s.get("id") or s.get("service_id") or "").strip()
        for s in raw_services
        if isinstance(s, dict)
    ]
    requested_ids = [sid for sid in requested_ids if sid]

    catalogue = fetch_flash_help_catalogue(client)
    fh_category_ids = set(catalogue["category_ids"])

    explicit_flash_help = bool(
        getattr(payload, "flash_help_hub_id", None)
        or str(getattr(payload, "booking_type", "") or "").strip().upper() == "FLASH_HELP"
    )

    db_services_by_id: dict[str, dict[str, Any]] = {}
    if requested_ids:
        svc_resp = (
            client.table("services")
            .select("*")
            .in_("id", requested_ids)
            .execute()
        )
        for row in svc_resp.data or []:
            if row.get("id"):
                db_services_by_id[str(row["id"])] = row

    any_service_is_fh = any(
        str(row.get("main_category_id") or "") in fh_category_ids
        for row in db_services_by_id.values()
    )

    if not explicit_flash_help and not any_service_is_fh:
        return {"is_flash_help": False}

    # --- From here on, strict Flash Help booking enforcement applies ---
    if not raw_services or not requested_ids or len(requested_ids) != len(raw_services):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Flash Help bookings must include valid service items.",
        )

    missing_ids = [sid for sid in requested_ids if sid not in db_services_by_id]
    if missing_ids:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="One or more selected Flash Help services were not found.",
        )

    non_fh_services = [
        sid
        for sid in requested_ids
        if str(db_services_by_id[sid].get("main_category_id") or "") not in fh_category_ids
    ]
    if non_fh_services:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Flash Help services cannot be mixed with regular services in the same booking.",
        )

    lat, lng = validate_coordinates(payload.latitude, payload.longitude)

    hub_id = str(getattr(payload, "flash_help_hub_id", None) or "").strip()
    if not hub_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A valid Flash Help hub is required for Flash Help bookings.",
        )

    hub_resp = (
        client.table("flash_help_hubs")
        .select("*")
        .eq("id", hub_id)
        .maybe_single()
        .execute()
    )
    hub = hub_resp.data if hub_resp else None
    if not hub:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Selected Flash Help hub was not found.",
        )

    if not hub.get("is_active"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Flash Help is currently inactive at the selected hub.",
        )

    try:
        hub_lat = float(hub["latitude"])
        hub_lng = float(hub["longitude"])
        radius_meters = float(hub["radius_meters"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Selected Flash Help hub has invalid location configuration.",
        )

    if radius_meters <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Selected Flash Help hub has an invalid service radius.",
        )

    distance_meters = haversine_distance_meters(lat, lng, hub_lat, hub_lng)
    if distance_meters > radius_meters:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Your location is outside the Flash Help hub service area. "
                "Bookings are not accepted at this location yet."
            ),
        )

    # Validate active hub-service mapping
    mapping_resp = (
        client.table("flash_help_hub_services")
        .select("*")
        .eq("hub_id", hub_id)
        .eq("is_active", True)
        .execute()
    )
    active_mappings = {
        str(row["service_id"]): row
        for row in (mapping_resp.data or [])
        if row.get("service_id")
    }

    for sid in requested_ids:
        mapping = active_mappings.get(sid)
        if not mapping:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="One or more selected services are not enabled for this Flash Help hub.",
            )
        mapped_cat_id = mapping.get("category_id")
        db_cat_id = db_services_by_id[sid].get("main_category_id")
        if mapped_cat_id and db_cat_id and str(mapped_cat_id) != str(db_cat_id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Service category mapping mismatch for this Flash Help hub.",
            )

    # Build trusted service list and compute authoritative total from DB values
    trusted_services: list[dict[str, Any]] = []
    subtotal = 0.0
    total_tax = 0.0
    using_original_base = False

    for req_svc in raw_services:
        sid = str(req_svc.get("id") or req_svc.get("service_id")).strip()
        db_svc = db_services_by_id[sid]
        try:
            qty = max(1, int(req_svc.get("quantity") or 1))
        except (TypeError, ValueError):
            qty = 1

        unit_price = parse_numeric_price(db_svc.get("price"))
        tax_pct = parse_tax_percent(db_svc.get("tax_percent"))
        subtotal += unit_price * qty
        total_tax += ((unit_price * tax_pct) / 100.0) * qty

        trusted_services.append({
            "id": str(db_svc["id"]),
            "title": db_svc.get("title") or "",
            "duration": str(db_svc.get("duration") or ""),
            "price": str(db_svc.get("price") or ""),
            "original_price": db_svc.get("original_price"),
            "discount_percent": db_svc.get("discount_percent") or 0,
            "discount_label": db_svc.get("discount_label"),
            "tax_percent": db_svc.get("tax_percent") or "",
            "service_type": db_svc.get("service_type") or "",
            "main_category_id": db_svc.get("main_category_id"),
            "image": db_svc.get("image") or "",
            "quantity": qty,
            "is_addon": False,
            "is_flash_help": True,
            "flash_help_hub_id": hub_id,
        })

    trusted_discount = _resolve_trusted_coupon_discount(
        client=client,
        coupon_code=payload.coupon_code,
        promotional_banner_id=payload.promotional_banner_id,
        phone_number=payload.phone_number,
        trusted_items=trusted_services,
    )
    if trusted_discount > 0:
        original_subtotal = sum(
            (
                parse_numeric_price(item.get("original_price"))
                if parse_numeric_price(item.get("original_price")) > 0
                else parse_numeric_price(item["price"])
            )
            * int(item.get("quantity") or 1)
            for item in trusted_services
        )
        base_subtotal = original_subtotal if original_subtotal > 0 else subtotal
        discounted_subtotal = max(0.0, base_subtotal - trusted_discount)
        using_original_base = True
    else:
        discounted_subtotal = subtotal

    trusted_wallet_deduction = 0.0
    requested_wallet = float(payload.wallet_deduction or 0.0)
    if requested_wallet > 0:
        try:
            w_resp = (
                client.table("wallet")
                .select("balance")
                .eq("user_id", target_user_id)
                .maybe_single()
                .execute()
            )
            available_bal = (
                float(w_resp.data.get("balance") or 0.0)
                if (w_resp and w_resp.data)
                else 0.0
            )
        except Exception:
            available_bal = 0.0
        trusted_wallet_deduction = min(
            requested_wallet,
            available_bal,
            max(0.0, discounted_subtotal + total_tax),
        )

    trusted_total = round(
        max(0.0, discounted_subtotal + total_tax - trusted_wallet_deduction),
        2,
    )

    return {
        "is_flash_help": True,
        "hub": _serialize_hub(hub, distance_meters),
        "trusted_services": trusted_services,
        "trusted_total": trusted_total,
        "trusted_discount": trusted_discount if using_original_base else 0.0,
        "trusted_wallet_deduction": trusted_wallet_deduction,
    }

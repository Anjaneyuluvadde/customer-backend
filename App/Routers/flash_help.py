import logging

from fastapi import APIRouter, HTTPException, Query, status
from starlette.concurrency import run_in_threadpool

from App.Services.flash_help import (
    evaluate_flash_help_availability,
    fetch_flash_help_catalogue,
)
from Supabase.client import get_supabase_client


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/customer/flash-help",
    tags=["Customer Flash Help"],
)


@router.get("/catalogue")
async def get_flash_help_catalogue():
    """
    Return Flash Help categories, service types, and services from the
    Admin-managed catalogue regardless of customer location.
    Never returns unrelated regular services.
    """
    try:
        def fetch():
            client = get_supabase_client()
            return fetch_flash_help_catalogue(client)

        catalogue = await run_in_threadpool(fetch)
        return {
            "success": True,
            "data": {
                "categories": catalogue["categories"],
                "service_types": catalogue["service_types"],
                "services": catalogue["services"],
            },
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Unable to fetch Flash Help catalogue: {exc}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to fetch Flash Help catalogue at this time.",
        )


@router.get("/availability")
async def check_flash_help_availability(
    latitude: float = Query(..., description="Customer GPS latitude"),
    longitude: float = Query(..., description="Customer GPS longitude"),
):
    """
    Check whether Flash Help is available at the customer's coordinates using
    active flash_help_hubs, Haversine distance, Admin-configured radius_meters,
    and active flash_help_hub_services mappings.
    """
    try:
        def check():
            client = get_supabase_client()
            return evaluate_flash_help_availability(client, latitude, longitude)

        result = await run_in_threadpool(check)
        return {
            "success": True,
            **result,
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Unable to check Flash Help availability: {exc}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to check Flash Help availability at this time.",
        )


@router.get("/capacity-check")
async def check_flash_help_capacity(
    booking_date: str = Query(..., description="Date in YYYY-MM-DD"),
    hub_id: str = Query(..., description="Flash Help Hub UUID"),
):
    """
    Return partner capacity and booked slot counts for an active Flash Help hub
    on the requested date.
    """
    try:
        def fetch_capacity():
            client = get_supabase_client()
            hub_resp = (
                client.table("flash_help_hubs")
                .select("id, building_name, configured_female_partner_count, is_active")
                .eq("id", hub_id)
                .maybe_single()
                .execute()
            )
            hub = hub_resp.data if hub_resp else None
            if not hub or not hub.get("is_active"):
                return {
                    "staff_count": 0,
                    "booked_slots": {},
                    "hub_name": hub.get("building_name") if hub else None,
                }

            partner_count = int(hub.get("configured_female_partner_count") or 0)
            building_name = str(hub.get("building_name") or "").strip()

            booked_slots: dict[str, int] = {}
            if building_name:
                b_resp = (
                    client.table("bookings")
                    .select("id, booking_time, work_status, hub_name")
                    .eq("booking_date", booking_date)
                    .eq("hub_name", building_name)
                    .neq("work_status", "CANCELLED")
                    .execute()
                )
                for row in b_resp.data or []:
                    slot = row.get("booking_time")
                    if slot:
                        booked_slots[slot] = booked_slots.get(slot, 0) + 1

            return {
                "staff_count": partner_count,
                "booked_slots": booked_slots,
                "hub_name": building_name,
            }

        data = await run_in_threadpool(fetch_capacity)
        return {
            "success": True,
            "data": data,
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Unable to check Flash Help capacity: {exc}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to check Flash Help capacity at this time.",
        )

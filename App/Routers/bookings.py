
import json
import logging
from datetime import datetime, timezone
from typing import Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    status,
)
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from App.Dependencies.customer_auth import (
    AuthenticatedCustomer,
    get_current_customer,
    resolve_customer_target_id,
)
from App.Services.flash_help import validate_and_enrich_flash_help_booking
from App.Services.notifications import send_booking_cancellation_whatsapp
from Supabase.client import get_supabase_client


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/customer/bookings",
    tags=["Customer Bookings"],
)


# ============================================================
# REQUEST MODELS
# ============================================================

class CreateBookingRequest(BaseModel):
    customer_name: str
    email: str | None = None
    phone_number: str
    full_address: str
    services: list[Any] | None = None
    booking_date: str
    booking_time: str
    total_amount: float
    paid_amount: float | None = 0
    remaining_amount: float | None = 0
    payment_status: str = "PENDING"
    payment_method: str = "COD"
    payment_plan: str | None = "FULL"
    razorpay_order_id: str | None = None
    razorpay_payment_id: str | None = None
    razorpay_signature: str | None = None
    coupon_code: str | None = None
    coupon_discount_percentage: float | None = None
    coupon_discount_amount: float | None = None
    wallet_deduction: float | None = 0
    hub_name: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    promotional_banner_id: str | None = None
    terms_accepted: bool | None = True
    platform: str | None = None
    flash_help_hub_id: str | None = None
    booking_type: str | None = None


class CancelBookingRequest(BaseModel):
    cancel_reason: str = "Customer requested cancellation"


class ChecklistItemRequest(BaseModel):
    task_index: int
    task_title: str
    customer_completed: bool = True
    partner_verified: bool | None = False


class SubmitChecklistRequest(BaseModel):
    items: list[ChecklistItemRequest]


class SubmitReviewRequest(BaseModel):
    rating: float | int
    comment: str | None = None


class UpdateBookingPaymentRequest(BaseModel):
    payment_status: str | None = None
    work_status: str | None = None
    razorpay_payment_id: str | None = None
    razorpay_order_id: str | None = None
    razorpay_signature: str | None = None
    payment_verified: bool | None = None
    paid_amount: float | None = None
    remaining_amount: float | None = None
    payment_plan: str | None = None
    payment_type: str | None = None


# ============================================================
# CREATE BOOKING
# ============================================================

@router.post("/create")
async def create_booking(
    payload: CreateBookingRequest,
    customer: AuthenticatedCustomer = Depends(get_current_customer),
):
    try:
        def execute_create():
            client = get_supabase_client()
            target_id = resolve_customer_target_id(client, customer)

            # Auto-save / sync profile
            try:
                prof_data: dict[str, Any] = {
                    "full_name": payload.customer_name,
                    "phone": payload.phone_number,
                    "address": payload.full_address,
                }

                if payload.email:
                    prof_data["email"] = payload.email

                (
                    client.table("profile")
                    .update(prof_data)
                    .eq("id", target_id)
                    .execute()
                )

            except Exception:
                pass

            fh_validation = validate_and_enrich_flash_help_booking(
                client=client,
                payload=payload,
                target_user_id=target_id,
            )
            is_flash_help_booking = bool(fh_validation.get("is_flash_help"))
            effective_wallet_deduction = (
                fh_validation["trusted_wallet_deduction"]
                if is_flash_help_booking
                else (payload.wallet_deduction or 0)
            )

            now_str = datetime.now(timezone.utc).isoformat()

            effective_services = (
                fh_validation["trusted_services"]
                if is_flash_help_booking
                else (payload.services or [])
            )
            effective_total = (
                fh_validation["trusted_total"]
                if is_flash_help_booking
                else payload.total_amount
            )
            if is_flash_help_booking:
                if str(payload.payment_status or "").strip().lower() == "pending":
                    effective_paid = 0
                    effective_remaining = effective_total
                else:
                    effective_paid = min(float(payload.paid_amount or 0), effective_total)
                    effective_remaining = round(max(0.0, effective_total - effective_paid), 2)
            else:
                effective_paid = payload.paid_amount or 0
                effective_remaining = payload.remaining_amount or 0

            booking_dict: dict[str, Any] = {
                "user_id": target_id,
                "customer_name": payload.customer_name,
                "phone_number": payload.phone_number,
                "full_address": payload.full_address,
                "services": effective_services,
                "booking_date": payload.booking_date,
                "booking_time": payload.booking_time,
                "total_amount": effective_total,
                "paid_amount": effective_paid,
                "remaining_amount": effective_remaining,
                "payment_status": payload.payment_status,
                "payment_method": payload.payment_method,
                "payment_plan": payload.payment_plan,
                "work_status": "PENDING",
                "created_at": now_str,
                "terms_accepted": payload.terms_accepted,
                "terms_accepted_at": (
                    now_str if payload.terms_accepted else None
                ),
            }

            if payload.email:
                booking_dict["email"] = payload.email

            if payload.razorpay_order_id:
                booking_dict["razorpay_order_id"] = (
                    payload.razorpay_order_id
                )

            if payload.razorpay_payment_id:
                booking_dict["razorpay_payment_id"] = (
                    payload.razorpay_payment_id
                )

            if payload.razorpay_signature:
                booking_dict["razorpay_signature"] = (
                    payload.razorpay_signature
                )

            if payload.coupon_code:
                booking_dict["coupon_code"] = payload.coupon_code

            if payload.coupon_discount_percentage is not None:
                booking_dict["coupon_discount_percentage"] = (
                    payload.coupon_discount_percentage
                )

            if is_flash_help_booking and fh_validation.get("trusted_discount", 0) > 0:
                booking_dict["coupon_discount_amount"] = (
                    fh_validation["trusted_discount"]
                )
            elif payload.coupon_discount_amount is not None:
                booking_dict["coupon_discount_amount"] = (
                    payload.coupon_discount_amount
                )

            if is_flash_help_booking:
                booking_dict["hub_name"] = fh_validation["hub"]["building_name"]
            elif payload.hub_name:
                booking_dict["hub_name"] = payload.hub_name

            if payload.latitude is not None:
                booking_dict["latitude"] = payload.latitude

            if payload.longitude is not None:
                booking_dict["longitude"] = payload.longitude

            if payload.promotional_banner_id:
                booking_dict["promotional_banner_id"] = (
                    payload.promotional_banner_id
                )

            if payload.platform:
                booking_dict["platform"] = payload.platform

            # Insert booking (attempt optional Flash Help columns if migrated; fall back cleanly if not yet present)
            insert_payload = dict(booking_dict)
            if is_flash_help_booking:
                insert_payload["flash_help_hub_id"] = fh_validation["hub"]["id"]
                insert_payload["booking_type"] = "FLASH_HELP"

            try:
                resp = (
                    client.table("bookings")
                    .insert(insert_payload)
                    .execute()
                )
            except Exception as insert_err:
                err_str = str(insert_err)
                if is_flash_help_booking and (
                    "PGRST204" in err_str
                    or "flash_help_hub_id" in err_str
                    or "booking_type" in err_str
                ):
                    resp = (
                        client.table("bookings")
                        .insert(booking_dict)
                        .execute()
                    )
                else:
                    raise

            created = (
                resp.data[0]
                if resp and resp.data
                else booking_dict
            )

            booking_uuid = created.get("id")

            # Handle wallet deduction
            if (
                effective_wallet_deduction
                and effective_wallet_deduction > 0
                and booking_uuid
            ):
                try:
                    w_resp = (
                        client.table("wallet")
                        .select("balance")
                        .eq("user_id", target_id)
                        .maybe_single()
                        .execute()
                    )

                    current_bal = (
                        w_resp.data.get("balance", 0) or 0
                    ) if w_resp and w_resp.data else 0

                    new_bal = max(
                        0.0,
                        current_bal - effective_wallet_deduction,
                    )

                    (
                        client.table("wallet")
                        .update({"balance": new_bal})
                        .eq("user_id", target_id)
                        .execute()
                    )

                    (
                        client.table("wallet_transactions")
                        .insert({
                            "user_id": target_id,
                            "amount": -abs(
                                effective_wallet_deduction
                            ),
                            "transaction_type": "booking_payment",
                            "description": (
                                f"Discount applied to booking "
                                f"#{booking_uuid}"
                            ),
                        })
                        .execute()
                    )

                except Exception:
                    pass

            # Mark coupon as used
            if payload.coupon_code:
                try:
                    (
                        client.table("coupons")
                        .update({"is_used": True})
                        .ilike(
                            "coupon_code",
                            payload.coupon_code.strip(),
                        )
                        .execute()
                    )
                except Exception:
                    pass

            # Clear customer cart
            try:
                (
                    client.table("cart_items")
                    .delete()
                    .in_(
                        "user_id",
                        [customer.user_id, target_id],
                    )
                    .execute()
                )
            except Exception:
                pass

            return created

        booking = await run_in_threadpool(execute_create)

        booking_uuid = booking.get("id") or "UNKNOWN"

        logger.info(
            f"📦 [BOOKING CREATED] Booking: #{booking_uuid} | "
            f"Customer: {payload.customer_name} "
            f"({payload.phone_number}) | "
            f"Total: ₹{booking.get('total_amount', payload.total_amount)} | "
            f"Plan: {payload.payment_plan or 'FULL'}"
        )

        return {
            "success": True,
            "data": booking,
        }

    except HTTPException:
        raise

    except Exception as e:
        logger.error(
            f"❌ [BOOKING CREATION FAILED] "
            f"Customer: {payload.customer_name} | "
            f"Error: {e}"
        )

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Unable to create booking: {str(e)}",
        )


# ============================================================
# GET BOOKING DETAILS
# ============================================================

@router.get("/{booking_id}")
async def get_booking_details(
    booking_id: str,
    customer: AuthenticatedCustomer = Depends(get_current_customer),
):
    try:
        def fetch_detail():
            client = get_supabase_client()
            target_id = resolve_customer_target_id(client, customer)

            resp = (
                client.table("bookings")
                .select("*")
                .eq("id", booking_id)
                .maybe_single()
                .execute()
            )

            if not resp or not resp.data:
                raise ValueError("Booking not found")

            booking = resp.data

            staff_info = None
            assigned_staff_id = booking.get(
                "assigned_staff_id"
            )

            if assigned_staff_id:
                staff_resp = (
                    client.table("staff_profile")
                    .select(
                        "id, name, phone, avatar_url, "
                        "role, is_available"
                    )
                    .eq("id", assigned_staff_id)
                    .maybe_single()
                    .execute()
                )

                if staff_resp and staff_resp.data:
                    staff_info = staff_resp.data

            return booking, staff_info

        b_data, s_info = await run_in_threadpool(
            fetch_detail
        )

        return {
            "success": True,
            "data": b_data,
            "staff": s_info,
        }

    except HTTPException:
        raise

    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                f"Unable to fetch booking details: {str(e)}"
            ),
        )


# ============================================================
# CANCEL BOOKING
# WHATSAPP CANCELLATION INTEGRATION
# ============================================================

@router.post("/{booking_id}/cancel")
async def cancel_booking(
    booking_id: str,
    payload: CancelBookingRequest,
    background_tasks: BackgroundTasks,
    customer: AuthenticatedCustomer = Depends(get_current_customer),
):
    """
    Cancel an eligible customer booking.

    After successful cancellation:
      - Existing Supabase push notification remains active.
      - MSG91 WhatsApp cancellation is scheduled.
      - Refund status remains PENDING.

    Failed WhatsApp delivery does not undo cancellation.
    """

    try:
        def do_cancel():
            client = get_supabase_client()

            target_id = resolve_customer_target_id(
                client,
                customer,
            )

            allowed_user_ids = list({
                customer.user_id,
                target_id,
            })

            # ------------------------------------------------
            # 1. FETCH CUSTOMER BOOKING
            # ------------------------------------------------

            b_check = (
                client.table("bookings")
                .select(
                    "id, user_id, customer_name, phone_number, "
                    "assigned_staff_id, assigned_staff_email, "
                    "assigned_staff_name, work_status"
                )
                .eq("id", booking_id)
                .in_("user_id", allowed_user_ids)
                .maybe_single()
                .execute()
            )

            if not b_check or not b_check.data:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Booking not found.",
                )

            b_info = b_check.data

            # ------------------------------------------------
            # 2. CHECK SERVICE PARTNER ASSIGNMENT
            # ------------------------------------------------

            if (
                b_info.get("assigned_staff_id")
                or b_info.get("assigned_staff_email")
                or b_info.get("assigned_staff_name")
            ):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        "Cannot cancel booking: "
                        "A service partner has already been "
                        "assigned to this booking."
                    ),
                )

            # ------------------------------------------------
            # 3. CHECK BOOKING STATUS
            # ------------------------------------------------

            current_status = str(
                b_info.get("work_status") or ""
            ).strip().upper()

            if current_status in (
                "COMPLETED",
                "CANCELLED",
                "UNDER_REVIEW",
            ):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        "Cannot cancel booking with status "
                        f"{current_status}."
                    ),
                )

            # ------------------------------------------------
            # 4. PREPARE CANCELLATION DATA
            # ------------------------------------------------

            now_str = datetime.now(
                timezone.utc
            ).isoformat()

            update_data = {
                "work_status": "CANCELLED",
                "cancel_requested": True,
                "cancel_reason": payload.cancel_reason,
                "cancel_time": now_str,
                "refund_status": "PENDING",
            }

            # ------------------------------------------------
            # 5. UPDATE BOOKING
            # ------------------------------------------------
            # Recheck assignment/status in the UPDATE itself.
            # This reduces the chance of cancelling a booking
            # that changed after the initial eligibility check.

            update_query = (
                client.table("bookings")
                .update(update_data)
                .eq("id", booking_id)
                .in_("user_id", allowed_user_ids)
                .is_("assigned_staff_id", "null")
                .is_("assigned_staff_email", "null")
                .is_("assigned_staff_name", "null")
            )

            previous_status = b_info.get("work_status")

            if previous_status is None:
                update_query = update_query.is_(
                    "work_status",
                    "null",
                )
            else:
                update_query = update_query.eq(
                    "work_status",
                    previous_status,
                )

            resp = update_query.execute()

            # ------------------------------------------------
            # 6. CONFIRM CANCELLATION SUCCEEDED
            # ------------------------------------------------

            if not resp or not resp.data:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "Booking cancellation could not be "
                        "completed because its status or "
                        "staff assignment changed. "
                        "Please refresh and try again."
                    ),
                )

            cancelled_booking = resp.data[0]

            if (
                str(
                    cancelled_booking.get(
                        "work_status"
                    ) or ""
                ).upper()
                != "CANCELLED"
            ):
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=(
                        "Booking cancellation was not "
                        "confirmed by the database."
                    ),
                )

            # Return the actual updated database row.
            # This includes customer_name, phone_number,
            # and id required by the MSG91 template.
            return cancelled_booking

        # ----------------------------------------------------
        # 7. EXECUTE DATABASE CANCELLATION
        # ----------------------------------------------------

        cancelled = await run_in_threadpool(do_cancel)

        logger.info(
            "✅ [BOOKING CANCELLED] "
            "Booking: #%s | Customer: %s",
            booking_id,
            cancelled.get("customer_name", "Customer"),
        )

        # ----------------------------------------------------
        # 8. SCHEDULE WHATSAPP CANCELLATION
        # ----------------------------------------------------

        background_tasks.add_task(
            send_booking_cancellation_whatsapp,
            cancelled,
        )

        logger.info(
            "📲 [CANCELLATION WHATSAPP SCHEDULED] "
            "Booking: #%s",
            booking_id,
        )

        # ----------------------------------------------------
        # 9. RETURN SUCCESS
        # ----------------------------------------------------

        return {
            "success": True,
            "data": cancelled,
            "message": "Booking cancelled successfully",
        }

    except HTTPException:
        # Preserve the correct 400/404/409 errors.
        raise

    except Exception:
        logger.exception(
            "❌ [BOOKING CANCELLATION FAILED] "
            "Booking: #%s",
            booking_id,
        )

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to cancel booking.",
        )


# ============================================================
# GET BOOKING CHECKLIST
# ============================================================


def _parse_json_list(raw_value: Any) -> list[Any]:
    if isinstance(raw_value, str):
        try:
            raw_value = json.loads(raw_value)
        except Exception:
            return []
    return raw_value if isinstance(raw_value, list) else []


def _resolve_service_category_and_type(
    client: Any,
    svc: dict[str, Any],
) -> tuple[str | None, str | None]:
    main_category_id = svc.get("main_category_id")
    service_type = svc.get("service_type")

    if main_category_id and service_type:
        return str(main_category_id), str(service_type)

    svc_id = svc.get("id") or svc.get("service_id")
    svc_title = svc.get("title") or svc.get("service_name")
    db_row = None

    if svc_id:
        try:
            resp = (
                client.table("services")
                .select("main_category_id, service_type")
                .eq("id", svc_id)
                .maybe_single()
                .execute()
            )
            db_row = resp.data if resp else None
        except Exception:
            db_row = None

    if not db_row and svc_title:
        try:
            resp = (
                client.table("services")
                .select("main_category_id, service_type")
                .eq("title", svc_title)
                .limit(1)
                .execute()
            )
            if resp and resp.data:
                db_row = resp.data[0]
        except Exception:
            db_row = None

    if db_row:
        main_category_id = main_category_id or db_row.get("main_category_id")
        service_type = service_type or db_row.get("service_type")

    return (
        str(main_category_id) if main_category_id else None,
        str(service_type) if service_type else None,
    )


def _find_checklist_template(
    client: Any,
    main_category_id: str | None,
    service_type: str | None,
) -> dict[str, Any] | None:
    if not service_type:
        return None

    target_type = service_type.strip()
    if not target_type:
        return None

    query = client.table("service_checklist_templates").select("*")
    if main_category_id:
        query = query.eq("main_category_id", main_category_id)
    else:
        query = query.is_("main_category_id", "null")

    resp = query.execute()
    rows = resp.data or []

    for row in rows:
        if str(row.get("service_type") or "").strip() == target_type:
            return row

    target_lower = target_type.casefold()
    for row in rows:
        if str(row.get("service_type") or "").strip().casefold() == target_lower:
            return row

    return None


def _normalize_template_items(raw_items: Any) -> list[dict[str, Any]]:
    items = _parse_json_list(raw_items)
    indexed_items: list[tuple[int, int, str]] = []

    for pos, item in enumerate(items):
        if isinstance(item, dict):
            title = str(
                item.get("task_title") or item.get("title") or ""
            ).strip()
            raw_idx = item.get("task_index")
            try:
                task_index = int(raw_idx) if raw_idx is not None else pos
            except (TypeError, ValueError):
                task_index = pos
        elif isinstance(item, str):
            title = item.strip()
            task_index = pos
        else:
            continue

        if not title:
            continue

        indexed_items.append((task_index, pos, title))

    indexed_items.sort(key=lambda entry: (entry[0], entry[1]))

    return [
        {
            "task_index": task_index,
            "task_title": title,
            "customer_completed": False,
            "partner_verified": False,
        }
        for task_index, _, title in indexed_items
    ]


@router.get("/{booking_id}/checklist")
async def get_booking_checklist(
    booking_id: str,
    customer: AuthenticatedCustomer = Depends(get_current_customer),
):
    try:
        def fetch_checklist():
            client = get_supabase_client()

            # 1. Return saved checklist items first if already present
            resp = (
                client.table("booking_checklists")
                .select("*")
                .eq("booking_id", booking_id)
                .order("task_index", desc=False)
                .execute()
            )
            saved_items = resp.data or []
            if saved_items:
                return saved_items

            # 2. Otherwise identify booking's main_category_id & service_type
            booking_resp = (
                client.table("bookings")
                .select("id, services")
                .eq("id", booking_id)
                .maybe_single()
                .execute()
            )
            booking_row = booking_resp.data if booking_resp else None
            if not booking_row:
                return []

            services = [
                s
                for s in _parse_json_list(booking_row.get("services"))
                if isinstance(s, dict)
            ]
            if not services:
                return []

            # Prioritize primary (non-addon) services before add-ons
            ordered_services = sorted(
                services,
                key=lambda s: bool(s.get("is_addon")),
            )

            for svc in ordered_services:
                main_category_id, service_type = _resolve_service_category_and_type(
                    client,
                    svc,
                )
                template = _find_checklist_template(
                    client,
                    main_category_id,
                    service_type,
                )
                if template:
                    template_items = _normalize_template_items(
                        template.get("checklist_items")
                    )
                    if template_items:
                        return template_items

            return []

        items = await run_in_threadpool(fetch_checklist)

        return {
            "success": True,
            "data": items,
        }

    except HTTPException:
        raise

    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Unable to fetch checklist: {str(e)}",
        )


# ============================================================
# SUBMIT BOOKING CHECKLIST
# ============================================================

@router.post("/{booking_id}/checklist")
async def submit_booking_checklist(
    booking_id: str,
    payload: SubmitChecklistRequest,
    customer: AuthenticatedCustomer = Depends(get_current_customer),
):
    try:
        def save_checklist():
            client = get_supabase_client()
            target_id = resolve_customer_target_id(
                client,
                customer,
            )

            now_str = datetime.now(
                timezone.utc
            ).isoformat()

            for item in payload.items:
                row = {
                    "booking_id": booking_id,
                    "task_index": item.task_index,
                    "task_title": item.task_title,
                    "customer_completed": item.customer_completed,
                    "partner_verified": item.partner_verified,
                    "updated_at": now_str,
                }

                try:
                    (
                        client.table("booking_checklists")
                        .upsert(
                            row,
                            on_conflict="booking_id,task_index",
                        )
                        .execute()
                    )

                except Exception:
                    try:
                        (
                            client.table("booking_checklists")
                            .insert(row)
                            .execute()
                        )
                    except Exception:
                        pass

            # Mark checklist submitted and complete booking
            (
                client.table("bookings")
                .update({
                    "checklist_submitted": "TRUE",
                    # "work_status": "COMPLETED",
                    "updated_at": now_str,
                })
                .eq("id", booking_id)
                .execute()
            )

            return True

        await run_in_threadpool(save_checklist)

        return {
            "success": True,
            "message": "Checklist submitted successfully",
        }

    except HTTPException:
        raise

    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Unable to submit checklist: {str(e)}",
        )


# ============================================================
# GET BOOKING REVIEW
# ============================================================

@router.get("/{booking_id}/reviews")
async def get_booking_review(
    booking_id: str,
    customer: AuthenticatedCustomer = Depends(get_current_customer),
):
    try:
        def fetch_review():
            client = get_supabase_client()

            resp = (
                client.table("reviews")
                .select("*")
                .eq("booking_id", booking_id)
                .order("created_at", desc=True)
                .limit(1)
                .execute()
            )

            return (
                resp.data[0]
                if resp and resp.data and len(resp.data) > 0
                else None
            )

        rev = await run_in_threadpool(fetch_review)

        return {
            "success": True,
            "data": rev,
        }

    except HTTPException:
        raise

    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Unable to fetch review: {str(e)}",
        )


# ============================================================
# SUBMIT BOOKING REVIEW
# ============================================================

@router.post("/{booking_id}/reviews")
async def submit_booking_review(
    booking_id: str,
    payload: SubmitReviewRequest,
    customer: AuthenticatedCustomer = Depends(get_current_customer),
):
    try:
        def save_review():
            client = get_supabase_client()
            target_id = resolve_customer_target_id(
                client,
                customer,
            )

            try:
                rating_int = int(
                    round(float(payload.rating))
                )
            except Exception:
                rating_int = 5

            rating_int = max(
                1,
                min(5, rating_int),
            )

            # Check existing review
            existing = (
                client.table("reviews")
                .select("id")
                .eq("booking_id", booking_id)
                .order("created_at", desc=True)
                .limit(1)
                .execute()
            )

            if (
                existing
                and existing.data
                and len(existing.data) > 0
            ):
                review_id = existing.data[0]["id"]

                resp = (
                    client.table("reviews")
                    .update({
                        "rating": rating_int,
                        "comment": payload.comment or "",
                    })
                    .eq("id", review_id)
                    .execute()
                )

            else:
                resp = (
                    client.table("reviews")
                    .insert({
                        "booking_id": booking_id,
                        "user_id": target_id,
                        "rating": rating_int,
                        "comment": payload.comment or "",
                    })
                    .execute()
                )

            logger.info(
                f"⭐ [REVIEW SUBMITTED] "
                f"Booking: #{booking_id[:8]} | "
                f"Rating: {rating_int}★ | "
                f"User: {customer.phone or target_id}"
            )

            return (
                resp.data[0]
                if resp and resp.data and len(resp.data) > 0
                else None
            )

        saved = await run_in_threadpool(save_review)

        return {
            "success": True,
            "data": saved,
            "message": "Review submitted successfully",
        }

    except HTTPException:
        raise

    except Exception as e:
        logger.error(
            f"❌ [REVIEW ERROR] "
            f"Booking: #{booking_id[:8]} | "
            f"Error: {str(e)}"
        )

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Unable to submit review: {str(e)}",
        )


# ============================================================
# UPDATE BOOKING PAYMENT STATUS
# EXISTING FUNCTIONALITY PRESERVED
# ============================================================

@router.post("/{booking_id}/payment-status")
async def update_booking_payment_status(
    booking_id: str,
    payload: UpdateBookingPaymentRequest,
    customer: AuthenticatedCustomer = Depends(get_current_customer),
):
    try:
        def execute_update():
            client = get_supabase_client()

            update_data = payload.model_dump(
                exclude_unset=True
            )

            if not update_data:
                return {}

            resp = (
                client.table("bookings")
                .update(update_data)
                .eq("id", booking_id)
                .execute()
            )

            return (
                resp.data[0]
                if resp and resp.data
                else update_data
            )

        result = await run_in_threadpool(
            execute_update
        )

        p_status = (
            payload.payment_status or "unknown"
        ).lower()

        w_status = payload.work_status or "unknown"

        if (
            p_status in ("failed", "cancelled")
            or "FAIL" in w_status.upper()
            or "CANCEL" in w_status.upper()
        ):
            logger.warning(
                f"❌ [PAYMENT FAILED / CANCELLED] "
                f"Booking: #{booking_id} | "
                f"Status: {payload.payment_status or p_status} | "
                f"WorkStatus: {w_status}"
            )

        else:
            logger.info(
                f"🔄 [PAYMENT STATUS UPDATED] "
                f"Booking: #{booking_id} | "
                f"Status: {payload.payment_status} | "
                f"WorkStatus: {w_status}"
            )

        return {
            "success": True,
            "data": result,
            "message": "Payment status updated",
        }

    except HTTPException:
        raise

    except Exception as e:
        logger.error(
            f"❌ [PAYMENT STATUS UPDATE ERROR] "
            f"Booking: #{booking_id} | "
            f"Error: {e}"
        )

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Unable to update payment status: {str(e)}",
        )

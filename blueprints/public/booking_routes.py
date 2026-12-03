"""
blueprints/public/booking_routes.py
───────────────────────────────────
The booking flow — the heart of the customer journey.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from decimal import Decimal

from flask import (
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user
from sqlalchemy import select

from blueprints.public import public_bp
from extensions import db
from models import (
   
    Booking,
    Hotel,
    
    Room,
    RoomRate,
   
    PRODUCT_TYPE_HOTEL,
   
)

from services import (
    availability_service,
    booking_service,
    payment_service,
    pricing_service,
)


# ─── Helpers ────────────────────────────────────────────────────────
def _to_int(value, default=0, lo=0, hi=1000):
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _parse_date(value):
    if not value:
        return None
    for fmt in ("%Y-%m-%d",):
        try:
            return datetime.strptime(value, fmt).date()
        except (ValueError, TypeError):
            continue
    return None


def _parse_int_csv(value: str | None) -> list[int]:
    if not value:
        return []
    out: list[int] = []
    for token in value.split(","):
        token = token.strip()
        if not token:
            continue
        try:
            out.append(int(token))
        except ValueError:
            continue
    return out


def _load_product(product_type: str, product_id: int):
 
    if product_type == PRODUCT_TYPE_HOTEL:
        return db.session.get(Room, product_id)
 
    return None


def _product_meta(product_type: str, product) -> dict:
    if product is None:
        return {}
    
    if product_type == PRODUCT_TYPE_HOTEL:
        hotel = db.session.get(Hotel, product.hotel_id)
        dest = None
        if hotel and hotel.destination_id:
            from models import Destination
            dest = db.session.get(Destination, hotel.destination_id)
        return {
            "name": f"{hotel.name if hotel else 'Hotel'} — {product.type}",
            "slug": hotel.slug if hotel else None,
            "image": hotel.images[0].url if hotel and hotel.images else None,
            "adult_price": float(product.base_price_per_night),
            "child_price": float(product.base_price_per_night),
            "currency": "GBP",
            "location": hotel.destination_id if hotel else None,
            "hotel": hotel.name if hotel else None,
            "room": product.type,
            "meal_plan": (product.meal_plan or "") if hasattr(product, "meal_plan") else "",
            "max_occupancy": getattr(product, "max_occupancy", None),
            "stars": hotel.stars if hotel else None,
            "address": hotel.address if hotel else None,
            "destination": dest.name if dest else None,
            "hotel_slug": hotel.slug if hotel else None,
            "room_id": product.id,
        }
   


def _room_stay_pricing(room: Room, check_in: date | None, check_out: date | None, adults: int, children: int) -> dict:
    nights = 1
    if check_in and check_out and check_out > check_in:
        nights = (check_out - check_in).days

    adult_rate = None
    child_rate = None
    currency = "GBP"

    if check_in is not None:
        rate = db.session.scalars(
            select(RoomRate)
            .where(RoomRate.room_id == room.id)
            .where((RoomRate.valid_from.is_(None)) | (RoomRate.valid_from <= check_in))
            .where((RoomRate.valid_to.is_(None)) | (RoomRate.valid_to >= check_in))
            .order_by(RoomRate.id.asc())
            .limit(1)
        ).first()
        if rate is not None:
            adult_rate = float(rate.adult_price or 0)
            child_rate = float(rate.child_price or 0)
            currency = rate.currency or "GBP"

    if adult_rate is None:
        adult_rate = float(room.base_price_per_night or 0)
        child_rate = 0.0

    per_night = adult_rate * adults + child_rate * children
    total = per_night * nights
    return {
        "adult_rate": adult_rate,
        "child_rate": child_rate,
        "nights": nights,
        "per_night": per_night,
        "total": total,
        "currency": currency,
    }

def _build_rooms_grouping(*, room_ids, check_in, check_out, adults, child_ages, infants):
    if not room_ids or check_in is None or check_out is None or check_out <= check_in:
        return None

    rooms: list[Room] = []
    for rid in room_ids:
        r = db.session.get(Room, rid)
        if r is None or not r.is_active:
            return None
        rooms.append(r)

    hotel_ids = {r.hotel_id for r in rooms}
    if len(hotel_ids) != 1:
        return None

    try:
        from services import hotel_pricing_service
    except Exception:
        return None

    num_rooms = len(rooms)
    nights = (check_out - check_in).days

    a_per = 2
    c_per = 1
    if num_rooms == 1:
        a_per = adults
        c_per = len(child_ages)

    per_room = [{
        "room": rooms[0],
        "adults": a_per,
        "child_ages": child_ages[:c_per],
        "infants": 0,
    }]

    priced = hotel_pricing_service.booking_pricing(
        per_room,
        check_in=check_in,
        check_out=check_out,
    )
    if not priced or not priced.get("rooms"):
        return None

    base_price = priced["rooms"][0]

    out_rooms: list[dict] = []
    for room in rooms:
        out_rooms.append({
            "room_id": room.id,
            "room_type": room.type,
            "meal_plan": room.meal_plan,
            "rate_id": base_price.get("rate_id"),
            "adults": a_per,
            "children": c_per,
            "child_ages": child_ages[:c_per],
            "infants": 0,
            "line_total": float(base_price.get("total") or 0.0),
            "currency": base_price.get("currency") or "GBP",
        })

    return {
        "rooms": out_rooms,
        "grand_total": float(base_price.get("total") or 0.0) * num_rooms,
        "currency": base_price.get("currency") or "GBP",
        "nights": nights,
        "min_rooms": num_rooms,
    }


# ─── Booking start (GET) ────────────────────────────────────────────
@public_bp.route("/booking/start/<product_type>/<int:product_id>", methods=["GET"])
def booking_start(product_type: str, product_id: int):
    if product_type != PRODUCT_TYPE_HOTEL:
        abort(404)

    product = _load_product(product_type, product_id)
    if product is None:
        abort(404)

    check_in = _parse_date(request.args.get("check_in"))
    check_out = _parse_date(request.args.get("check_out"))
    adults = _to_int(request.args.get("adults"), 2, 1, 8)
    children = _to_int(request.args.get("children"), 0, 0, 8)
    infants = _to_int(request.args.get("infants"), 0, 0, 8)
    child_ages = _parse_int_csv(request.args.get("child_ages"))
    if children > 0 and len(child_ages) < children:
        child_ages = list(child_ages) + [6] * (children - len(child_ages))

    if not check_in:
        check_in = date.today()
        check_out = check_in + timedelta(days=7)
    elif not check_out:
        check_out = check_in + timedelta(days=7)

    meta = _product_meta(product_type, product)

    rooms_grouping: dict | None = None
    rooms_json: str = ""
    rooms_param_ids = _parse_int_csv(request.args.get("rooms"))
    if rooms_param_ids:
        rooms_grouping = _build_rooms_grouping(
            room_ids=rooms_param_ids,
            check_in=check_in,
            check_out=check_out,
            adults=adults,
            child_ages=child_ages,
            infants=infants,
        )
        if rooms_grouping is None:
            flash("The selected rooms no longer fit this party. Showing a single-room option instead.", "warning")
        else:
            rooms_json = json.dumps([
                {
                    "room_id": r["room_id"],
                    "rate_id": r["rate_id"],
                    "adults": r["adults"],
                    "children": r["children"],
                    "child_ages": r["child_ages"],
                    "infants": r["infants"],
                }
                for r in rooms_grouping["rooms"]
            ])

    pricing = _room_stay_pricing(product, check_in, check_out, adults, children)
    if rooms_grouping is not None:
        pricing_for_template = dict(pricing)
        pricing_for_template["total"] = rooms_grouping["grand_total"]
        pricing_for_template["currency"] = rooms_grouping["currency"]
        pricing_for_template["nights"] = rooms_grouping["nights"]
    else:
        pricing_for_template = pricing

    return render_template(
        "public/booking_start.html",
        product_type=product_type, product=product, meta=meta,
        pricing=pricing_for_template, rooms_grouping=rooms_grouping, rooms_json=rooms_json,
        child_ages=child_ages, infants=infants,
        form_defaults={"check_in": check_in, "check_out": check_out, "adults": adults, "children": children, "infants": infants},
    )


# ─── Booking create (POST) ──────────────────────────────────────────
@public_bp.route("/booking/create", methods=["POST"])
def booking_create():
    product_type = (request.form.get("product_type") or "").strip().lower()
    if product_type != PRODUCT_TYPE_HOTEL:
        flash("Only hotel bookings are available.", "danger")
        return redirect(url_for("public.index"))

    product_id = _to_int(request.form.get("product_id"), 0, 1, 10**9)
    if product_id < 1:
        flash("Invalid product.", "danger")
        return redirect(url_for("public.index"))

    product = _load_product(product_type, product_id)
    if product is None:
        flash("This product could not be found.", "danger")
        return redirect(url_for("public.index"))

    adults = _to_int(request.form.get("adults"), 1, 1, 8)
    children = _to_int(request.form.get("children"), 0, 0, 8)
    infants = _to_int(request.form.get("infants"), 0, 0, 8)
    child_ages = _parse_int_csv(request.form.get("child_ages"))
    if children > 0 and len(child_ages) < children:
        child_ages = list(child_ages) + [6] * (children - len(child_ages))

    check_in = _parse_date(request.form.get("check_in"))
    check_out = _parse_date(request.form.get("check_out"))

    guest_email = (request.form.get("guest_email") or "").strip().lower()
    guest_name = (request.form.get("guest_name") or "").strip()
    guest_phone = (request.form.get("guest_phone") or "").strip()
    how_heard = (request.form.get("how_heard") or "").strip() or None
    payment_method = (request.form.get("payment_method") or "").strip() or None

    if not current_user.is_authenticated:
        if not guest_email or "@" not in guest_email:
            flash("Please provide a valid email address.", "danger")
            return redirect(request.referrer or url_for("public.index"))
        if not guest_name:
            flash("Please provide your name.", "danger")
            return redirect(request.referrer or url_for("public.index"))

    rooms_selection: list[dict] | None = None
    rooms_grouping: dict | None = None
    if product_type == PRODUCT_TYPE_HOTEL:
        raw_rooms = (request.form.get("rooms") or "").strip()
        if raw_rooms:
            try:
                parsed = json.loads(raw_rooms)
            except (ValueError, TypeError):
                parsed = None
            if isinstance(parsed, list) and parsed:
                rooms_grouping = _build_rooms_grouping(
                    room_ids=[int(p.get("room_id")) for p in parsed if p.get("room_id")],
                    check_in=check_in, check_out=check_out, adults=adults, child_ages=child_ages, infants=infants,
                )
                if rooms_grouping is not None:
                    rooms_selection = [
                        {"room_id": r["room_id"], "rate_id": r["rate_id"], "adults": r["adults"], "children": r["children"],
                         "child_ages": r["child_ages"], "infants": r["infants"], "line_total": r["line_total"], "currency": r["currency"]}
                        for r in rooms_grouping["rooms"]
                    ]

    try:
        if rooms_grouping is not None:
            total = Decimal(str(rooms_grouping["grand_total"]))
        else:
            total = pricing_service.compute_booking_total(
                product_type=product_type, product_id=product_id, adults=adults, children=children,
                check_in=check_in, check_out=check_out,
            )
    except pricing_service.PricingError as exc:
        flash(f"Pricing error: {exc}", "danger")
        return redirect(request.referrer or url_for("public.index"))

    try:
        availability = availability_service.check_availability(
            product_type=product_type, product_id=product_id, quantity=1,
            check_in=check_in, check_out=check_out,
        )
        if not availability.available:
            flash(f"Sorry — {availability.reason}", "warning")
            return redirect(request.referrer or url_for("public.index"))
    except availability_service.AvailabilityError as exc:
        current_app.logger.warning("availability check failed: %s", exc)

    travellers: list[dict] = []
    for i in range(adults):
        raw = (request.form.get(f"traveller_name_{i}") or "").strip()
        travellers.append({"full_name": raw or guest_name or f"Adult {i + 1}", "traveller_type": "adult"})
    for j in range(children):
        idx = adults + j
        raw = (request.form.get(f"traveller_name_{idx}") or "").strip()
        travellers.append({"full_name": raw or f"Child {j + 1}", "traveller_type": "child"})
    for k in range(infants):
        idx = adults + children + k
        raw = (request.form.get(f"traveller_name_{idx}") or "").strip()
        travellers.append({"full_name": raw or f"Infant {k + 1}", "traveller_type": "infant"})

    currency = "GBP"
    try:
        booking = booking_service.create_booking(
            product_type=product_type, product_id=product_id,
            travellers_adults=adults, travellers_children=children, travellers_infants=infants,
            total_amount=total, currency=currency,
            user=current_user if current_user.is_authenticated else None,
            guest_email=guest_email if not current_user.is_authenticated else None,
            guest_name=guest_name if not current_user.is_authenticated else None,
            guest_phone=guest_phone if not current_user.is_authenticated else None,
            check_in_date=check_in, check_out_date=check_out,
            special_requests=(request.form.get("special_requests") or "").strip() or None,
            how_heard=how_heard, payment_method=payment_method,
            travellers=travellers, rooms=rooms_selection,
        )
    except booking_service.BookingError as exc:
        db.session.rollback()
        flash(f"Could not create booking: {exc}", "danger")
        return redirect(request.referrer or url_for("public.index"))

    from models import Payment
    payment = db.session.scalar(select(Payment).where(Payment.booking_id == booking.id).order_by(Payment.id).limit(1))
    if payment_method in {"card", "stripe", "stripe_card"} and payment is not None:
        if payment_service.is_stripe_configured():
            try:
                intent = payment_service.create_stripe_payment_intent(
                    payment,
                    booking=booking,
                )
                db.session.commit()
                if request.headers.get("X-Requested-With") == "Fetch":
                    return jsonify({
                        "ok": True,
                        "booking_ref": booking.reference,
                        "client_secret": intent["client_secret"],
                        "publishable_key": current_app.config.get("STRIPE_PUBLISHABLE_KEY") or "",
                    })
                return redirect(url_for(
                    "public.stripe_success",
                    reference=booking.reference,
                ))
            except Exception as exc:
                current_app.logger.exception("Stripe create failed: %s", exc)
                db.session.commit()
                flash("We could not reach Stripe. Your booking is saved.", "warning")
                return redirect(url_for("public.booking_confirmation", reference=booking.reference))
        else:
            flash("Stripe is not configured yet. Choose another payment method.", "warning")
            db.session.commit()
            return redirect(url_for("public.booking_confirmation", reference=booking.reference))

    paypal_configured = payment_service.is_configured()

    if payment_method == "paypal" and request.headers.get("X-Requested-With") == "Fetch":
        if not paypal_configured:
            db.session.commit()
            return jsonify({
                "ok": False,
                "error": "PayPal is not configured.",
            }), 503
        db.session.commit()
        return jsonify({
            "ok": True,
            "provider": "paypal",
            "booking_ref": booking.reference,
            "paypal_client_id": current_app.config.get("PAYPAL_CLIENT_ID") or "",
            "amount": float(payment.amount),
            "currency": payment.currency,
        })

    if paypal_configured and payment is not None:
        try:
            approval_url, _ = payment_service.create_payment(payment)
            db.session.commit()
            return redirect(approval_url)
        except Exception as exc:
            current_app.logger.exception("PayPal create failed: %s", exc)
            flash("We could not reach PayPal. Your booking is saved — you will be contacted to complete payment.", "warning")
            db.session.commit()
            return redirect(url_for("public.booking_confirmation", reference=booking.reference))

    db.session.commit()
    return redirect(url_for("public.booking_confirmation", reference=booking.reference))

@public_bp.route("/booking/stripe/status/<reference>")
def stripe_status(reference: str):
    booking = db.session.scalar(
        select(Booking).where(Booking.reference == reference)
    )
    if booking is None:
        return jsonify({"ok": False, "status": "not_found"}), 404
    from models import Payment
    payment = db.session.scalar(
        select(Payment)
        .where(Payment.booking_id == booking.id)
        .where(Payment.provider == "stripe")
        .order_by(Payment.id.desc())
        .limit(1)
    )
    if payment is not None:
        payment_service.sync_stripe_payment(payment, booking)
    return jsonify({
        "ok": True,
        "status": booking.status,
        "reference": booking.reference,
    })


@public_bp.route("/booking/stripe/success/<reference>")
def stripe_success(reference: str):
    """Return page after Stripe Checkout; webhook remains authoritative."""
    booking = db.session.scalar(
        select(Booking).where(Booking.reference == reference)
    )
    if booking is None:
        abort(404)
    from models import Payment
    payment = db.session.scalar(
        select(Payment)
        .where(Payment.booking_id == booking.id)
        .where(Payment.provider == "stripe")
        .order_by(Payment.id.desc())
        .limit(1)
    )
    if payment is not None:
        payment_service.sync_stripe_payment(payment, booking)
    if booking.status == "confirmed":
        flash("Payment confirmed.", "success")
    else:
        flash("Payment confirmation is being processed.", "info")
    return redirect(url_for("public.booking_confirmation", reference=reference))


@public_bp.route("/booking/stripe/cancel/<reference>")
def stripe_cancel(reference: str):
    booking = db.session.scalar(
        select(Booking).where(Booking.reference == reference)
    )
    if booking is not None:
        flash("Payment was cancelled. Your booking is still pending.", "warning")
    return redirect(url_for("public.index"))


# ─── PayPal return ──────────────────────────────────────────────────
@public_bp.route("/booking/paypal/return")
def booking_paypal_return():
    payment_id = request.args.get("paymentId", "").strip()
    payer_id = request.args.get("PayerID", "").strip()

    if not payment_id or not payer_id:
        flash("Missing PayPal parameters.", "danger")
        return redirect(url_for("public.index"))

    from models import Payment
    payment = db.session.scalar(select(Payment).where(Payment.provider_payment_id == payment_id).limit(1))
    if payment is None:
        flash("We could not find that payment.", "danger")
        return redirect(url_for("public.index"))

    try:
        payment_service.execute_payment(payment, payer_id)
    except Exception as exc:
        current_app.logger.exception("PayPal execute failed: %s", exc)
        flash("Payment could not be completed.", "danger")
        db.session.commit()
        return redirect(url_for("public.index"))

    booking = db.session.get(Booking, payment.booking_id)
    try:
        if booking is not None:
            booking_service.mark_confirmed(booking, role="system")
    except Exception as exc:
        current_app.logger.warning("could not mark confirmed: %s", exc)

    db.session.commit()
    if booking is not None:
        return redirect(url_for("public.booking_confirmation", reference=booking.reference))
    return redirect(url_for("public.index"))


# ─── PayPal cancel ──────────────────────────────────────────────────
@public_bp.route("/booking/paypal/cancel")
def booking_paypal_cancel():
    flash("Payment was cancelled. Your booking is still pending.", "warning")
    return redirect(url_for("public.index"))


# ─── Confirmation ───────────────────────────────────────────────────
@public_bp.route("/booking/confirmation/<reference>")
def booking_confirmation(reference: str):
    booking = db.session.scalar(select(Booking).where(Booking.reference == reference))
    if booking is None:
        abort(404)

    from models import (
        BookingItem,
        BookingRoom,
        Destination,
        Hotel,
        HotelFacility,
        HotelImage,
        Room,
    )

    items = list(db.session.scalars(select(BookingItem).where(BookingItem.booking_id == booking.id).order_by(BookingItem.id)))
    primary_item = next((it for it in items if it.item_type == "primary"), items[0] if items else None)
    destination = None
    hotel_obj = None
    hotel_images = []
    hotel_facilities = []
    hotel_room_obj = None
    booking_rooms_detail: list[dict] = []

    if booking.product_type == PRODUCT_TYPE_HOTEL and primary_item is not None:
        hotel_room_obj = db.session.get(Room, primary_item.product_id)
        hotel_obj = db.session.get(Hotel, hotel_room_obj.hotel_id) if hotel_room_obj is not None else None
        if hotel_obj is not None:
            hotel_images = list(db.session.scalars(select(HotelImage).where(HotelImage.hotel_id == hotel_obj.id).order_by(HotelImage.sort_order)))
            hotel_facilities = list(db.session.scalars(select(HotelFacility).where(HotelFacility.hotel_id == hotel_obj.id).order_by(HotelFacility.id).limit(8)))
            if hotel_obj.destination_id:
                destination = db.session.get(Destination, hotel_obj.destination_id)

        for br in db.session.scalars(select(BookingRoom).where(BookingRoom.booking_id == booking.id).order_by(BookingRoom.room_index)):
            br_room = db.session.get(Room, br.room_id)
            booking_rooms_detail.append({
                "room": br_room, "room_index": br.room_index, "adults": br.adults, "children": br.children,
                "infants": br.infants, "child_ages": br.child_ages or [], "line_total": br.line_total, "currency": br.currency,
            })

    return render_template(
        "public/booking_confirmation.html",
        booking=booking,
        payment_service_configured=payment_service.is_configured(),
        hotel_obj=hotel_obj,
        hotel_room_obj=hotel_room_obj,
        hotel_images=hotel_images,
        hotel_facilities=hotel_facilities,
        booking_rooms_detail=booking_rooms_detail,
        destination=destination,
    )
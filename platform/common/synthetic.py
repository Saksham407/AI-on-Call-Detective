import random
from datetime import date, datetime, time, timedelta, timezone

FAKE_FIRST_NAMES = [
    "Avery",
    "Jordan",
    "Casey",
    "Riley",
    "Morgan",
    "Quinn",
    "Taylor",
    "Cameron",
    "Drew",
    "Skyler",
    "Harper",
    "Rowan",
    "Emerson",
    "Finley",
    "Sage",
    "Parker",
]
FAKE_LAST_NAMES = [
    "Fakerson",
    "Testman",
    "Exampleton",
    "Sampley",
    "Mockworth",
    "Placeholder",
    "Demodale",
    "Synthetic",
]
FAKE_STREETS = [
    "Fixture Avenue",
    "Testbed Lane",
    "Placeholder Road",
    "Sample Street",
    "Example Way",
    "Synthetic Boulevard",
]
FAKE_CITIES = [
    ("Testville", "TS"),
    ("Mockburg", "MK"),
    ("Sampleton", "SP"),
    ("Demofield", "DF"),
]
HUBS = [
    "HUB-ALPHA",
    "HUB-BRAVO",
    "HUB-CHARLIE",
    "HUB-DELTA",
    "HUB-ECHO",
    "HUB-FOXTROT",
]


def iso_z(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_date(value):
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    return date.fromisoformat(str(value))


def _matches_fault(fault, ship_date, carrier, service_level):
    if not fault or not bool(fault.get("enabled", False)):
        return False
    fault_date = fault.get("date")
    if fault_date and parse_date(fault_date) != ship_date:
        return False
    if fault.get("carrier") and fault["carrier"] != carrier:
        return False
    levels = fault.get("service_levels")
    if levels and service_level not in levels:
        return False
    return True


def generate_dataset(config):
    synthetic = config["synthetic"]
    seed = int(synthetic.get("seed", 20261217))
    days = int(synthetic.get("days", 28))
    end_date = parse_date(synthetic.get("end_date", "2026-12-20"))
    start_date = end_date - timedelta(days=days - 1)
    carriers = list(synthetic.get("carriers", ["ORBIT_FREIGHT", "NOVA_POST", "CREST_COURIER"]))
    carrier_factors = synthetic.get("carrier_factors", {})
    service_configs = synthetic.get(
        "service_levels",
        {
            "standard": {"base_count": 14, "promised_hours": 48},
            "express": {"base_count": 9, "promised_hours": 24},
            "freight": {"base_count": 6, "promised_hours": 72},
        },
    )
    weekday_factors = synthetic.get(
        "weekday_volume_factors", [1.0, 1.06, 1.10, 1.08, 1.02, 0.62, 0.40]
    )
    normal = synthetic.get("normal", {})
    normal_exception_probability = float(normal.get("exception_probability", 0.05))
    normal_delay_probability = float(normal.get("delay_probability", 0.08))
    holiday_factors = synthetic.get("holiday_volume_factors") or {}
    fault = config.get("fault_injection") or {}

    rng = random.Random(seed)
    shipments = []
    scans = []
    scan_counter = 0
    shipment_seq = 0

    for day_offset in range(days):
        ship_date = start_date + timedelta(days=day_offset)
        weekday_factor = float(weekday_factors[ship_date.weekday()])
        for carrier in carriers:
            carrier_factor = float(carrier_factors.get(carrier, 1.0))
            for service_level, service_cfg in service_configs.items():
                base_count = int(service_cfg.get("base_count", 8))
                promised_hours = int(service_cfg.get("promised_hours", 48))
                is_anomaly = _matches_fault(fault, ship_date, carrier, service_level)
                holiday_factor = float(holiday_factors.get(ship_date.isoformat(), 1.0))
                volume_factor = (
                    float(fault.get("volume_multiplier", 1.0)) if is_anomaly else holiday_factor
                )
                count = max(
                    1,
                    round(
                        base_count
                        * weekday_factor
                        * carrier_factor
                        * volume_factor
                        * rng.uniform(0.90, 1.10)
                    ),
                )

                for _ in range(count):
                    shipment_seq += 1
                    shipment_id = f"shp-{ship_date.strftime('%Y%m%d')}-{shipment_seq:05d}"
                    first = rng.choice(FAKE_FIRST_NAMES)
                    last = rng.choice(FAKE_LAST_NAMES)
                    customer_name = f"{first} {last}"
                    customer_email = f"{first.lower()}.{last.lower()}.{shipment_seq}@example.test"
                    customer_phone = f"+1-555-{rng.randint(100, 999):03d}-{rng.randint(1000, 9999):04d}"
                    street = rng.choice(FAKE_STREETS)
                    city, state = rng.choice(FAKE_CITIES)
                    shipping_address = f"{rng.randint(100, 9999)} {street}, {city}, {state} {rng.randint(10000, 99999)}"
                    origin_hub, destination_hub = rng.sample(HUBS, 2)
                    shipped_at = datetime.combine(
                        ship_date, time(8, 0, 0), tzinfo=timezone.utc
                    ) + timedelta(seconds=rng.randint(0, 10 * 3600))
                    promised_delivery_at = shipped_at + timedelta(hours=promised_hours)

                    exception_probability = (
                        float(fault.get("exception_probability", 0.62))
                        if is_anomaly
                        else normal_exception_probability
                    )
                    delay_probability = (
                        float(fault.get("delay_probability", 0.55))
                        if is_anomaly
                        else normal_delay_probability
                    )
                    has_exception = rng.random() < exception_probability
                    delayed = rng.random() < delay_probability
                    if delayed:
                        extra_delay = rng.uniform(4, 24)
                        if is_anomaly:
                            extra_delay += rng.uniform(16, 36)
                        actual_hours = promised_hours + extra_delay
                    else:
                        actual_hours = max(4.0, promised_hours - rng.uniform(1.5, 9.0))
                    delivered_at = shipped_at + timedelta(hours=actual_hours)

                    token = f"carrier_api_fake_{carrier.lower()}_{rng.getrandbits(48):012x}"
                    webhook_secret = f"whsec_fake_{rng.getrandbits(48):012x}"
                    declared_value = round(rng.uniform(15.0, 2400.0), 2)

                    shipment = {
                        "shipment_id": shipment_id,
                        "order_id": f"ord-{shipment_seq:06d}",
                        "tracking_number": f"TRK{shipment_seq:09d}",
                        "carrier": carrier,
                        "service_level": service_level,
                        "status": "DELIVERED",
                        "recipient": {
                            "name": customer_name,
                            "email": customer_email,
                            "phone": customer_phone,
                            "address": shipping_address,
                        },
                        "origin_hub": origin_hub,
                        "destination_hub": destination_hub,
                        "promised_delivery_at": iso_z(promised_delivery_at),
                        "shipped_at": iso_z(shipped_at),
                        "delivered_at": iso_z(delivered_at),
                        "declared_value_usd": declared_value,
                        "carrier_account_token": token,
                        "carrier_webhook_secret": webhook_secret,
                        "updated_at": iso_z(delivered_at),
                    }
                    shipments.append(shipment)

                    raw_events = [
                        ("CREATED", shipped_at, origin_hub, "Shipment record created"),
                        ("PICKED_UP", shipped_at + timedelta(hours=2), origin_hub, "Parcel picked up"),
                        (
                            "IN_TRANSIT",
                            shipped_at + timedelta(hours=12),
                            rng.choice(HUBS),
                            f"Linehaul from {origin_hub} to {destination_hub}",
                        ),
                    ]
                    if has_exception:
                        if is_anomaly:
                            exception_note = "HUB_SORT_FAILURE conveyor outage at sorting hub"
                        else:
                            exception_note = rng.choice(
                                [
                                    "MECHANICAL_DELAY at sorting hub",
                                    "WEATHER_HOLD at regional hub",
                                    "MISSED_LINEHAUL connection",
                                    "ADDRESS_REVIEW pending confirmation",
                                ]
                            )
                        raw_events.append(
                            (
                                "EXCEPTION",
                                shipped_at + timedelta(hours=promised_hours * 0.35),
                                rng.choice(HUBS),
                                exception_note,
                            )
                        )
                    raw_events.append(
                        (
                            "OUT_FOR_DELIVERY",
                            delivered_at - timedelta(hours=3),
                            destination_hub,
                            "Out for final delivery",
                        )
                    )
                    raw_events.append(
                        ("DELIVERED", delivered_at, destination_hub, "Delivered to recipient")
                    )
                    raw_events.sort(key=lambda item: (item[1], item[0]))
                    for event_type, event_time, hub_id, notes in raw_events:
                        scan_counter += 1
                        if scan_counter % 29 == 0:
                            notes = (
                                f"{notes}; recipient contact {customer_email} / {customer_phone}; "
                                f"callback token {webhook_secret}"
                            )
                        scans.append(
                            {
                                "event_id": f"evt-{shipment_id}-{scan_counter:06d}",
                                "shipment_id": shipment_id,
                                "carrier": carrier,
                                "event_type": event_type,
                                "event_time": iso_z(event_time),
                                "hub_id": hub_id,
                                "location": hub_id.replace("HUB-", "").title(),
                                "notes": notes,
                            }
                        )

    return {
        "shipments": shipments,
        "scans": scans,
        "metadata": {
            "seed": seed,
            "days": days,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "shipment_count": len(shipments),
            "scan_count": len(scans),
            "carriers": carriers,
            "service_levels": list(service_configs.keys()),
        },
    }

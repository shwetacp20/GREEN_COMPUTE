from datetime import date, timedelta

from ..models import Asset, EnergyRecord, db

# Default India grid emission factor (kg CO2 per kWh), Central Electricity Authority (CEA).
# Note: Energy values are estimated from rated wattage and daily usage hours unless
# overwritten by a manual smart-plug / meter reading.
EMISSION_FACTOR = 0.71


def daily_energy(asset):
    """Estimate daily energy (kWh) and carbon emissions (kg CO2) from rated specs."""
    watts = asset.rated_watts or 0.0
    hours = asset.daily_hours or 0.0
    kwh = watts * hours / 1000.0
    return round(kwh, 3), round(kwh * EMISSION_FACTOR, 3)


def carbon_from_kwh(kwh, emission_factor=EMISSION_FACTOR):
    """Compute kg CO2 emissions for a measured or estimated kWh value."""
    return round(float(kwh) * emission_factor, 3)


def generate_daily_records(target_date=None):
    """Write one estimated EnergyRecord per operational asset for target_date.

    Skips assets in E-waste or Disposed status and avoids duplicating an existing
    record for the same asset and date. Returns the number of records created.
    """
    record_date = target_date or date.today()
    operational_assets = Asset.query.filter(
        Asset.status.in_(["Active", "Repair"])
    ).all()

    existing_asset_ids = {
        row[0]
        for row in db.session.query(EnergyRecord.asset_id)
        .filter(EnergyRecord.date == record_date)
        .all()
    }

    created = 0
    for asset in operational_assets:
        if asset.asset_id in existing_asset_ids:
            continue
        kwh, co2 = daily_energy(asset)
        db.session.add(
            EnergyRecord(
                asset_id=asset.asset_id,
                date=record_date,
                power_consumption=kwh,
                carbon_emission=co2,
            )
        )
        created += 1

    if created:
        db.session.commit()
    return created


def upsert_manual_reading(asset, record_date, kwh):
    """Create or update a single day's EnergyRecord from a manual meter reading."""
    kwh_val = round(float(kwh), 3)
    co2_val = carbon_from_kwh(kwh_val)

    existing = EnergyRecord.query.filter_by(
        asset_id=asset.asset_id, date=record_date
    ).first()
    if existing:
        existing.power_consumption = kwh_val
        existing.carbon_emission = co2_val
        record = existing
    else:
        record = EnergyRecord(
            asset_id=asset.asset_id,
            date=record_date,
            power_consumption=kwh_val,
            carbon_emission=co2_val,
        )
        db.session.add(record)

    db.session.commit()
    return record


def seed_energy_history(days=90, end_date=None):
    """Seed `days` days of historical EnergyRecord data deterministically and idempotently."""
    ref_end = end_date or date.today()
    assets = Asset.query.order_by(Asset.asset_id).all()
    if not assets:
        return 0

    existing_pairs = set(
        db.session.query(EnergyRecord.asset_id, EnergyRecord.date).all()
    )

    to_insert = []
    for asset in assets:
        base_kwh, _ = daily_energy(asset)
        if base_kwh <= 0:
            continue

        # Operational assets log all `days` days; retired/e-waste assets log earlier history.
        if asset.status == "Disposed":
            day_offsets = range(days - 1, 29, -1)
        elif asset.status == "E-waste":
            day_offsets = range(days - 1, 13, -1)
        else:
            day_offsets = range(days - 1, -1, -1)

        for offset in day_offsets:
            rec_date = ref_end - timedelta(days=offset)
            if (asset.asset_id, rec_date) in existing_pairs:
                continue

            # Deterministic +/-10% daily usage variation so charts show realistic fluctuation.
            factor = 0.90 + ((asset.asset_id * 7 + offset * 3) % 21) * 0.01
            kwh = round(base_kwh * factor, 3)
            co2 = carbon_from_kwh(kwh)
            to_insert.append(
                EnergyRecord(
                    asset_id=asset.asset_id,
                    date=rec_date,
                    power_consumption=kwh,
                    carbon_emission=co2,
                )
            )

    if to_insert:
        db.session.bulk_save_objects(to_insert)
        db.session.commit()
    return len(to_insert)

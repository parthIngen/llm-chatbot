"""Shared field aliases, header labels, and record projection helpers for trip find queries."""

import re
from typing import Any, Dict, List, Optional, Tuple


SELECT_COLUMN_LABELS: Dict[str, str] = {
    "shipmentNo": "Shipment No",
    "tripId": "Trip ID",
    "fleetId": "Fleet ID",
    "ATA": "ATA",
    "ATD": "ATD",
    "vehicleNo": "Vehicle No",
    "Transporter": "Transporter",
    "runDate": "Run Date",
    "tripStatus": "Trip Status",
    "source": "Source",
    "destination": "Destination",
    "Route": "Route",
    "region": "Region",
    "state": "State",
    "area": "Area",
    "branch": "Branch",
    "shipmentMethod": "Shipment Method",
    "routeCategory": "Route Category",
    "driverName": "Driver Name",
    "driverMobile": "Driver Mobile",
    "closeremark": "Close Remark",
    "closeByDevice": "Close By Device",
    "tripDistance": "Trip Distance",
    "GPS": "GPS",
    "FixedELock": "Fixed E-Lock",
    "PortableELock": "Portable E-Lock",
    "vendor": "Vendor",
    "vendorgps": "Vendor GPS",
    "vendorfixedelock": "Vendor Fixed E-Lock",
    "vendorportableelock": "Vendor Portable E-Lock",
}

SELECT_FIELD_API_ALIASES: Dict[str, Tuple[str, ...]] = {
    "shipmentNo": ("shipmentNo", "shipment_no", "shipmentno", "shipmentNumber", "tripId", "trip_id", "tripid"),
    "tripId": ("tripId", "trip_id", "tripid"),
    "fleetId": ("fleetId", "FleetId", "fleet_id", "fleetid"),
    "ATA": ("ATA", "ata", "actual_destination_arrival_time", "actualDestinationArrivalTime"),
    "ATD": ("ATD", "atd", "actual_source_departure_time", "actualSourceDepartureTime"),
    "vehicleNo": ("vehicleNo", "vehicle_no", "vehicleno", "vehicleNumber"),
    "Transporter": ("Transporter", "transporter", "transporter_name", "transporterName"),
    "runDate": ("runDate", "run_date", "rundate"),
    "tripStatus": ("tripStatus", "trip_status", "tripstatus"),
    "source": ("source", "source_name", "sourceName", "source_code", "sourceCode"),
    "destination": ("destination", "destination_name", "destinationName", "destination_code", "destinationCode"),
    "Route": ("Route", "route", "route_name", "routeName"),
    "region": ("region", "region_name", "regionName", "region_code", "regionCode"),
    "state": ("state", "state_name", "stateName"),
    "area": ("area", "area_name", "areaName"),
    "branch": ("branch", "branch_name", "branchName"),
    "shipmentMethod": ("shipmentMethod", "shipment_method"),
    "routeCategory": ("routeCategory", "route_category", "tripTypeName", "trip_type"),
    "driverName": ("driverName", "driver_name"),
    "driverMobile": ("driverMobile", "driver_mobile"),
    "closeremark": ("closeremark", "close_remark", "closeRemark", "closeRemarks"),
    "closeByDevice": ("closeByDevice", "close_by_device", "closebydevice"),
    "tripDistance": ("tripDistance", "trip_distance"),
    "GPS": ("GPS", "gps", "FixedGPS", "fixed_gps_status"),
    "FixedELock": ("FixedELock", "fixed_elock_status", "fixedelock"),
    "PortableELock": ("PortableELock", "portable_elock_status", "portableelock"),
    "vendor": ("vendor", "vendor_name"),
    "vendorgps": ("vendorgps", "gps_vendor_name", "gpsVendorName", "vendor_gps", "vendorGps"),
    "vendorfixedelock": ("vendorfixedelock", "gps_vendor2", "gpsVendor2", "vendor_fixed_elock", "vendorFixedElock"),
    "vendorportableelock": ("vendorportableelock", "gps_vendor3", "gpsVendor3", "vendor_portable_elock", "vendorPortableElock"),
}


def format_column_header(field_name: str) -> str:
    """Return a clean human-readable column header for a canonical or raw field name."""
    if field_name in SELECT_COLUMN_LABELS:
        return SELECT_COLUMN_LABELS[field_name]
    s1 = re.sub(r'(.)([A-Z][a-z]+)', r'\1 \2', field_name)
    s2 = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', s1)
    s3 = s2.replace('_', ' ').strip()
    return ' '.join(word.capitalize() for word in s3.split()) or field_name


def _normalize_key(k: str) -> str:
    return re.sub(r'[^a-z0-9]', '', k.lower())


def resolve_record_field_value(row: Dict[str, Any], field_name: str) -> Any:
    """Resolve a projected field's value from an API record, checking canonical and snake_case aliases."""
    if not isinstance(row, dict):
        return ""
    aliases = SELECT_FIELD_API_ALIASES.get(field_name, (field_name,))
    for key in aliases:
        if key in row and row[key] is not None:
            return row[key]
    norm_targets = {_normalize_key(a) for a in aliases}
    for k, v in row.items():
        if _normalize_key(str(k)) in norm_targets and v is not None:
            return v
    return ""


def infer_display_columns(
    records: List[Dict[str, Any]],
    selected_fields: Optional[List[str]] = None,
) -> List[str]:
    """Determine ordered display columns from selected_fields or returned record keys (excluding _id)."""
    if selected_fields:
        return list(selected_fields)
    cols: List[str] = []
    seen = set()
    for row in records:
        if isinstance(row, dict):
            for k in row.keys():
                if k == "_id" or k in seen:
                    continue
                seen.add(k)
                cols.append(k)
    return cols or ["id", "data"]

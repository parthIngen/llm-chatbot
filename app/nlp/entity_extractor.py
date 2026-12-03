"""
Entity Extractor Module for Logistics Chatbot V2.

Performs deterministic, rule-based extraction for domain entities:
- Date ranges and temporal groupings
- Shipment / Trip IDs
- Vehicle registration numbers
- Route codes
- Transporter names
- Tracking device vendors
- Geographic hierarchies: Regions, States, Branches, Areas
- Top-N limits and ranking dimensions
- Metrics (trip count, unique vehicles, unique transporters, distance)
- Master data status (vehicle master, route master, fleet master)

All extractions are deterministic and validated against master data where applicable.
Semantic similarity is NEVER used alone for database IDs or exact codes.
"""

from __future__ import annotations

import re
import datetime
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple, Union

# Import battle-tested deterministic parsers and dictionaries from intent detector
from app.llm.intent_detector import (
    extract_date_range,
    _resolve_month_range,
    extract_device_vendor,
    detect_top_device_vendors,
    detect_vehicle_master,
    detect_route_master,
    detect_fleet_master,
    extract_single_shipment_lookup,
    detect_date_grouping,
    detect_top_n_grouped_query,
    is_top_transporters_query,
    extract_specific_transporter,
    detect_regions,
    detect_indian_states,
    extract_area,
    extract_branch,
    extract_route,
    extract_vehicle_list,
    is_valid_indian_vehicle_no,
    extract_region,
    extract_shipment_methods,
    detect_close_by_device_query,
    detect_device_analytics,
    detect_unique_or_list_field,
    extract_distance_filters,
    extract_source_location,
    extract_destination_location,
    VALID_INDIAN_STATE_CODES,
    _INDIAN_STATES_MAP,
    _TRANSPORTER_STOP_WORDS,
    _AREA_BRANCH_STOP_WORDS,
)

# ---------------------------------------------------------
# Canonical Master Data & Synonym Dictionaries
# ---------------------------------------------------------

VALID_REGIONS: Set[str] = {
    "North", "South", "East", "West", "Central",
    "North East", "North West", "South East", "South West"
}

VALID_DEVICE_VENDORS: Set[str] = {
    "Secutrak_TP", "wheelseye_bluedart", "Fleetx", "Axestrack",
    "Gtropy", "Eicher", "G-Trac", "ashokleyland", "Ashok",
    "tatamotors", "Tata", "Kiasaint", "Lynkit", "Wheelseye",
    "Secutrak", "ThirdParty"
}

VALID_INDIAN_STATES: Set[str] = {
    canon for canon, _ in _INDIAN_STATES_MAP
}

CANONICAL_DIMENSIONS: Dict[str, str] = {
    # Transporter synonyms
    "transporter": "transporter",
    "transporters": "transporter",
    "carrier": "transporter",
    "carriers": "transporter",
    "contractor": "transporter",
    "contractors": "transporter",
    
    # Vehicle synonyms
    "vehicle": "vehicleNo",
    "vehicles": "vehicleNo",
    "vehicleno": "vehicleNo",
    "vehicle_number": "vehicleNo",
    "truck": "vehicleNo",
    "trucks": "vehicleNo",
    "lorry": "vehicleNo",
    "lorries": "vehicleNo",
    "veh": "vehicleNo",
    
    # Route synonyms
    "route": "Route",
    "routes": "Route",
    "lane": "Route",
    "lanes": "Route",
    "corridor": "Route",
    
    # State synonyms
    "state": "state",
    "states": "state",
    "province": "state",
    
    # Region synonyms
    "region": "region",
    "regions": "region",
    
    # Branch synonyms
    "branch": "branch",
    "branches": "branch",
    "hub": "branch",
    "hubs": "branch",
    "bde": "branch",
    
    # Area synonyms
    "area": "area",
    "areas": "area",
    "zone": "area",
    "zones": "area",
    
    # Shipment method synonyms
    "shipmentmethod": "shipmentMethod",
    "shipment_method": "shipmentMethod",
    "shipment methods": "shipmentMethod",
    "feeder type": "shipmentMethod",
    "feeder types": "shipmentMethod",
    "route type": "shipmentMethod",
    "route types": "shipmentMethod",
    "mode": "shipmentMethod",
    
    # Device / CloseByDevice
    "closebydevice": "closeByDevice",
    "close by device": "closeByDevice",
    "device": "vendorgps",
    
    # Origin / Destination
    "source": "source",
    "origin": "source",
    "destination": "destination",
}

METRIC_SYNONYMS: Dict[str, str] = {
    "trips": "TotalTrip",
    "trip": "TotalTrip",
    "trip count": "TotalTrip",
    "trip counts": "TotalTrip",
    "total trips": "TotalTrip",
    "trip volume": "TotalTrip",
    "trip volumes": "TotalTrip",
    "number of trips": "TotalTrip",
    "unique vehicles": "unique_vehicles",
    "distinct vehicles": "unique_vehicles",
    "unique transporters": "unique_transporters",
    "distinct transporters": "unique_transporters",
    "distance": "distance",
    "gps distance": "distance",
}


@dataclass
class ExtractedEntities:
    """Canonical container for all deterministically extracted query entities."""
    # Dates
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    date_grouping: Optional[str] = None  # "day" or "month"
    
    # Identifiers
    shipment_numbers: List[str] = field(default_factory=list)
    vehicle_numbers: List[str] = field(default_factory=list)
    route_codes: List[str] = field(default_factory=list)
    
    # Entities / Master Data
    transporters: List[str] = field(default_factory=list)
    device_vendors: List[str] = field(default_factory=list)
    regions: List[str] = field(default_factory=list)
    states: List[str] = field(default_factory=list)
    branches: List[str] = field(default_factory=list)
    areas: List[str] = field(default_factory=list)
    shipment_methods: List[str] = field(default_factory=list)
    
    # Grouping & Analytics
    top_n: Optional[int] = None
    group_dimension: Optional[str] = None
    is_top_n_combined: bool = False
    metrics: List[str] = field(default_factory=list)
    
    # Status & Flags
    trip_status: Optional[str] = None  # "Running", "Closed", "Cancelled", "Valid"
    vehicle_master: Optional[str] = None  # "inside", "outside"
    route_master: Optional[str] = None    # "inside", "outside"
    fleet_master: Optional[str] = None    # "inside", "outside"
    
    # Device specifics
    device_analytics: Optional[Dict[str, Any]] = None
    close_by_device: Optional[Dict[str, Any]] = None
    device_feature: Optional[str] = None   # "fixed_elock", "portable_elock", "fixed_gps", "all_devices"
    device_polarity: Optional[str] = None  # "negative", "positive", "inactive", "active"
    slots: Dict[str, Any] = field(default_factory=dict)
    
    # Locations
    source: Optional[str] = None
    destination: Optional[str] = None
    
    # Diagnostics
    validation_errors: List[str] = field(default_factory=list)
    raw_entities: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Convert to standard dictionary format."""
        return {k: v for k, v in self.__dict__.items() if v is not None and v != []}


class EntityExtractor:
    """
    Deterministic Entity Extractor.
    Extracts structured entities, normalizes synonyms to canonical fields,
    and validates values against master data catalogs.
    """

    def __init__(self):
        pass

    def extract(self, text: str, reference_now: Optional[datetime.datetime] = None) -> ExtractedEntities:
        """
        Deterministically extracts all relevant entities from the query text.
        """
        ref_now = reference_now or datetime.datetime.now()
        entities = ExtractedEntities()
        raw: Dict[str, Any] = {}
        errors: List[str] = []

        if not text or not text.strip():
            entities.validation_errors = ["Empty query text"]
            return entities

        from app.utils.query_preprocessor import normalize_query_text
        text_clean = normalize_query_text(text.strip())
        text_lower = text_clean.lower()

        # 1. Date Range & Grouping
        start_date, end_date = extract_date_range(text_clean, reference_now=ref_now)
        if not start_date or not end_date:
            start_date, end_date = _resolve_month_range(text_lower, ref_now)
        
        # Handle relative terms if still not resolved
        if not start_date or not end_date:
            if "today" in text_lower:
                d_str = ref_now.strftime("%Y-%m-%d")
                start_date, end_date = f"{d_str} 00:00:00", f"{d_str} 23:59:59"
            elif "yesterday" in text_lower:
                y_dt = ref_now - datetime.timedelta(days=1)
                d_str = y_dt.strftime("%Y-%m-%d")
                start_date, end_date = f"{d_str} 00:00:00", f"{d_str} 23:59:59"

        if start_date:
            entities.start_date = start_date
            entities.end_date = end_date
            raw["date_range"] = [start_date, end_date]

        entities.date_grouping = detect_date_grouping(text_clean)
        if entities.date_grouping:
            raw["date_grouping"] = entities.date_grouping

        # 2. Shipment / Trip IDs
        single_ship = extract_single_shipment_lookup(text_clean)
        if single_ship:
            entities.shipment_numbers = [single_ship]
            raw["shipment_numbers"] = [single_ship]

        # 3. Vehicle Numbers (validated with Indian registration plate format)
        vehs = extract_vehicle_list(text_clean)
        if vehs:
            entities.vehicle_numbers = vehs
            raw["vehicle_numbers"] = vehs
        else:
            # Check for a single vehicle pattern e.g. "MH04AB1234"
            single_veh_matches = re.findall(r'\b[A-Za-z]{2}\s*\d{1,2}\s*[A-Za-z]{1,3}\s*\d{4}\b', text_clean)
            valid_single = [re.sub(r'\s+', '', v).upper() for v in single_veh_matches if is_valid_indian_vehicle_no(v)]
            if valid_single:
                entities.vehicle_numbers = valid_single
                raw["vehicle_numbers"] = valid_single

        # 4. Route Codes
        routes = extract_route(text_clean)
        if routes:
            if isinstance(routes, list):
                entities.route_codes = routes
            else:
                entities.route_codes = [routes]
            raw["route_codes"] = entities.route_codes

        # 5. Transporters
        transporter_data = extract_specific_transporter(text_clean)
        if transporter_data:
            if isinstance(transporter_data, list):
                entities.transporters = transporter_data
            else:
                entities.transporters = [transporter_data]
            raw["transporters"] = entities.transporters

        # 6. Device Vendors
        vendor = extract_device_vendor(text_clean)
        if vendor:
            if vendor in VALID_DEVICE_VENDORS:
                entities.device_vendors = [vendor]
                raw["device_vendors"] = [vendor]
            else:
                errors.append(f"Unrecognized device vendor '{vendor}'")

        top_vendors = detect_top_device_vendors(text_clean)
        if top_vendors:
            raw["top_device_vendors"] = top_vendors

        # 7. Regions (validated against master set)
        extracted_regs = extract_region(text_clean)
        if not extracted_regs:
            detected_regs = detect_regions(text_clean)
            if detected_regs:
                extracted_regs = detected_regs

        if extracted_regs:
            reg_list = extracted_regs if isinstance(extracted_regs, list) else [extracted_regs]
            valid_regs = []
            for r in reg_list:
                r_title = r.title()
                if r_title in VALID_REGIONS:
                    valid_regs.append(r_title)
                else:
                    errors.append(f"Invalid region '{r}'")
            entities.regions = valid_regs
            raw["regions"] = valid_regs

        # 8. Indian States (validated against master set)
        detected_states = detect_indian_states(text_clean)
        if detected_states:
            valid_states = []
            for s in detected_states:
                if s in VALID_INDIAN_STATES:
                    valid_states.append(s)
                else:
                    errors.append(f"Invalid Indian state '{s}'")
            entities.states = valid_states
            raw["states"] = valid_states

        # 9. Branches
        branches = extract_branch(text_clean)
        if branches:
            entities.branches = branches if isinstance(branches, list) else [branches]
            raw["branches"] = entities.branches

        # 10. Areas
        areas = extract_area(text_clean)
        if areas:
            entities.areas = areas if isinstance(areas, list) else [areas]
            raw["areas"] = entities.areas

        # 11. Shipment Methods
        sms = extract_shipment_methods(text_clean)
        if sms:
            entities.shipment_methods = sms if isinstance(sms, list) else [sms]
            raw["shipment_methods"] = entities.shipment_methods

        # 12. Top-N Ranking / Grouping
        top_n_info = detect_top_n_grouped_query(text_clean)
        if top_n_info:
            field_name, limit = top_n_info
            entities.group_dimension = field_name
            entities.top_n = limit
            raw["top_n"] = limit
            raw["group_dimension"] = field_name

        # Detect explicit top-N combined query phrases
        # e.g., "top 5 routes combined", "combined trip volume of the leading 10 transporters",
        # "total trips across top 5 states"
        is_combined = bool(
            re.search(r'\b(?:combined|together|cumulative|total\s+(?:trips\s+across|volume\s+across))\b', text_lower)
            and (entities.top_n or re.search(r'\b(?:top|leading)\s*\d*\b', text_lower))
        )
        entities.is_top_n_combined = is_combined
        if is_combined:
            raw["is_top_n_combined"] = True

        # If top_n not extracted by detect_top_n_grouped_query but phrase has "top N" or "leading N"
        if entities.top_n is None:
            m_top = re.search(r'\b(?:top|leading|highest|first)\s*(\d+)\b', text_lower)
            if m_top:
                entities.top_n = int(m_top.group(1))
                raw["top_n"] = entities.top_n

        # If dimension not set yet, check for dimension keywords
        if entities.group_dimension is None:
            for keyword, canon_field in CANONICAL_DIMENSIONS.items():
                if re.search(rf'\b{re.escape(keyword)}\b', text_lower):
                    entities.group_dimension = canon_field
                    break

        # 13. Metrics Detection
        metrics: List[str] = []
        if re.search(r'\b(?:unique|distinct)\s+vehicles?\b', text_lower):
            metrics.append("unique_vehicles")
        if re.search(r'\b(?:unique|distinct)\s+transporters?\b', text_lower):
            metrics.append("unique_transporters")
        if re.search(r'\b(?:distance|gps distance|kms?|kilometers?)\b', text_lower):
            metrics.append("distance")
        if not metrics or re.search(r'\b(?:trips?|trip count|volume|volumes|count)\b', text_lower):
            metrics.append("TotalTrip")
        entities.metrics = list(dict.fromkeys(metrics))
        raw["metrics"] = entities.metrics

        # 14. Trip Status
        if re.search(r'\b(?:running|active|in-transit|live)\b', text_lower):
            entities.trip_status = "Running"
        elif re.search(r'\b(?:closed|completed|delivered|done)\b', text_lower):
            entities.trip_status = "Closed"
        elif re.search(r'\b(?:cancelled|canceled)\b', text_lower):
            entities.trip_status = "Cancelled"
        elif re.search(r'\b(?:valid)\b', text_lower):
            entities.trip_status = "Valid"
        if entities.trip_status:
            raw["trip_status"] = entities.trip_status

        # 15. Master Data Presence Flags
        entities.vehicle_master = detect_vehicle_master(text_clean)
        entities.route_master = detect_route_master(text_clean)
        entities.fleet_master = detect_fleet_master(text_clean)
        if entities.vehicle_master: raw["vehicle_master"] = entities.vehicle_master
        if entities.route_master: raw["route_master"] = entities.route_master
        if entities.fleet_master: raw["fleet_master"] = entities.fleet_master

        # 16. Device Slots & Analytics (Pillar 2: Decoupled Slot-Filling)
        dev_feature = None
        if bool(re.search(r'\bfixed[\s-]*(?:e[\s-]?)?locks?\b|\bfixed[\s-]*locks?\b', text_lower)):
            dev_feature = "fixed_elock"
        elif bool(re.search(r'\bportab?le[\s-]*(?:e[\s-]?)?locks?\b|\bportab?le[\s-]*locks?\b', text_lower)):
            dev_feature = "portable_elock"
        elif bool(re.search(r'\b(?:fixed[\s-]*)?gps\b', text_lower)):
            dev_feature = "fixed_gps"
        elif bool(re.search(r'\b(?:any\s+)?(?:tracking\s+)?devices?\b', text_lower)):
            dev_feature = "all_devices"

        dev_polarity = None
        if bool(re.search(
            r"\b(?:without(?:\s+any)?|no|had\s+no|have\s+no|has\s+no|didn['’]?t\s+have|did\s+not\s+have"
            r"|doesn['’]?t\s+have|does\s+not\s+have|don['’]?t\s+have|do\s+not\s+have"
            r"|missing|lacked|lacking|not\s+having|not\s+(?:installed|equipped|fitted)|uninstalled|absent|na|n/a)\b",
            text_lower
        )):
            dev_polarity = "negative"
        elif bool(re.search(r'\b(?:inactive|no\s+connectivity|zero\s+connectivity|lost\s+connectivity)\b', text_lower)):
            dev_polarity = "inactive"
        elif bool(re.search(r'\b(?:active|connectivity\s+on)\b', text_lower)) and not bool(re.search(r'\bactive\s+trips?\b', text_lower)):
            dev_polarity = "active"
        elif bool(re.search(r'\b(?:with|equipped|installed|having|existing)\b', text_lower)):
            dev_polarity = "positive"

        entities.device_feature = dev_feature
        entities.device_polarity = dev_polarity

        dev_analytics = detect_device_analytics(text_clean)
        if not dev_analytics and dev_feature and dev_polarity:
            if dev_polarity == "negative":
                type_map = {
                    "fixed_elock": "fixedlockna",
                    "portable_elock": "portablelockna",
                    "fixed_gps": "gpsna",
                    "all_devices": "withoutanygps"
                }
                if dev_feature in type_map:
                    dev_analytics = {"analytics_type": type_map[dev_feature], "device_filters": []}
            elif dev_polarity == "inactive":
                type_map_inact = {
                    "fixed_elock": ("fixedlock", "FixedELock"),
                    "portable_elock": ("portablelock", "PortableELock"),
                    "fixed_gps": ("gps", "GPS")
                }
                if dev_feature in type_map_inact:
                    a_type, f_name = type_map_inact[dev_feature]
                    dev_analytics = {"analytics_type": a_type, "device_filters": [{"field": f_name, "operator": "eq", "value": "inactive"}]}
            elif dev_polarity == "active":
                type_map_act = {
                    "fixed_elock": ("fixedlock", "FixedELock"),
                    "portable_elock": ("portablelock", "PortableELock"),
                    "fixed_gps": ("gps", "GPS")
                }
                if dev_feature in type_map_act:
                    a_type, f_name = type_map_act[dev_feature]
                    dev_analytics = {"analytics_type": a_type, "device_filters": [{"field": f_name, "operator": "eq", "value": "active"}]}

        if dev_analytics:
            entities.device_analytics = dev_analytics
            raw["device_analytics"] = dev_analytics

        entities.slots = {
            "temporal": [entities.start_date, entities.end_date] if entities.start_date else None,
            "target": "trip",
            "device_feature": dev_feature,
            "device_polarity": dev_polarity,
            "group_dimension": entities.group_dimension,
            "top_n": entities.top_n,
            "is_top_n_combined": entities.is_top_n_combined,
            "metrics": entities.metrics,
            "trip_status": entities.trip_status
        }
        raw["slots"] = entities.slots

        close_by = detect_close_by_device_query(text_clean)
        if close_by:
            entities.close_by_device = close_by
            raw["close_by_device"] = close_by

        # 17. Locations (Source / Destination)
        src = extract_source_location(text_clean)
        if src:
            entities.source = src if isinstance(src, str) else src[0]
            raw["source"] = entities.source
        dst = extract_destination_location(text_clean)
        if dst:
            entities.destination = dst if isinstance(dst, str) else dst[0]
            raw["destination"] = entities.destination

        entities.raw_entities = raw
        entities.validation_errors = errors
        return entities


# Singleton getter
_GLOBAL_ENTITY_EXTRACTOR: Optional[EntityExtractor] = None

def get_entity_extractor() -> EntityExtractor:
    """Returns the singleton EntityExtractor instance."""
    global _GLOBAL_ENTITY_EXTRACTOR
    if _GLOBAL_ENTITY_EXTRACTOR is None:
        _GLOBAL_ENTITY_EXTRACTOR = EntityExtractor()
    return _GLOBAL_ENTITY_EXTRACTOR

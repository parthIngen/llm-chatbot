"""
Canonical Query Representation, Validation, and Normalization Module.

Converts natural-language intent and extracted entities into a canonical query plan
independent of the underlying storage engine, validates plan integrity, and converts
plans to internal API payloads.
"""

from __future__ import annotations

import re
import json
import hashlib
import datetime
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from app.nlp.entity_extractor import ExtractedEntities, CANONICAL_DIMENSIONS


# ---------------------------------------------------------
# Supported Fields & Operations for Validation
# ---------------------------------------------------------

SUPPORTED_FIELDS: Set[str] = {
    "groupId", "tripStatus", "runDate", "Route", "transporter", "vehicleNo",
    "state", "region", "branch", "area", "shipmentMethod", "vendorgps",
    "vendorfixedelock", "vendorportableelock", "closeByDevice", "source",
    "destination", "priority", "tripType", "shipmentNo", "carrier",
    "distance", "atd", "ata", "speed", "empty", "feeder", "air", "sfc",
    "delivery", "pickup", "vendor", "fleet",
    "GPS", "FixedELock", "PortableELock",
}

SUPPORTED_OPERATIONS: Set[str] = {
    "count", "find", "top_n_grouped", "top_n_combined", "summary",
    "comparison", "lookup", "distinct"
}

SUPPORTED_METRIC_FUNCTIONS: Set[str] = {
    "count", "sum", "avg", "min", "max", "unique"
}

MUTUALLY_EXCLUSIVE_STATUSES = [
    {"running", "closed"},
    {"running", "cancelled"},
    {"closed", "cancelled"},
    {"inactive", "running"},
]


# ---------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------

@dataclass
class QueryFilter:
    """Filter condition for canonical queries."""
    field: str
    operator: str  # "eq", "ne", "in", "nin", "gte", "lte", "gt", "lt", "regex"
    value: Any

    def to_dict(self) -> Dict[str, Any]:
        return {
            "field": self.field,
            "operator": self.operator,
            "value": self.value
        }


@dataclass
class QueryMetric:
    """Aggregation metric."""
    field: str
    function: str  # "count", "sum", "avg", "min", "max"
    alias: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "field": self.field,
            "function": self.function,
            "alias": self.alias
        }


@dataclass
class QuerySort:
    """Sorting specification."""
    field: str
    order: str = "desc"  # "asc" or "desc"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "field": self.field,
            "order": self.order
        }


@dataclass
class PostAggregation:
    """Post-query computation on aggregation results."""
    operation: str  # "top_n_sum", "ratio", "percentage"
    parameters: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "operation": self.operation,
            "parameters": self.parameters
        }


@dataclass
class CanonicalQueryPlan:
    """Canonical representation of a user query."""
    intent: str
    operation: str
    entity: str = "trip"
    grouping_dimensions: List[str] = field(default_factory=list)
    metrics: List[QueryMetric] = field(default_factory=list)
    filters: List[QueryFilter] = field(default_factory=list)
    sorting: List[QuerySort] = field(default_factory=list)
    limit: Optional[int] = None
    post_aggregation: Optional[PostAggregation] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "intent": self.intent,
            "operation": self.operation,
            "entity": self.entity,
            "grouping_dimensions": self.grouping_dimensions,
            "metrics": [m.to_dict() for m in self.metrics],
            "filters": [f.to_dict() for f in self.filters],
            "sorting": [s.to_dict() for s in self.sorting],
            "limit": self.limit,
            "post_aggregation": self.post_aggregation.to_dict() if self.post_aggregation else None,
            "metadata": self.metadata
        }


@dataclass
class QueryValidationResult:
    """Outcome of query plan validation."""
    is_valid: bool
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


# ---------------------------------------------------------
# Query Validator
# ---------------------------------------------------------

class QueryValidator:
    """Validates the structure and semantic coherence of a CanonicalQueryPlan."""

    @staticmethod
    def validate(plan: CanonicalQueryPlan) -> QueryValidationResult:
        errors: List[str] = []
        warnings: List[str] = []

        # 1. Validate Operation
        if plan.operation not in SUPPORTED_OPERATIONS:
            errors.append(f"Unsupported operation: '{plan.operation}'")

        # 2. Validate Grouping Dimensions
        for dim in plan.grouping_dimensions:
            if dim not in SUPPORTED_FIELDS:
                errors.append(f"Unsupported grouping dimension: '{dim}'")

        # 3. Validate Limit
        if plan.limit is not None and plan.limit <= 0:
            errors.append(f"Invalid limit: {plan.limit}. Must be a positive integer.")

        # 4. Validate Metrics
        for metric in plan.metrics:
            if metric.field not in SUPPORTED_FIELDS and metric.field != "_id":
                errors.append(f"Unsupported metric field: '{metric.field}'")
            if metric.function not in SUPPORTED_METRIC_FUNCTIONS:
                errors.append(f"Unsupported metric function: '{metric.function}'")

        # 5. Validate Filters
        filter_fields: Set[str] = set()
        date_gte: Optional[datetime.datetime] = None
        date_lte: Optional[datetime.datetime] = None
        status_values: Set[str] = set()

        for f in plan.filters:
            if f.field not in SUPPORTED_FIELDS:
                errors.append(f"Unsupported filter field: '{f.field}'")

            filter_fields.add(f.field)

            # Date Range Checks
            if f.field == "runDate":
                try:
                    val_dt = datetime.datetime.fromisoformat(str(f.value))
                    if f.operator in ("gte", "gt"):
                        date_gte = val_dt
                    elif f.operator in ("lte", "lt"):
                        date_lte = val_dt
                except (ValueError, TypeError):
                    errors.append(f"Invalid date format for runDate: '{f.value}'")

            # Status Tracking
            if f.field == "tripStatus" and f.operator == "eq":
                status_values.add(str(f.value).lower())

        # Check date order: start cannot be after end
        if date_gte and date_lte and date_gte > date_lte:
            errors.append(f"Conflicting date range: start date ({date_gte}) is after end date ({date_lte})")

        # Check conflicting status filters
        for excl_pair in MUTUALLY_EXCLUSIVE_STATUSES:
            if excl_pair.issubset(status_values):
                errors.append(f"Conflicting tripStatus filters: cannot be both {' and '.join(excl_pair)}")

        # Check conflicting positive/negative filters
        eq_filters: Dict[str, Any] = {}
        ne_filters: Dict[str, Any] = {}
        for f in plan.filters:
            if f.operator == "eq":
                eq_filters[f.field] = f.value
            elif f.operator == "ne":
                ne_filters[f.field] = f.value
        
        for k, v in eq_filters.items():
            if k in ne_filters and ne_filters[k] == v:
                errors.append(f"Directly conflicting filter on '{k}': both eq and ne to '{v}'")

        is_valid = len(errors) == 0
        return QueryValidationResult(is_valid=is_valid, errors=errors, warnings=warnings)


# ---------------------------------------------------------
# Top-N Combined Execution Helper
# ---------------------------------------------------------

def execute_top_n_combined(
    api_data: List[Dict[str, Any]],
    dimension: str,
    limit: int
) -> Dict[str, Any]:
    """
    Executes dedicated Top-N combined analytics:
    1. Receives grouped records from API.
    2. Groups/extracts trip counts by dimension.
    3. Sorts descending.
    4. Selects top N groups.
    5. Sums the counts of those groups.
    6. Returns both individual group results and combined total.
    """
    if not isinstance(api_data, list):
        return {
            "dimension": dimension,
            "limit": limit,
            "combined_total": 0,
            "groups": [],
            "total_groups_available": 0
        }

    rows: List[Tuple[str, int]] = []
    dim_lower = dimension.lower()

    for item in api_data:
        if not isinstance(item, dict):
            continue

        # Extract dimension value
        dim_val = None
        for k, v in item.items():
            if k.lower() == dim_lower:
                dim_val = v
                break

        if dim_val is None:
            # Fallback for common aliases
            if dim_lower in ("vehicleno", "vehicle"):
                dim_val = item.get("vehicleNo") or item.get("VehicleNo") or item.get("vehicle")
            elif dim_lower in ("route", "routes"):
                dim_val = item.get("Route") or item.get("route")
            elif dim_lower in ("transporter", "transporters"):
                dim_val = item.get("transporter") or item.get("Transporter")
            else:
                for k, v in item.items():
                    if k.lower() not in ("totaltrip", "totaltrips", "count", "trip_count", "shipments", "shipmentno", "_id", "id"):
                        dim_val = v
                        break

        if not dim_val or str(dim_val).strip().lower() in ("", "none", "null", "n/a", "na", "undefined"):
            continue

        cnt_val = (
            item.get("TotalTrip") or item.get("totaltrip") or item.get("count")
            or item.get("trip_count") or item.get("TotalTrips") or item.get("shipments") or 0
        )
        try:
            cnt = int(cnt_val)
        except (ValueError, TypeError):
            cnt = 0

        rows.append((str(dim_val).strip(), cnt))

    # Sort descending by count
    rows.sort(key=lambda x: x[1], reverse=True)

    # Take top N groups
    top_groups = rows[:limit]

    # Calculate combined total
    combined_total = sum(c for _, c in top_groups)

    return {
        "dimension": dimension,
        "limit": limit,
        "combined_total": combined_total,
        "groups": [{"name": name, "count": count} for name, count in top_groups],
        "total_groups_available": len(rows)
    }


# ---------------------------------------------------------
# Query Normalizer
# ---------------------------------------------------------

class QueryNormalizer:
    """
    Transforms intent detection results and extracted entities into
    CanonicalQueryPlan and converts plans to external API payloads.
    """

    def __init__(self):
        self.validator = QueryValidator()

    def normalize(
        self,
        intent: str,
        entities: ExtractedEntities,
        raw_message: str = ""
    ) -> CanonicalQueryPlan:
        """
        Normalizes natural-language intent and extracted entities into CanonicalQueryPlan.
        """
        msg_l = raw_message.lower()

        # Determine operation
        is_combined = (intent == "top_n_combined") or entities.is_top_n_combined
        if is_combined:
            operation = "top_n_combined"
        elif intent == "top_n_grouped" or (entities.top_n and entities.group_dimension):
            operation = "top_n_grouped"
        elif intent in ("trip_report", "single_trip_lookup"):
            operation = "find"
        elif intent in ("comparison", "grouped_summary"):
            operation = "summary"
        else:
            operation = "count"

        # Construct filters
        filters: List[QueryFilter] = []

        # Standard tenant filter
        filters.append(QueryFilter(field="groupId", operator="eq", value="0041"))

        # Status filter
        if entities.trip_status:
            status_map = {
                "Running": "running",
                "Closed": "InActive",
                "Cancelled": "cancelled",
                "Valid": "valid",
            }
            filters.append(QueryFilter(
                field="tripStatus",
                operator="eq",
                value=status_map.get(entities.trip_status, "valid")
            ))
        else:
            filters.append(QueryFilter(field="tripStatus", operator="eq", value="valid"))

        # Date filters
        if entities.start_date:
            filters.append(QueryFilter(field="runDate", operator="gte", value=entities.start_date))
        if entities.end_date:
            filters.append(QueryFilter(field="runDate", operator="lte", value=entities.end_date))

        # Identifier filters
        if entities.shipment_numbers:
            if len(entities.shipment_numbers) == 1:
                filters.append(QueryFilter(field="shipmentNo", operator="eq", value=entities.shipment_numbers[0]))
            else:
                filters.append(QueryFilter(field="shipmentNo", operator="in", value=entities.shipment_numbers))

        if entities.vehicle_numbers:
            if len(entities.vehicle_numbers) == 1:
                filters.append(QueryFilter(field="vehicleNo", operator="eq", value=entities.vehicle_numbers[0]))
            else:
                filters.append(QueryFilter(field="vehicleNo", operator="in", value=entities.vehicle_numbers))

        if entities.route_codes:
            if len(entities.route_codes) == 1:
                filters.append(QueryFilter(field="Route", operator="eq", value=entities.route_codes[0]))
            else:
                filters.append(QueryFilter(field="Route", operator="in", value=entities.route_codes))

        # Dimension filters (when not the grouping dimension)
        if entities.transporters and operation not in ("top_n_grouped", "top_n_combined"):
            if len(entities.transporters) == 1:
                filters.append(QueryFilter(field="transporter", operator="eq", value=entities.transporters[0]))
            else:
                filters.append(QueryFilter(field="transporter", operator="in", value=entities.transporters))

        if entities.states and operation not in ("top_n_grouped", "top_n_combined"):
            if len(entities.states) == 1:
                filters.append(QueryFilter(field="state", operator="eq", value=entities.states[0]))
            else:
                filters.append(QueryFilter(field="state", operator="in", value=entities.states))

        if entities.regions and operation not in ("top_n_grouped", "top_n_combined"):
            if len(entities.regions) == 1:
                filters.append(QueryFilter(field="region", operator="eq", value=entities.regions[0]))
            else:
                filters.append(QueryFilter(field="region", operator="in", value=entities.regions))

        if entities.branches and operation not in ("top_n_grouped", "top_n_combined"):
            if len(entities.branches) == 1:
                filters.append(QueryFilter(field="branch", operator="eq", value=entities.branches[0]))
            else:
                filters.append(QueryFilter(field="branch", operator="in", value=entities.branches))

        if entities.areas and operation not in ("top_n_grouped", "top_n_combined"):
            if len(entities.areas) == 1:
                filters.append(QueryFilter(field="area", operator="eq", value=entities.areas[0]))
            else:
                filters.append(QueryFilter(field="area", operator="in", value=entities.areas))

        # Device Vendor & Analytics filters
        if entities.device_vendors:
            vendor = entities.device_vendors[0]
            filters.append(QueryFilter(field="vendorgps", operator="eq", value=vendor))

        if entities.device_analytics:
            for df in entities.device_analytics.get("device_filters", []):
                if isinstance(df, dict) and df.get("field"):
                    filters.append(QueryFilter(
                        field=df["field"],
                        operator=df.get("operator", "eq"),
                        value=df.get("value")
                    ))

        # Master Data filters
        if entities.vehicle_master:
            filters.append(QueryFilter(
                field="vehicleNo",
                operator="exists" if entities.vehicle_master == "inside" else "not_exists",
                value=True
            ))

        if entities.route_master:
            filters.append(QueryFilter(
                field="Route",
                operator="exists" if entities.route_master == "inside" else "not_exists",
                value=True
            ))

        # Grouping & Metrics
        grouping_dimensions: List[str] = []
        metrics: List[QueryMetric] = []
        sorting: List[QuerySort] = []
        limit: Optional[int] = entities.top_n
        post_agg: Optional[PostAggregation] = None

        if operation in ("top_n_grouped", "top_n_combined"):
            dim = entities.group_dimension or "branch"
            grouping_dimensions.append(dim)
            metrics.append(QueryMetric(field="shipmentNo", function="count", alias="TotalTrip"))
            sorting.append(QuerySort(field="TotalTrip", order="desc"))
            effective_limit = limit or 5

            if operation == "top_n_combined":
                post_agg = PostAggregation(
                    operation="top_n_sum",
                    parameters={
                        "limit": effective_limit,
                        "dimension": dim,
                        "sum_field": "TotalTrip",
                        "combined_alias": "combined_total"
                    }
                )
        elif operation == "summary":
            dim = entities.group_dimension or "region"
            grouping_dimensions.append(dim)
            metrics.append(QueryMetric(field="shipmentNo", function="count", alias="TotalTrip"))
            sorting.append(QuerySort(field="TotalTrip", order="desc"))
        else:
            # Standard count or find
            metrics.append(QueryMetric(field="shipmentNo", function="count", alias="TotalTrip"))

        metadata: Dict[str, Any] = {"raw_message": raw_message}
        if entities.device_analytics and entities.device_analytics.get("analytics_type"):
            metadata["analytics"] = [{"type": entities.device_analytics["analytics_type"]}]

        plan = CanonicalQueryPlan(
            intent=intent,
            operation=operation,
            entity="trip",
            grouping_dimensions=grouping_dimensions,
            metrics=metrics,
            filters=filters,
            sorting=sorting,
            limit=limit,
            post_aggregation=post_agg,
            metadata=metadata
        )

        return plan

    def to_api_payload(self, plan: CanonicalQueryPlan) -> Dict[str, Any]:
        """
        Converts CanonicalQueryPlan into an internal API payload dict
        compatible with TripTool and external TRIP_API_URL.
        Applies deterministic sorting, deduplication, filter sanitization,
        and computes a canonical plan fingerprint (Pillar 4).
        """
        api_operation = "find" if plan.operation == "find" else "count"

        # 1. Sanitize filters: remove conflicting raw device filters if analytics is negative
        raw_filters = [f.to_dict() for f in plan.filters]
        analytics_list = plan.metadata.get("analytics") or []
        analytics_types = {str(a.get("type", "")).lower() for a in analytics_list if isinstance(a, dict)}

        sanitized_filters: List[Dict[str, Any]] = []
        for flt in raw_filters:
            f_field = flt.get("field")
            if "fixedlockna" in analytics_types and f_field == "FixedELock":
                continue
            if "portablelockna" in analytics_types and f_field == "PortableELock":
                continue
            if "gpsna" in analytics_types and f_field in ("GPS", "FixedGPS"):
                continue
            if "withoutanygps" in analytics_types and f_field in ("GPS", "FixedGPS", "FixedELock", "PortableELock"):
                continue
            sanitized_filters.append(flt)

        # 2. Deterministic Filter Sorting (Pillar 4)
        def _filter_sort_key(flt: Dict[str, Any]) -> Tuple[int, str, str]:
            field_name = str(flt.get("field", ""))
            op = str(flt.get("operator", ""))
            if field_name == "groupId":
                return (0, field_name, op)
            if field_name == "tripStatus":
                return (1, field_name, op)
            if field_name == "runDate":
                return (2 if op == "gte" else 3, field_name, op)
            return (10, field_name, op)

        sanitized_filters.sort(key=_filter_sort_key)

        payload: Dict[str, Any] = {
            "entity": plan.entity,
            "operation": api_operation,
            "filters": sanitized_filters,
        }

        if analytics_list:
            payload["analytics"] = analytics_list

        if plan.grouping_dimensions:
            payload["groupBy"] = sorted(plan.grouping_dimensions)

        if plan.metrics:
            payload["metrics"] = [m.to_dict() for m in plan.metrics]

        if plan.sorting:
            payload["sort"] = [s.to_dict() for s in plan.sorting]

        if plan.operation == "find":
            payload["select"] = []
            if plan.limit:
                payload["limit"] = plan.limit
        else:
            payload["select"] = []

        # Store plan metadata for downstream execution if post_aggregation exists
        if plan.post_aggregation:
            payload["_post_aggregation"] = plan.post_aggregation.to_dict()

        # 3. Canonical Plan Fingerprinting (Pillar 4)
        fingerprint_data = {
            "entity": payload.get("entity"),
            "operation": payload.get("operation"),
            "filters": payload.get("filters"),
            "analytics": payload.get("analytics"),
            "groupBy": payload.get("groupBy"),
            "metrics": payload.get("metrics"),
            "sort": payload.get("sort"),
            "limit": payload.get("limit")
        }
        raw_json = json.dumps(fingerprint_data, sort_keys=True)
        fingerprint = hashlib.sha256(raw_json.encode("utf-8")).hexdigest()[:16]
        payload["_plan_fingerprint"] = fingerprint

        return payload


# Singleton
_GLOBAL_QUERY_NORMALIZER: Optional[QueryNormalizer] = None

def get_query_normalizer() -> QueryNormalizer:
    global _GLOBAL_QUERY_NORMALIZER
    if _GLOBAL_QUERY_NORMALIZER is None:
        _GLOBAL_QUERY_NORMALIZER = QueryNormalizer()
    return _GLOBAL_QUERY_NORMALIZER

import os
import re
import json
import uuid
from datetime import datetime
from typing import List, Dict, Any, Optional
import openpyxl
from openpyxl.cell.cell import Cell
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from app.utils.logger import logger
from app.utils.trip_fields import format_column_header, infer_display_columns, resolve_record_field_value

EXPORTS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "exports"))
os.makedirs(EXPORTS_DIR, exist_ok=True)

def _clean_cell_value(val: Any) -> Any:
    if val is None:
        return ""
    if isinstance(val, dict):
        if "$oid" in val:
            return val["$oid"]
        if "$date" in val:
            return val["$date"]
        return json.dumps(val)
    if isinstance(val, (list, tuple)):
        return json.dumps(val)
    return val

def _format_header_label(key: str) -> str:
    return format_column_header(key)

def generate_trips_excel(
    records: List[Dict[str, Any]],
    filename_prefix: str = "trips_export",
    selected_fields: Optional[List[str]] = None,
) -> str:
    """
    Generates a professionally styled Excel file (.xlsx) from a list of records.
    Returns the generated filename.
    """
    if not records or not isinstance(records, list):
        raise ValueError("No records available to export to Excel.")

    all_keys = infer_display_columns(records, selected_fields=selected_fields)

    wb = openpyxl.Workbook()
    ws = wb.active or wb.create_sheet("Trips Report")
    ws.title = "Trips Report"

    # Header styling
    header_fill = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    header_alignment = Alignment(horizontal="center", vertical="center", wrap_text=False)
    
    thin_border = Border(
        left=Side(style="thin", color="D9D9D9"),
        right=Side(style="thin", color="D9D9D9"),
        top=Side(style="thin", color="D9D9D9"),
        bottom=Side(style="thin", color="D9D9D9")
    )

    zebra_fill = PatternFill(start_color="F2F5F9", end_color="F2F5F9", fill_type="solid")

    # Write headers
    for col_num, key in enumerate(all_keys, 1):
        cell = ws.cell(row=1, column=col_num)
        if isinstance(cell, Cell):
            cell.value = _format_header_label(key)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = header_alignment
        cell.border = thin_border

    # Write data rows
    for row_num, record in enumerate(records, 2):
        is_even = (row_num % 2 == 0)
        for col_num, key in enumerate(all_keys, 1):
            cell = ws.cell(row=row_num, column=col_num)
            if isinstance(record, dict):
                val = resolve_record_field_value(record, key) if selected_fields else record.get(key, "")
            else:
                val = ""
            if isinstance(cell, Cell):
                cell.value = _clean_cell_value(val)
            cell.border = thin_border
            cell.font = Font(name="Calibri", size=10)
            if not is_even:
                cell.fill = zebra_fill

    # Enable auto filter
    ws.auto_filter.ref = ws.dimensions

    # Adjust column widths nicely
    for col in ws.columns:
        col_idx = col[0].column
        if col_idx is None:
            continue
        max_len = 0
        col_letter = get_column_letter(col_idx)
        for cell in col:
            val_str = str(cell.value or "") if isinstance(cell, Cell) else ""
            if len(val_str) > max_len:
                max_len = len(val_str)
        # Add buffer and set max width
        adjusted_width = min(max(max_len + 4, 12), 45)
        ws.column_dimensions[col_letter].width = adjusted_width

    # Generate filename
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    unique_suffix = uuid.uuid4().hex[:6]
    filename = f"{filename_prefix}_{timestamp}_{unique_suffix}.xlsx"
    filepath = os.path.join(EXPORTS_DIR, filename)

    wb.save(filepath)
    logger.info(f"Generated Excel file: {filepath} ({len(records)} rows)")
    return filename

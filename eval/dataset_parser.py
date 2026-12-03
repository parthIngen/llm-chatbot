"""Parser for the ground-truth questions_with_payloads.txt dataset."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional


SEPARATOR = "=" * 80


@dataclass(frozen=True)
class OriginalTestCase:
    """One ground-truth question and its expected external API payload."""

    test_id: str
    item_number: int
    original_question: str
    source: str
    expected_payload: Optional[Dict[str, Any]]
    note: Optional[str] = None

    @property
    def is_non_api(self) -> bool:
        return self.source == "non_api"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "test_id": self.test_id,
            "item_number": self.item_number,
            "original_question": self.original_question,
            "source": self.source,
            "note": self.note,
            "expected_payload": self.expected_payload,
        }


def parse_ground_truth_dataset(path: Path) -> List[OriginalTestCase]:
    """Reads questions_with_payloads.txt without modifying it."""
    text = path.read_text(encoding="utf-8")
    blocks = [b.strip() for b in text.split(SEPARATOR) if b.strip()]

    # Skip header block (starts with "External API Endpoint:")
    case_blocks = [b for b in blocks if re.match(r"^\d+\.\s+Question:", b)]
    cases: List[OriginalTestCase] = []

    for block in case_blocks:
        lines = block.splitlines()
        q_match = re.match(r"^(\d+)\.\s+Question:\s*(.+)$", lines[0])
        if not q_match:
            raise ValueError(f"Malformed question header: {lines[0]!r}")

        item_num = int(q_match.group(1))
        question = q_match.group(2).strip()
        test_id = f"TRIP_{item_num:03d}"

        source = "unknown"
        note: Optional[str] = None
        payload_idx: Optional[int] = None

        for idx, line in enumerate(lines[1:], start=1):
            if line.startswith("Source:"):
                source = line.split("Source:", 1)[1].strip()
            elif line.startswith("Note:"):
                note = line.split("Note:", 1)[1].strip()
            elif line.startswith("Payload:"):
                payload_idx = idx
                break

        if payload_idx is None:
            raise ValueError(f"Missing Payload section in {test_id}")

        payload_first = lines[payload_idx].split("Payload:", 1)[1].strip()
        if payload_first == "null":
            expected_payload = None
        else:
            payload_str = "\n".join(
                ([payload_first] if payload_first else []) + lines[payload_idx + 1 :]
            ).strip()
            expected_payload = json.loads(payload_str)

        cases.append(
            OriginalTestCase(
                test_id=test_id,
                item_number=item_num,
                original_question=question,
                source=source,
                expected_payload=expected_payload,
                note=note,
            )
        )

    return cases

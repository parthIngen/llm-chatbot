"""
AI Paraphrase Augmentation Utility (Pillar 1).

Allows offline inspection, addition, and generation of diverse query variations
to stress-test or train the local Sentence Transformer embedding model.
"""

import os
import json
import logging
from typing import Dict, List

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("augment_intent_examples")

DATA_FILE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "intent_examples.json")

def load_examples() -> Dict[str, List[str]]:
    if os.path.isfile(DATA_FILE):
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}

def save_examples(data: Dict[str, List[str]]) -> None:
    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    logger.info(f"Saved {sum(len(v) for v in data.values())} examples across {len(data)} intents to {DATA_FILE}")

def add_paraphrases(intent: str, variations: List[str]) -> None:
    data = load_examples()
    existing = set(data.get(intent, []))
    added = 0
    for v in variations:
        v_clean = v.strip()
        if v_clean and v_clean not in existing:
            data.setdefault(intent, []).append(v_clean)
            existing.add(v_clean)
            added += 1
    save_examples(data)
    logger.info(f"Added {added} new variations to intent '{intent}'")

if __name__ == "__main__":
    examples = load_examples()
    total = sum(len(v) for v in examples.values())
    print(f"Loaded {total} intent examples across {len(examples)} intents from {DATA_FILE}.")
    for k, v in sorted(examples.items()):
        print(f"  - {k}: {len(v)} examples")

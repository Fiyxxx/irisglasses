"""
seed.py — reset knowledge_graph.json to clean demo state.
Run: python3 seed.py
"""

import json
from pathlib import Path

KG_PATH = Path(__file__).parent / "knowledge_graph.json"

SEED_DATA = {"people": {}}

if __name__ == "__main__":
    with open(KG_PATH, "w") as f:
        json.dump(SEED_DATA, f, indent=2)
    print(f"Seeded {KG_PATH}")

"""Bounded imports and a reproducible, generated catalog for demos and tests."""

import json
import random
from pathlib import Path

from .engine import DOC_MAX, Product

CATEGORIES = {
    "audio": ["headphones", "speaker", "soundbar", "microphone"],
    "office": ["keyboard", "mouse", "stand", "chair"],
    "travel": ["backpack", "bottle", "pouch", "adapter"],
    "lighting": ["lamp", "lantern", "strip", "flashlight"],
    "cables": ["cable", "charger", "hub", "dock"],
    "outdoors": ["tent", "stove", "mat", "hammock"],
    "photography": ["tripod", "lens", "filter", "mount"],
    "kitchen": ["scale", "kettle", "grinder", "thermometer"],
}
FEATURES = (
    "compact",
    "wireless",
    "rechargeable",
    "travel",
    "waterproof",
    "lightweight",
    "adjustable",
    "foldable",
)
BRANDS = (
    "Vale",
    "Flux",
    "North",
    "Arc",
    "Vela",
    "Pine",
    "Moss",
    "Orbit",
    "Rift",
    "Luma",
    "Cove",
    "Dune",
)


def synthetic(count, seed=37):
    if not 1 <= count <= DOC_MAX:
        raise ValueError(f"Catalog size must be 1 to {DOC_MAX:,}.")
    rng = random.Random(seed)
    for n in range(count):
        category = rng.choice(tuple(CATEGORIES))
        kind = rng.choice(CATEGORIES[category])
        prefix = rng.choice(BRANDS)
        a, b, c = rng.sample(FEATURES, 3)
        yield Product(
            f"sku-{n:06d}",
            f"{prefix} {a} {kind} MK{n:06d}",
            category,
            f"{a.capitalize()} {kind} with {b} design and {c} finish. Model series{n % 937:03d}.",
        )


def read_rows(path):
    with Path(path).open("rb") as f:
        for n in range(1, DOC_MAX + 2):
            raw = f.readline(16_385)
            if not raw:
                return
            if n > DOC_MAX or len(raw) > 16_384:
                raise ValueError("JSONL exceeds its line-count or line-size limit.")
            try:
                yield json.loads(raw)
            except (ValueError, UnicodeError) as exc:
                raise ValueError(f"Invalid JSON on line {n}.") from exc

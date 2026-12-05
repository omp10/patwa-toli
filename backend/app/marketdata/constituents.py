from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

PATH = Path(__file__).with_name("nifty50.yaml")


@dataclass(frozen=True)
class Constituent:
    symbol: str
    weight: float | None


@lru_cache
def load_constituents(path: Path = PATH) -> tuple[Constituent, ...]:
    doc = yaml.safe_load(path.read_text())
    return tuple(Constituent(c["symbol"], c.get("weight")) for c in doc["constituents"])

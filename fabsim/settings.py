"""The switches and dials for a run."""
import json
import math
from dataclasses import asdict, dataclass, field, fields

MAX_DAYS = 365
QUARTER_DAYS = 91
MAX_STARTS_PER_DAY = 200
# made-up products: units in a lot of 25 wafers, price of a unit, units the market wants per quarter, usual layers
PRODUCTS = {
    "Bluebird": {"units_per_lot": 2500, "price": 5, "demand": 3_600_000, "layers": 5},
    "Marigold": {"units_per_lot": 1500, "price": 12, "demand": 1_500_000, "layers": 7},
    "Thistle": {"units_per_lot": 1000, "price": 60, "demand": 360_000, "layers": 20},
}
# tools that can work on different lots at the same time, by tool group: a made-up big factory. Counts follow
# the work each group gets. Exposure is the tightest, as if it were the most expensive tool to buy.
TOOLS = {"Cleaning": 15, "Deposition": 14, "Measuring": 11, "Coating": 7, "Exposure": 10, "Etching": 11, "Testing": 4}
# preventive maintenance (PM): the same made-up schedule for every tool
PM_EVERY_DAYS = 14
PM_HOURS = 1
MAX_TOOLS = 40                  # in one group
MAX_LAYERS = 20                 # in one product
# the first version of the factory: few tools, and simple products
SMALL_FACTORY = {
    "demand": {"Bluebird": 1_000_000, "Marigold": 420_000, "Thistle": 100_000},
    "tools": {"Cleaning": 2, "Deposition": 2, "Measuring": 2, "Coating": 1, "Exposure": 1, "Etching": 2, "Testing": 1},
    "layers": {"Bluebird": 2, "Marigold": 3, "Thistle": 4},
    "day_people": 5, "night_people": 3}
LIMITS = {"days": (1, MAX_DAYS), "seed": (0, 999999), "extra_starts_percent": (0, 50),
          "day_people": (1, 100), "night_people": (1, 100)}
TIMER_URGENT_MIN = 60           # a lot goes to the front of the line when its timer has this long left
BREAKDOWNS = {"off": 0, "normal": 1, "double": 2}


@dataclass
class Settings:
    days: float | None = None       # None: a fixed number of lots, run until all are done
    seed: int = 42
    demand: dict = field(default_factory=lambda: {k: p["demand"] for k, p in PRODUCTS.items()})  # units per quarter
    tools: dict = field(default_factory=dict)  # tools in each group; any group left out gets the number in TOOLS
    layers: dict = field(default_factory=dict)  # layers in each product; any product left out gets its usual number
    extra_starts_percent: float = 4  # extra lots to cover scrap
    priority_product: str = ""      # goes ahead of the others, after hot lots
    people_needed: bool = True      # shifts, breaks, and a person to start each lot
    day_people: int = 40
    night_people: int = 25
    breakdowns: str = "normal"
    maintenance: bool = True        # preventive maintenance on every tool
    failed_checks: bool = True      # holds, rework and scrap
    queue_limits: bool = True       # timers: repeat the step before after waiting too long
    timers_first: bool = True       # lots whose timer is about to run out go ahead of hot lots
    hot_lots: bool = True

    def __post_init__(self):
        for name, (low, high) in LIMITS.items():
            value = getattr(self, name)
            if name == "days" and value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
                raise ValueError(f"{name} must be a number from {low} to {high}")
            if name in ("seed", "day_people", "night_people") and value != int(value):
                raise ValueError(f"{name} must be a whole number")
        for name in ("people_needed", "maintenance", "failed_checks", "queue_limits", "timers_first", "hot_lots"):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"{name} must be on or off")
        if not isinstance(self.demand, dict) or set(self.demand) != set(PRODUCTS):
            raise ValueError(f"demand needs a number for each of {', '.join(PRODUCTS)}")
        for name, units in self.demand.items():
            if isinstance(units, bool) or not isinstance(units, (int, float)) or not 0 <= units <= 100_000_000:
                raise ValueError(f"demand for {name} must be a number of units, 0 or more")
        if not isinstance(self.tools, dict) or set(self.tools) - set(TOOLS):
            raise ValueError(f"tools needs a number for any of {', '.join(TOOLS)}")
        self.tools = TOOLS | self.tools
        for name, count in self.tools.items():
            if isinstance(count, bool) or not isinstance(count, (int, float)) or count != int(count) or not 1 <= count <= MAX_TOOLS:
                raise ValueError(f"{name} tools must be a whole number from 1 to {MAX_TOOLS}")
        self.tools = {name: int(count) for name, count in self.tools.items()}
        if not isinstance(self.layers, dict) or set(self.layers) - set(PRODUCTS):
            raise ValueError(f"layers needs a number for any of {', '.join(PRODUCTS)}")
        self.layers = {name: p["layers"] for name, p in PRODUCTS.items()} | self.layers
        for name, count in self.layers.items():
            if isinstance(count, bool) or not isinstance(count, (int, float)) or not 1 <= count <= MAX_LAYERS or count != int(count):
                raise ValueError(f"{name} layers must be a whole number from 1 to {MAX_LAYERS}")
        self.layers = {name: int(count) for name, count in self.layers.items()}
        if self.priority_product not in ("", *PRODUCTS):
            raise ValueError("priority_product must be one of the products, or empty")
        if not 0 < self.starts_per_day <= MAX_STARTS_PER_DAY:
            raise ValueError(f"This demand needs {self.starts_per_day:.1f} lots a day. It must be above 0 and at most {MAX_STARTS_PER_DAY}.")
        if self.breakdowns not in BREAKDOWNS:
            raise ValueError("breakdowns must be off, normal or double")

    def starts_per_quarter(self, product):
        """Lots to start each quarter to meet demand, with extra to cover scrap."""
        lots = self.demand[product] / PRODUCTS[product]["units_per_lot"]
        return math.ceil(round(lots * (1 + self.extra_starts_percent / 100), 6))

    @property
    def starts_per_day(self):
        return sum(map(self.starts_per_quarter, PRODUCTS)) / QUARTER_DAYS

    @classmethod
    def from_dict(cls, data):
        unknown = set(data) - {f.name for f in fields(cls)}
        if unknown:
            raise ValueError(f"Unknown setting: {', '.join(sorted(unknown))}")
        return cls(**data)

    def rows(self):
        return [(k, json.dumps(v)) for k, v in asdict(self).items()]

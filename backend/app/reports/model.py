"""A report is a title, a summary and tables; every export format renders this same structure."""
from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass
class Table:
    title: str
    columns: list[str]
    rows: list[list]
    note: str | None = None


@dataclass
class Report:
    key: str
    title: str
    period: str
    filters: dict = field(default_factory=dict)
    summary: list[tuple[str, object]] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    generated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_dict(self) -> dict:
        return {"key": self.key, "title": self.title, "period": self.period, "filters": self.filters,
                "generated_at": self.generated_at.isoformat(),
                "summary": [{"label": k, "value": v} for k, v in self.summary], "notes": self.notes,
                "tables": [{"title": t.title, "columns": t.columns, "rows": t.rows, "note": t.note}
                           for t in self.tables]}

"""Official topic choices published in the 2026 INFORMS itinerary."""

from pathlib import Path

from lxml import html

from .snapshot import ROOT


TOPIC_FILTER = ROOT / "data/raw/mirasmart/informs_2026_topic_filter.html"
TOPIC_CONTROL = "ctl00_BodyContent_ViewEventsAAG1_cboTrackFilter"
MAX_SUPPORTING_TOPICS = 3


def read_topic_filter(path: Path) -> dict[int, str]:
    page = html.parse(str(path), parser=html.HTMLParser(encoding="utf-8"))
    (control,) = page.xpath("//select[@id=$control]", control=TOPIC_CONTROL)
    return {int(option.get("value")): option.text_content().strip()
            for option in control.xpath("./option") if option.get("value", "").isdecimal()}


def topic_key(label: str) -> str:
    return " ".join(label.split()).casefold()


PROGRAM_TOPICS = tuple(read_topic_filter(TOPIC_FILTER).values())
_BY_LABEL = {topic_key(label): label for label in PROGRAM_TOPICS}


def canonical_program_topic(label: str | None) -> str | None:
    """Match prior labels by case and spacing while preserving official wording and punctuation."""
    return _BY_LABEL.get(topic_key(label)) if label else None

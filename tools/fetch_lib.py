"""Pure helpers shared by the fetch tools.

Nothing here touches the network or the filesystem, so all of it is covered by
offline tests.  The thin network wrappers live in ``fetch_docs.py`` and
``fetch_holdings.py``.
"""

import hashlib
import json
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Final
from urllib.parse import urlencode, urlsplit

#: The methodology corpus: FTSE Russell ground rules and policy documents,
#: plus the MSCI 10/40 methodology used as an independent capping reference.
DOCUMENT_URLS: Final[tuple[str, ...]] = (
    "https://www.lseg.com/content/dam/ftse-russell/en_us/documents/ground-rules/russell-us-indexes-construction-and-methodology.pdf",
    "https://www.lseg.com/content/dam/ftse-russell/en_us/documents/ground-rules/ftse-uk-index-series-ground-rules.pdf",
    "https://www.lseg.com/content/dam/ftse-russell/en_us/documents/ground-rules/ftse-global-equity-index-series-ground-rules.pdf",
    "https://www.lseg.com/content/dam/ftse-russell/en_us/documents/ground-rules/icb-ground-rules.pdf",
    "https://www.lseg.com/content/dam/ftse-russell/en_us/documents/ground-rules/ftse-nareit-us-real-estate-capped-index-series-ground-rules.pdf",
    "https://www.lseg.com/content/dam/ftse-russell/en_us/documents/policy-documents/capping-methodology-guide.pdf",
    "https://www.lseg.com/content/dam/ftse-russell/en_us/documents/policy-documents/corporate-actions-and-events-guide.pdf",
    "https://www.lseg.com/content/dam/ftse-russell/en_us/documents/policy-documents/ftse-faq-document-russell-us-equity-2026.pdf",
    "https://www.msci.com/eqb/methodology/meth_docs/MSCI_10_40_Indexes_Methodology_Aug2021.pdf",
)

#: Every PDF starts with this signature.
PDF_MAGIC: Final = b"%PDF-"

#: Size of the LSEG "page not found" HTML page, which is served with a 200
#: status in place of a moved PDF.  Recognising it turns a silent corrupt
#: download into a clear "the URL moved" error.
LSEG_NOT_FOUND_BYTES: Final = 54_872


class FetchError(Exception):
    """Base class for fetch-tool failures."""


class NotAPdfError(FetchError):
    """A response that should have been a PDF was not one."""


class ManifestFormatError(FetchError, ValueError):
    """Existing manifest text is not a manifest this tool wrote.

    A ``ValueError`` as well, because it reports bad *data* rather than a
    programming error, and callers reading a manifest off disk treat it as one
    more unusable-input case.
    """


def filename_for_url(url: str) -> str:
    """Return the filename a URL should be saved under.

    Raises:
        ValueError: the URL path has no final segment to use as a filename.
    """
    name = urlsplit(url).path.rsplit("/", 1)[-1]
    if not name:
        raise ValueError(f"no filename in URL: {url}")
    return name


def validate_pdf_bytes(url: str, data: bytes) -> None:
    """Check that a downloaded response really is a PDF.

    Raises:
        NotAPdfError: the response does not start with ``%PDF-``.  The message
            names the byte count, and calls out the LSEG "not found" page when
            the size matches it exactly.
    """
    if data.startswith(PDF_MAGIC):
        return

    detail = (
        f"{url}: response is not a PDF (expected {PDF_MAGIC!r}, "
        f"got {data[: len(PDF_MAGIC)]!r}); {len(data):,} bytes returned"
    )
    if len(data) == LSEG_NOT_FOUND_BYTES:
        detail += (
            " — that is exactly the size of the LSEG 'page not found' HTML "
            "page, so the document has probably moved"
        )
    raise NotAPdfError(detail)


def sha256_hex(data: bytes) -> str:
    """Return the hex SHA-256 digest of ``data``."""
    return hashlib.sha256(data).hexdigest()


_MONTHS: Final = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)

# "v5.2", "V 5.2", "Version 4.1" — a leading word boundary keeps the "v" from
# matching inside words such as "Overview".
_VERSION_RE: Final = re.compile(
    r"\bv(?:ersion)?\s*\.?\s*(\d+(?:\.\d+)*)\b", re.IGNORECASE
)
_MONTH_YEAR_RE: Final = re.compile(
    rf"\b({'|'.join(_MONTHS)})\s+(\d{{4}})\b", re.IGNORECASE
)


def extract_version_string(text: str) -> str | None:
    """Extract a version/date string such as ``"v5.2, June 2026"`` from text.

    Publishers are inconsistent — FTSE Russell cover pages carry a version and
    a month, MSCI carries only a month — so this is deliberately tolerant and
    reports whichever parts it finds:

    * version and date -> ``"v5.2, June 2026"``
    * version only -> ``"v5.2"``
    * date only -> ``"August 2021"``
    * neither -> ``None``
    """
    version_match = _VERSION_RE.search(text)
    date_match = _MONTH_YEAR_RE.search(text)

    parts: list[str] = []
    if version_match is not None:
        parts.append(f"v{version_match.group(1)}")
    if date_match is not None:
        parts.append(f"{date_match.group(1).capitalize()} {date_match.group(2)}")

    return ", ".join(parts) if parts else None


@dataclass(frozen=True)
class ManifestEntry:
    """One row of ``corpus/manifest.json``: what was fetched, and from where."""

    url: str
    filename: str
    sha256: str
    size_bytes: int
    version: str | None
    fetched_at: str

    def to_dict(self) -> dict[str, object]:
        """Return the entry in its published JSON shape."""
        return {
            "url": self.url,
            "filename": self.filename,
            "sha256": self.sha256,
            "bytes": self.size_bytes,
            "version": self.version,
            "fetched_at": self.fetched_at,
        }


def build_manifest_entry(
    url: str,
    data: bytes,
    version: str | None,
    fetched_at: datetime | None = None,
) -> ManifestEntry:
    """Describe a downloaded document for the manifest.

    Args:
        url: where the document was fetched from.
        data: the downloaded bytes, hashed and measured here.
        version: the version string extracted from page 1, or ``None``.
        fetched_at: when it was fetched; defaults to the current UTC time.

    Raises:
        ValueError: ``fetched_at`` is timezone-naive, which would make the
            manifest ambiguous about what time it records.
    """
    if fetched_at is None:
        fetched_at = datetime.now(UTC)
    elif fetched_at.tzinfo is None:
        raise ValueError(f"fetched_at must be timezone-aware, got {fetched_at!r}")

    return ManifestEntry(
        url=url,
        filename=filename_for_url(url),
        sha256=sha256_hex(data),
        size_bytes=len(data),
        version=version,
        fetched_at=fetched_at.isoformat(),
    )


def manifest_json(entries: Sequence[ManifestEntry]) -> str:
    """Render manifest entries as the text of ``corpus/manifest.json``."""
    document = {"documents": [entry.to_dict() for entry in entries]}
    return json.dumps(document, indent=2) + "\n"


#: The corpus filenames, in the order the documents are listed above.  Used as
#: the canonical ordering for a merged manifest.
CORPUS_FILENAMES: Final[tuple[str, ...]] = tuple(
    filename_for_url(url) for url in DOCUMENT_URLS
)


def parse_manifest_entries(text: str) -> list[ManifestEntry]:
    """Read manifest text back into entries.

    Raises:
        ValueError: the text is not a manifest this tool wrote.
    """
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as error:
        raise ManifestFormatError(f"manifest is not valid JSON: {error}") from error

    if not isinstance(payload, dict) or not isinstance(payload.get("documents"), list):
        raise ManifestFormatError(
            "manifest must be an object with a 'documents' list"
        )

    entries: list[ManifestEntry] = []
    for item in payload["documents"]:
        if not isinstance(item, dict):
            raise ManifestFormatError(
                f"manifest document must be an object, got {item!r}"
            )
        try:
            version = item["version"]
            entries.append(
                ManifestEntry(
                    url=str(item["url"]),
                    filename=str(item["filename"]),
                    sha256=str(item["sha256"]),
                    size_bytes=int(item["bytes"]),
                    version=None if version is None else str(version),
                    fetched_at=str(item["fetched_at"]),
                )
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ManifestFormatError(
                f"manifest document is malformed: {error}"
            ) from error
    return entries


def merge_manifest_entries(
    previous: Sequence[ManifestEntry],
    current: Sequence[ManifestEntry],
    on_disk: Collection[str],
    order: Sequence[str] = CORPUS_FILENAMES,
) -> list[ManifestEntry]:
    """Describe every document on disk, preferring this run's entries.

    A run that fetches only some documents must not publish a manifest that
    describes only those: the rest are still sitting in the corpus directory.
    So entries carry over from the previous manifest for any file still on
    disk, this run's entries win where both exist, and entries whose file has
    gone are dropped.  Ordering follows ``order`` (the corpus order), with any
    filename not in it appended alphabetically.
    """
    by_filename = {entry.filename: entry for entry in previous}
    by_filename.update({entry.filename: entry for entry in current})
    kept = {
        filename: entry
        for filename, entry in by_filename.items()
        if filename in on_disk
    }

    ordered = [kept[filename] for filename in order if filename in kept]
    extras = sorted(set(kept) - set(order))
    return ordered + [kept[filename] for filename in extras]


#: iShares funds used for reconciliation, mapped to their portfolio ids.
FUNDS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "REZ": "239545",  # iShares Residential and Multisector Real Estate
        "REM": "239543",  # iShares Mortgage Real Estate
        "USRT": "239544",  # iShares Core U.S. REIT
    }
)

#: Reconciliation dates: the first trading day after each quarterly review's
#: effective third Friday, when the capped weights are freshly applied.  These
#: show the *result* of a capping run.
FIXTURE_DATES: Final[tuple[str, ...]] = ("20251222", "20260323", "20260622")

#: The dates the capping factors are computed on, paired one-to-one with
#: ``FIXTURE_DATES``.  Appendix C of the FTSE Nareit ground rules: "Prices from
#: the close of business on the first Friday in March, June, September and
#: December will be used."  These show the capping run's *input*, which is what
#: makes the factor values reproducible rather than merely the capped set.
COMPUTATION_DATES: Final[tuple[str, ...]] = ("20251205", "20260306", "20260605")

#: Every (fund, date) pair ``--fixtures`` downloads.  One list rather than two
#: flags: a reconciliation holding an effective-date file without its
#: first-Friday partner can check which companies were capped but not by how
#: much, so the pair is the unit worth fetching.
FIXTURE_REQUESTS: Final[tuple[tuple[str, str], ...]] = tuple(
    (ticker, date)
    for ticker in FUNDS
    for date in (*FIXTURE_DATES, *COMPUTATION_DATES)
)

_HOLDINGS_ENDPOINT: Final = (
    "https://www.blackrock.com/varnish-api/blk-one01-product-data/"
    "product-data/api/v1/get-fund-document"
)


def _validate_as_of_date(as_of_date: str) -> None:
    """Raise unless ``as_of_date`` is a real calendar date in YYYYMMDD form.

    The length and digit checks are not redundant: ``strptime`` happily reads
    ``"2025122"`` as 22 January 2025, which would silently request the wrong
    day's holdings.
    """
    message = (
        f"as-of date must be a calendar date in YYYYMMDD form, got {as_of_date!r}"
    )
    if len(as_of_date) != 8 or not as_of_date.isdigit():
        raise ValueError(message)
    try:
        datetime.strptime(as_of_date, "%Y%m%d").replace(tzinfo=UTC)
    except ValueError as error:
        raise ValueError(message) from error


def holdings_url(portfolio_id: str, as_of_date: str) -> str:
    """Build the iShares holdings-CSV URL for a fund on a date.

    Raises:
        ValueError: the portfolio id is not numeric, or the date is not a real
            calendar date in ``YYYYMMDD`` form.
    """
    if not portfolio_id.isdigit():
        raise ValueError(f"portfolio id must be numeric, got {portfolio_id!r}")
    _validate_as_of_date(as_of_date)

    query = urlencode(
        {
            "userType": "individual",
            "siteEntryPassthrough": "true",
            "locale": "en_US",
            "portfolioId": portfolio_id,
            "asOfDate": as_of_date,
            "component": "holdings",
            "fileType": "csv",
        }
    )
    return f"{_HOLDINGS_ENDPOINT}?{query}"


def holdings_filename(ticker: str, as_of_date: str) -> str:
    """Return the filename a fund's holdings for a date are saved under."""
    return f"{ticker}_{as_of_date}.csv"

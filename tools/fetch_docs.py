"""Download the methodology corpus into ``corpus/`` (gitignored).

Thin by design: the URL list, the ``%PDF-`` validation, the version-string
extraction and the manifest shape all live in ``fetch_lib`` and are covered by
offline tests.  What is left here is the HTTP call, the file write, and the
progress reporting.

Usage::

    python tools/fetch_docs.py [--out-dir corpus] [--timeout 120]
"""

import argparse
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from fetch_lib import (
    DOCUMENT_URLS,
    FetchError,
    ManifestEntry,
    build_manifest_entry,
    extract_version_string,
    filename_for_url,
    manifest_json,
    validate_pdf_bytes,
)
from pypdf import PdfReader

#: LSEG's CDN rejects the stdlib default agent, so identify the tool plainly.
USER_AGENT = "capstan-fetch/0.1 (research corpus downloader)"

DEFAULT_OUT_DIR = Path("corpus")
DEFAULT_TIMEOUT_SECONDS = 120
MANIFEST_NAME = "manifest.json"


def download(url: str, timeout: int) -> bytes:
    """Fetch a URL and return its bytes."""
    request = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=timeout) as response:
        data: bytes = response.read()
    return data


def page_one_text(path: Path) -> str:
    """Return the text of page 1 of a PDF, or ``""`` if it has none."""
    reader = PdfReader(str(path))
    if not reader.pages:
        return ""
    return reader.pages[0].extract_text() or ""


def fetch_document(url: str, out_dir: Path, timeout: int) -> ManifestEntry:
    """Download one document, validate it, save it, and describe it."""
    data = download(url, timeout)
    validate_pdf_bytes(url, data)

    path = out_dir / filename_for_url(url)
    path.write_bytes(data)

    version = extract_version_string(page_one_text(path))
    return build_manifest_entry(url, data, version=version)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SECONDS)
    args = parser.parse_args(argv)

    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    entries: list[ManifestEntry] = []
    failures: list[str] = []
    for url in DOCUMENT_URLS:
        try:
            entry = fetch_document(url, out_dir, args.timeout)
        except (FetchError, HTTPError, URLError, OSError) as error:
            failures.append(f"{url}: {error}")
            print(f"FAIL {filename_for_url(url)}: {error}", file=sys.stderr)
            continue
        entries.append(entry)
        print(f"OK   {entry.filename}  {entry.size_bytes:,} bytes  {entry.version}")

    if not entries:
        # Everything failed — leave any existing manifest describing the
        # corpus already on disk rather than replacing it with an empty one.
        print("no documents fetched; manifest left unchanged", file=sys.stderr)
        return 1

    manifest_path = out_dir / MANIFEST_NAME
    manifest_path.write_text(manifest_json(entries), encoding="utf-8")
    print(f"\n{len(entries)}/{len(DOCUMENT_URLS)} documents -> {manifest_path}")

    if failures:
        print(f"{len(failures)} document(s) failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

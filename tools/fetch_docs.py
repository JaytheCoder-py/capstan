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
    merge_manifest_entries,
    parse_manifest_entries,
    validate_pdf_bytes,
)
from pypdf import PdfReader

#: LSEG's CDN rejects the stdlib default agent, so identify the tool plainly.
USER_AGENT = "capengine-fetch/0.1 (research corpus downloader)"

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


def read_version(path: Path) -> str | None:
    """Extract the version string from a saved PDF, or ``None`` if unreadable.

    ``version`` is nullable by design, so a damaged, encrypted or otherwise
    unparseable page 1 records ``null`` instead of aborting the run — pypdf
    raises a wide family of exceptions that are not all ``OSError``.
    """
    try:
        return extract_version_string(page_one_text(path))
    except Exception as error:  # noqa: BLE001 - any pypdf failure is non-fatal
        print(
            f"WARN {path.name}: page 1 unreadable ({error}); version recorded "
            f"as null",
            file=sys.stderr,
        )
        return None


def fetch_document(url: str, out_dir: Path, timeout: int) -> ManifestEntry:
    """Download one document, validate it, save it, and describe it."""
    data = download(url, timeout)
    validate_pdf_bytes(url, data)

    path = out_dir / filename_for_url(url)
    path.write_bytes(data)

    return build_manifest_entry(url, data, version=read_version(path))


def read_previous_manifest(path: Path) -> list[ManifestEntry]:
    """Read the manifest already in the corpus directory, if there is a usable one."""
    if not path.exists():
        return []
    try:
        return parse_manifest_entries(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"WARN {path}: existing manifest ignored ({error})", file=sys.stderr)
        return []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SECONDS)
    args = parser.parse_args(argv)

    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / MANIFEST_NAME
    previous = read_previous_manifest(manifest_path)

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

    # The manifest describes the corpus directory, not just this run: entries
    # for documents downloaded earlier are carried over so a partial run never
    # publishes a manifest that under-reports what is on disk, and a wholly
    # failed run leaves the previous entries intact.
    on_disk = {path.name for path in out_dir.glob("*.pdf")}
    merged = merge_manifest_entries(previous, entries, on_disk)

    if not merged:
        print(
            "nothing fetched and no previous manifest to keep; "
            f"{manifest_path} left unchanged",
            file=sys.stderr,
        )
        return 1

    manifest_path.write_text(manifest_json(merged), encoding="utf-8")
    print(
        f"\n{len(entries)}/{len(DOCUMENT_URLS)} fetched; "
        f"{len(merged)} document(s) described -> {manifest_path}"
    )

    unrecorded = sorted(on_disk - {item.filename for item in merged})
    if unrecorded:
        print(
            f"WARN {len(unrecorded)} PDF(s) in {out_dir} are not in the "
            f"manifest: {', '.join(unrecorded)}",
            file=sys.stderr,
        )

    if failures:
        print(f"{len(failures)} document(s) failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

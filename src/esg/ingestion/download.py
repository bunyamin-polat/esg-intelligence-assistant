"""Stage `download`: fetch every official report in the manifest into data/raw/official/.

PDFs already on disk are skipped, so adding a manifest row downloads only the new report.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from esg.ingestion.manifest import load_manifest

# Generic browser User-Agent: some report hosts reject unknown clients.
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
PDF_MAGIC = b"%PDF-"
DELAY_BETWEEN_DOWNLOADS_S = 1.0


class DownloadError(RuntimeError):
    pass


def is_pdf_file(path: Path) -> bool:
    if not path.is_file():
        return False
    with path.open("rb") as f:
        return f.read(len(PDF_MAGIC)) == PDF_MAGIC


def download_pdf(
    client: httpx.Client,
    url: str,
    dest: Path,
    *,
    retries: int = 3,
    backoff_s: float = 2.0,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Download `url` to `dest` atomically.

    Server errors and network failures are retried; client errors (4xx) and responses that
    are not PDFs fail immediately. Raises DownloadError.
    """
    tmp = dest.with_name(dest.name + ".part")
    dest.parent.mkdir(parents=True, exist_ok=True)
    last_error = ""
    for attempt in range(1, retries + 1):
        try:
            with client.stream("GET", url) as response:
                response.raise_for_status()
                with tmp.open("wb") as f:
                    for chunk in response.iter_bytes():
                        f.write(chunk)
        except httpx.HTTPStatusError as e:
            tmp.unlink(missing_ok=True)
            if e.response.status_code < 500:
                raise DownloadError(f"{url} returned HTTP {e.response.status_code}") from e
            last_error = f"HTTP {e.response.status_code}"
        except httpx.TransportError as e:
            tmp.unlink(missing_ok=True)
            last_error = type(e).__name__
        else:
            if not is_pdf_file(tmp):
                tmp.unlink(missing_ok=True)
                raise DownloadError(f"{url} did not return a PDF")
            tmp.replace(dest)
            return
        if attempt < retries:
            sleep(backoff_s * attempt)
    raise DownloadError(f"{url} failed after {retries} attempts ({last_error})")


def main(argv: list[str] | None = None) -> int:
    """Download every official report not on disk yet, or with `--docs` those reports."""
    parser = argparse.ArgumentParser(description="Fetch the official reports in the manifest.")
    parser.add_argument("--docs", nargs="+", help="these reports only")
    args = parser.parse_args(argv)
    reports = [r for r in load_manifest() if r.source == "official"]
    if args.docs:
        if unknown := sorted(set(args.docs) - {r.doc_id for r in reports}):
            print(f"not official reports of the manifest: {', '.join(unknown)}", file=sys.stderr)
            return 1
        reports = [r for r in reports if r.doc_id in args.docs]
    downloaded = skipped = failed = 0
    with httpx.Client(
        headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=120
    ) as client:
        for report in reports:
            dest = report.pdf_path()
            if is_pdf_file(dest):
                skipped += 1
                continue
            if downloaded:
                time.sleep(DELAY_BETWEEN_DOWNLOADS_S)
            try:
                download_pdf(client, report.source_url, dest)
            except DownloadError as e:
                failed += 1
                print(f"FAILED    {report.doc_id}: {e}", file=sys.stderr)
                if "HTTP 403" in str(e):  # the host refuses scripts: a person downloads it
                    print(f"          download it by hand into {dest}", file=sys.stderr)
            else:
                downloaded += 1
                print(f"download  {report.doc_id}")
    print(
        f"{len(reports)} official reports: {downloaded} downloaded, {skipped} already present, "
        f"{failed} failed"
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

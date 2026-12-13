"""The lock around every call into pdfium, which is not thread-safe: two threads reading PDFs at
once can crash it ("Failed to load page"). In the app, page images are rendered in the server's
threads while an upload reads its tables and Docling parses it in another. Docling guards its own
pdfium calls with a lock; this is that same lock when Docling is installed, so all three take
turns. Without Docling (the parse dependency group), a lock of our own.
"""

import threading

try:
    from docling.utils.locks import pypdfium2_lock as PDFIUM
except ImportError:  # no Docling to share a lock with
    PDFIUM = threading.Lock()

__all__ = ["PDFIUM"]

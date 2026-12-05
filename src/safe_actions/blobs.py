"""Git blob ids, computed in-process (same bytes as `git hash-object`)."""

from __future__ import annotations

import hashlib
from functools import lru_cache

# Real files may not be valid UTF-8. Snapshots hold file content as str, decoded with this error
# handler, so that encoding it again gives back the exact original bytes.
ESCAPE = "surrogateescape"


def decode(data: bytes) -> str:
    return data.decode("utf-8", ESCAPE)


def encode(content: str) -> bytes:
    return content.encode("utf-8", ESCAPE)


@lru_cache(maxsize=8192)
def blob_id(content: str, object_format: str = "sha1") -> str:
    """The id git gives a file with this content. `object_format` is "sha1" or "sha256"."""
    data = encode(content)
    digest = hashlib.new(object_format)
    digest.update(b"blob %d\0" % len(data))
    digest.update(data)
    return digest.hexdigest()

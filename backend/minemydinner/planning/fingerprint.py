"""Fingerprints of the model-facing surfaces. A leaf module: the schema modules import it, so
it must not import anything that defines Literal types (typing caches equal Literals, so an
earlier import could change the member order a schema shows)."""

import hashlib
import json
from typing import Any

from pydantic import BaseModel


def spec_fingerprint(spec: Any) -> str:
    """The first 12 hex characters of SHA-256 over the canonical JSON of a model-facing spec."""
    canonical = json.dumps(spec, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


def schema_version(schema: type[BaseModel]) -> str:
    """The fingerprint of a structured-call schema: the same hash tools_version uses, over the
    JSON schema that invoke_structured binds (the model passed to with_structured_output)."""
    return spec_fingerprint(schema.model_json_schema())

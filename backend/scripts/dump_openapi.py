"""Print the OpenAPI schema as sorted JSON for the frontend type generator."""

import json
import tempfile
from pathlib import Path

from umseitig.app import create_app
from umseitig.config import Settings

PREFIX = "/api/v1"

with tempfile.TemporaryDirectory() as data_dir:
    schema = create_app(Settings(secret_key="x" * 32, data_dir=Path(data_dir))).openapi()

# The frontend client uses PREFIX as its base URL, so its paths omit it.
schema["paths"] = {path.removeprefix(PREFIX): item for path, item in schema["paths"].items()}
print(json.dumps(schema, indent=2, sort_keys=True))

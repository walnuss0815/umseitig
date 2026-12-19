class ExportError(Exception):
    """A final file could not be made; `code` says why (for example `exiftool_missing`)."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code

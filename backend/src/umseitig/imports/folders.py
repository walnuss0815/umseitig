from typing import Literal

FOLDER_ERRORS_KEY = "import_folder_errors"
MAIN_LABEL = "import"  # the main import folder, which belongs to no user
NOT_WRITABLE = "folder is not writable"
NOT_READABLE = "folder cannot be read"

GONE = "file disappeared"
GONE_BEFORE_IMPORT = "file disappeared before import"
UNREADABLE = "damaged or unreadable file"
NOT_SUPPORTED = "file type not supported"
TOO_LARGE = "file is larger than the size limit"
NO_PAGES = "file has no pages"
TIMED_OUT = "decoding took too long"
READ_ERROR = "file could not be read"
EMPTY = "file is empty"
NEVER_READABLE = "file did not become readable"
REPEATED = "import failed repeatedly"
INTERNAL = "the server could not store the file"

# The one place that gives a failure reason the code the UI translates; an unknown reason is
# unreadable. The texts from the decoder are in storage/formats.py.
ERROR_CODES = {
    NOT_SUPPORTED: "unsupported_type",
    "HEIC is not supported yet": "heic_unsupported",
    TOO_LARGE: "too_large",
    "image is larger than the pixel limit": "too_many_pixels",
    "password-protected PDF": "password_protected",
    UNREADABLE: "unreadable",
    NO_PAGES: "no_pages",
    GONE: "disappeared",
    GONE_BEFORE_IMPORT: "disappeared",
    EMPTY: "empty_file",
    NEVER_READABLE: "never_readable",
    REPEATED: "import_failed_repeatedly",
    TIMED_OUT: "decode_timeout",
    READ_ERROR: "read_error",
    INTERNAL: "internal_error",
}


def error_code(reason: str) -> str:
    return ERROR_CODES.get(reason, "unreadable")


def folder_error_code(message: str) -> Literal["not_writable", "not_readable"]:
    # older stored texts have ": <strerror>" appended
    return "not_readable" if message.startswith(NOT_READABLE) else "not_writable"


def user_label(username: str) -> str:
    return f"{MAIN_LABEL}/{username}"

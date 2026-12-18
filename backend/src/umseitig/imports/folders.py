FOLDER_ERRORS_KEY = "import_folder_errors"
MAIN_LABEL = "import"  # the main import folder, which belongs to no user
GONE = "file disappeared"
GONE_BEFORE_IMPORT = "file disappeared before import"


def user_label(username: str) -> str:
    return f"{MAIN_LABEL}/{username}"

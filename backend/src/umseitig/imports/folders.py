FOLDER_ERRORS_KEY = "import_folder_errors"
MAIN_LABEL = "import"  # the main import folder, which belongs to no user


def user_label(username: str) -> str:
    return f"{MAIN_LABEL}/{username}"

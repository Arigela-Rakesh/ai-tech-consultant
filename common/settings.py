"""Load local settings, with process environment taking precedence."""
from pathlib import Path
import os


def environment(root: Path) -> dict[str, str]:
    values = os.environ.copy()
    settings = root / ".env"
    if settings.exists():
        for line in settings.read_text(encoding="utf-8-sig").splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                name, separator, value = line.partition("=")
                if separator and name.strip():
                    values.setdefault(name.strip(), value.strip().strip('"').strip("'"))
    return values

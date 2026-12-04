from pathlib import Path

from dotenv import load_dotenv

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


def load_env(path: Path = ENV_FILE) -> bool:
    """Load `path` into os.environ. True if a file was found and read."""
    return load_dotenv(path, override=False)

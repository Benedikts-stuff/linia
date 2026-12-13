from pathlib import Path

FIXDIR = Path(__file__).parent / "fixtures"
FIX = FIXDIR / "minirepo"

def words(text: str) -> int:
    return len(text.split())

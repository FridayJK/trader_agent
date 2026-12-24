import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.data.sync import sync_all

if __name__ == "__main__":
    sync_all()

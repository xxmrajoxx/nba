from pathlib import Path

ROOT = Path(__file__).resolve().parent
MODEL_DIR = ROOT / "models"     # trained models (not in git: rebuilt by `run.py train`)
OUTPUT_DIR = ROOT / "outputs"   # what the app reads (not in git)
SCHEMA_SQL = ROOT.parent / "sql" / "05_totals.sql"
COACHES_CSV = ROOT / "coaches.csv"

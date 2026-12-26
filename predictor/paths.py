from pathlib import Path

ROOT = Path(__file__).resolve().parent
MODEL_DIR = ROOT / "models"     # trained models (not in git: rebuilt by `run.py train`)
OUTPUT_DIR = ROOT / "outputs"   # predictions, metrics, patterns for the app (not in git)

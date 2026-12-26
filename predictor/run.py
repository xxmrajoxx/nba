"""Command line for the predictor.

    python predictor/run.py train        train and test every model (about 30 minutes)
    python predictor/run.py predict      predict the next few days of games with the saved models
    python predictor/run.py all          both, then the pattern analysis: the daily command
    python predictor/run.py predict --date 2026-12-25 --days 1

Run the src/ pipeline first so the database has last night's games.
"""
import argparse
import logging
import sys
import time
import warnings

# LightGBM warns about its own eval_set argument on every fit; it changes nothing.
warnings.filterwarnings("ignore", message=".*eval_set.*deprecated")


def main() -> int:
    parser = argparse.ArgumentParser(description="NBA game and player predictor")
    parser.add_argument("job", choices=["train", "predict", "patterns", "all"])
    parser.add_argument("--date", help="first US date to predict (default: today in US Eastern time)")
    parser.add_argument("--days", type=int, default=3, help="how many days of games to predict (default 3)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
    log = logging.getLogger("predictor")

    started = time.time()
    if args.job in ("train", "all"):
        import train
        train.run()
    if args.job in ("patterns", "all"):
        import patterns
        patterns.run()
    if args.job in ("predict", "all"):
        import predict
        predict.run(start=args.date, days=args.days)
    log.info(f"done in {time.time() - started:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())

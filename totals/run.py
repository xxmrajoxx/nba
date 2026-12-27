"""Command line for the game totals model.

    python totals/run.py daily     load results, lines and injuries, grade past picks, predict (1-2 minutes)
    python totals/run.py train     re-test and retrain every model (about 10 minutes; weekly is plenty)
    python totals/run.py load      only load missing data (the very first run takes over an hour)
    python totals/run.py daily --days 1

Run the src/ pipeline first so the database has last night's games.
"""
import argparse
import logging
import sys
import time
import warnings


def main() -> int:
    parser = argparse.ArgumentParser(description="NBA game totals: predictions against the bookmaker")
    parser.add_argument("job", choices=["daily", "train", "load"])
    parser.add_argument("--days", type=int, default=2, help="how many US dates to predict, counting today (default 2)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    started = time.time()
    if args.job == "load":
        import load
        load.run()
    elif args.job == "train":
        import train
        train.run()
    else:
        import predict
        predict.run(days=args.days)
    logging.getLogger("totals").info(f"done in {time.time() - started:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())

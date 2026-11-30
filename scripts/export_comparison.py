"""Export a comparison from an existing report.json without any API calls."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from reqcheck.comparison import write_comparison

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report', type=Path)
    args = parser.parse_args()
    data = json.loads(args.report.read_text(encoding='utf-8'))
    print(write_comparison(data, args.report.parent))

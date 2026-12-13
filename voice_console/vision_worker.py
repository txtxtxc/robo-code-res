"""One invocation analyzes one saved robot frame with ml's existing module."""
import argparse
import json
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", required=True)
    parser.add_argument("--calib")
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import numpy as np
    from PIL import Image
    from zhike.vision import menu_locator as ml
    with Image.open(args.image) as image:
        image.load()
        array = np.asarray(image.convert("RGB"))
    stickers = ml.find_stickers(array, ml.DEFAULT_SPECS)
    result = {"status": "no_point"}
    if args.calib:
        calibration = json.loads(Path(args.calib).read_text(encoding="utf-8"))
        result = ml.judge_by_fingertip(array, calibration)
    print(json.dumps({"result": result, "stickers": stickers}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

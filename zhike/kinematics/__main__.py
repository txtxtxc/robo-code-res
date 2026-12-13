"""Offline IK diagnostic CLI. Never sends motion commands."""
import argparse
import json
from pathlib import Path
from .chain import URDFChain
from .request import analyze_request


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model",required=True)
    parser.add_argument("--arm",choices=("left","right"),required=True)
    parser.add_argument("--request",required=True)
    parser.add_argument("--output")
    args=parser.parse_args()
    chain=URDFChain.from_file(args.model,"world_root",args.arm+"_gripper_tip_middle_link")
    result=analyze_request(chain,json.loads(Path(args.request).read_text(encoding="utf-8")))
    data=json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)
    if args.output:Path(args.output).write_text(data+"\n",encoding="utf-8")
    print(data)
    return 0 if result["success"] else 2


if __name__=="__main__":raise SystemExit(main())

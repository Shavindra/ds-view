"""Single-project desktop viewer. The installed wheel owns the catalogue model."""

import argparse
import json
from importlib.metadata import version
from multiprocessing import freeze_support
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    command = parser.add_mutually_exclusive_group(required=True)
    command.add_argument("--view", metavar="FOLDER")
    command.add_argument("--build-info", action="store_true")
    args = parser.parse_args()
    if args.build_info:
        info = json.loads(
            Path(__file__).with_name("build-info.json").read_text(encoding="utf-8")
        )
        if info["shacl_py"] != version("shacl-py"):
            parser.error("The bundled viewer version does not match the wheel lock")
        print(json.dumps(info))
    else:
        from desktop_viewer import run

        run(args.view)


if __name__ == "__main__":
    freeze_support()
    main()

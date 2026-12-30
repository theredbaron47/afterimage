"""Index a local video folder, then run one optional SigLIP search."""
import argparse
import json
import os
from pathlib import Path

from semantic import SemanticIndex
from sources import VIDEO


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--cache", type=Path, default=Path(".afterimage"))
    parser.add_argument("--query")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    if not args.folder.is_dir():
        parser.error("folder must be a directory")
    paths = sorted(path for path in args.folder.rglob("*") if path.suffix.lower() in VIDEO and path.is_file())
    if not paths:
        parser.error("no supported videos found")
    os.environ.setdefault("HF_HOME", str(args.cache.resolve() / "models"))
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    index = SemanticIndex(args.cache / "semantic")
    failures = []
    try:
        for path in paths:
            try:
                print(json.dumps(index.ingest_local(path, args.force)), flush=True)
            except (ValueError, OSError, RuntimeError) as error:
                failures.append(str(path))
                print(json.dumps({"file_path": str(path), "error": str(error)}), flush=True)
        if args.query:
            print(json.dumps({"query": args.query, "results": index.search(args.query, args.limit)}, indent=2))
    finally:
        index.close()
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

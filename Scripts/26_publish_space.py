"""
26_publish_space.py — Upload space/ (site code + generated data) to the Hugging Face Space.

Why a local script instead of a GitHub Action: the site data (space/data/) is
built from ~21 GB of local pipeline data that never goes to GitHub, so CI can't
rebuild it. GitHub holds the code; this script publishes the built site.

Prerequisites:
  - pip install huggingface_hub   (into .venv)
  - A Space created on huggingface.co with SDK "static"
  - Log in once with `hf auth login` (credentials are cached in ~/.cache/huggingface;
    no token in commands or env). HF_TOKEN is still honoured if set.
  - Run Scripts/25_build_site.py first

Usage:
  python Scripts/26_publish_space.py --space <user>/<space-name>
  python Scripts/26_publish_space.py --space <user>/<space-name> --dry-run
"""

import argparse
import json
import os
import sys
from pathlib import Path

SPACE_DIR = Path("space")
REQUIRED = ["index.html", "app.js", "style.css", "README.md", "data/manifest.json", "data/posts.json"]


def preflight():
    missing = [f for f in REQUIRED if not (SPACE_DIR / f).exists()]
    if missing:
        sys.exit(f"Missing {missing}. Run Scripts/25_build_site.py first.")
    posts = json.loads((SPACE_DIR / "data/posts.json").read_text())
    if any("author" in p for p in posts):
        sys.exit("posts.json contains an author field. Refusing to publish.")
    manifest = json.loads((SPACE_DIR / "data/manifest.json").read_text())
    files = [p for p in SPACE_DIR.rglob("*") if p.is_file()]
    size = sum(p.stat().st_size for p in files) / 1e6
    print(f"bundle {manifest['bundle']} · layers {manifest['layers']} · {len(files)} files · {size:.1f} MB")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--space", required=True, help="e.g. Kevin-Skinner/Typhoon_Talk")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    preflight()
    if args.dry_run:
        return
    from huggingface_hub import HfApi
    api = HfApi(token=os.environ.get("HF_TOKEN"))   # None -> cached `hf auth login` credentials
    try:
        print(f"Logged in to Hugging Face as {api.whoami()['name']}")
    except Exception:
        sys.exit("Not logged in. Run `hf auth login` first.")
    api.upload_folder(
        folder_path=str(SPACE_DIR), repo_id=args.space, repo_type="space",
        commit_message="Publish site", delete_patterns=["data/**"])  # drop stale data files, incl. translations/
    print(f"Published: https://huggingface.co/spaces/{args.space}")


if __name__ == "__main__":
    main()

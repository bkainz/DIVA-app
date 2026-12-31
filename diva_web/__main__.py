"""Run python -m diva_web --demo, or provide one or more local pyramid files."""

import argparse
import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .external import load_index
from .features import distillpath
from .index import build, colour_demo
from .reader import Slide, make_demo
from .search import Item
from .server import serve, show_link


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("slides", nargs="*", type=Path)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument(
        "--index", action="append", type=Path, default=[], help="Trusted local embeddings (repeatable)"
    )
    parser.add_argument("--weights", type=Path, help="Local DistillPath timm directory")
    parser.add_argument("--port", type=int, default=8779)
    parser.add_argument("--size", type=int, default=512)
    parser.add_argument("--stride", type=int, default=256)
    parser.add_argument("--budget", type=int, default=25000, help="Maximum grid positions, before filtering")
    parser.add_argument("--link-socket", type=Path, help="Private Unix socket for unattended mode")
    parser.add_argument("--link", type=Path, help="Print access link from an existing socket")
    parser.add_argument("--hold", action="store_true", help="Keep an SSH forwarding session open")
    parser.add_argument("--open", action="store_true", help="Open local browser")
    args = parser.parse_args()
    if args.link:
        show_link(args.link, args.hold)
        return
    if bool(args.slides) == args.demo:
        parser.error("Choose --demo OR local slide paths")
    if args.index and args.demo:
        parser.error("Use --index with the original slide files")
    if args.slides and not args.weights and not args.index:
        parser.error("Supply --weights or a trusted --index")
    os.umask(0o077)
    with TemporaryDirectory() as tmp:
        if args.demo:
            path = Path(tmp) / "demo.tif"
            make_demo(path)
            items = [Item(Slide(path), "Synthetic", fields=[{"box": [250, 250, 1800, 1200], "points": []}])]
        else:
            if len({p.resolve() for p in args.slides}) != len(args.slides):
                parser.error("Each slide must be distinct")
            items = [Item(Slide(p), f"Slide {i:02}") for i, p in enumerate(args.slides, 1)]
        indexes = []
        if args.index:
            fingerprints = []
            for path in args.slides:
                with path.open("rb") as stream:
                    fingerprints.append(hashlib.file_digest(stream, "sha256").hexdigest())
            indexes.extend(load_index(p, items, bindings=fingerprints) for p in args.index)
        if args.weights or args.demo:
            encode = distillpath(args.weights) if args.weights else colour_demo
            model = "DistillPath · ViT-S/16" if args.weights else "Colour & texture · no AI"
            indexes.append(build(items, encode, model, args.size, args.stride, budget=args.budget))
        label = "Synthetic demo" if args.demo else "Local slides"
        notice = (
            "Invented illustration. The default demo ranks colour and texture without a trained model."
            if args.demo and not args.weights
            else "Similarity is exploratory. Results depend on slide preparation and scale."
        )
        serve(items, indexes, label, args.port, notice, args.link_socket, args.open)


if __name__ == "__main__":
    main()

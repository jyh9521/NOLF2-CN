#!/usr/bin/env python3
"""List, extract and create LithTech REZ archives (RezMgr version 1)."""

from __future__ import annotations

import argparse
import fnmatch
import struct
import sys
from pathlib import Path

TITLE = (b"\r\nRezMgr Version 1 Copyright (C) 1995 MONOLITH INC.".ljust(62) + b"\r\n"
         + b"LithTech Resource File".ljust(60) + b"\r\n\x1a")
HEADER = struct.Struct("<10IB")


def entries(rez: Path):
    """Yield (path, offset, size) for every file, paths use forward slashes."""
    with rez.open("rb") as handle:
        head = handle.read(len(TITLE) + HEADER.size)
        if not head.startswith((b"\r\nRezMgr Version 1", b"\r\nWinRez LT")):
            raise ValueError(f"{rez} is not a REZ archive")
        version, root_pos, root_size = struct.unpack_from("<3I", head, 127)
        if version != 1:
            raise ValueError(f"{rez} has unsupported version {version}")

        def cstring(data, at):
            end = data.index(b"\0", at)
            return data[at:end].decode("latin-1"), end + 1

        stack = [("", root_pos, root_size)]
        while stack:
            prefix, pos, size = stack.pop()
            handle.seek(pos)
            data = handle.read(size)
            at = 0
            while at < len(data):
                kind, epos, esize, _time = struct.unpack_from("<4I", data, at)
                at += 16
                if kind == 1:
                    name, at = cstring(data, at)
                    stack.append((prefix + name + "/", epos, esize))
                else:
                    _ident, ext, keys = struct.unpack_from("<I4sI", data, at)
                    at += 12
                    name, at = cstring(data, at)
                    _comment, at = cstring(data, at)
                    at += keys * 4
                    ext = ext.rstrip(b"\0")[::-1].decode("latin-1")
                    yield prefix + name + ("." + ext if ext else ""), epos, esize


def extract(rez: Path, pattern: str, output: Path) -> int:
    count = 0
    with rez.open("rb") as handle:
        for name, pos, size in entries(rez):
            if not fnmatch.fnmatch(name.upper(), pattern.upper()):
                continue
            target = output / name
            if output.resolve() not in target.resolve().parents:
                raise ValueError(f"unsafe path in archive: {name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            handle.seek(pos)
            target.write_bytes(handle.read(size))
            count += 1
    return count


def create(source: Path, output: Path) -> int:
    count = 0
    ident = 0
    limits = {"dir": 0, "name": 0}
    with output.open("wb") as handle:
        handle.write(bytes(len(TITLE) + HEADER.size))

        def write_dir(folder: Path) -> tuple[int, int]:
            nonlocal count, ident
            records = []
            for item in sorted(folder.iterdir(), key=lambda p: p.name.upper()):
                name = item.name.upper()
                if item.is_dir():
                    pos, size = write_dir(item)
                    raw = name.encode("ascii") + b"\0"
                    limits["dir"] = max(limits["dir"], len(raw))
                    records.append(struct.pack("<4I", 1, pos, size, 0) + raw)
                else:
                    stem, _dot, ext = name.rpartition(".")
                    if not stem or len(ext) > 4:
                        raise ValueError(f"file needs an extension of 1-4 characters: {item}")
                    data = item.read_bytes()
                    pos = handle.tell()
                    handle.write(data)
                    raw = stem.encode("ascii") + b"\0"
                    limits["name"] = max(limits["name"], len(raw))
                    records.append(struct.pack("<5I4sI", 0, pos, len(data), 0, ident,
                                               ext.encode("ascii")[::-1].ljust(4, b"\0"), 0) + raw + b"\0")
                    ident += 1
                    count += 1
            pos = handle.tell()
            block = b"".join(records)
            handle.write(block)
            return pos, len(block)

        root_pos, root_size = write_dir(source)
        end = handle.tell()
        handle.seek(0)
        handle.write(TITLE + HEADER.pack(1, root_pos, root_size, 0, end, 0, 0,
                                         limits["dir"], limits["name"], 1, 1))
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    cmd = sub.add_parser("list")
    cmd.add_argument("rez", type=Path)
    cmd.add_argument("pattern", nargs="?", default="*")
    cmd = sub.add_parser("extract")
    cmd.add_argument("rez", type=Path)
    cmd.add_argument("pattern")
    cmd.add_argument("output", type=Path)
    cmd = sub.add_parser("create")
    cmd.add_argument("source", type=Path)
    cmd.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.command == "list":
        for name, _pos, size in entries(args.rez):
            if fnmatch.fnmatch(name.upper(), args.pattern.upper()):
                print(f"{size:>12} {name}")
    elif args.command == "extract":
        print(f"extracted {extract(args.rez, args.pattern, args.output)} files")
    else:
        print(f"packed {create(args.source, args.output)} files into {args.output}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)

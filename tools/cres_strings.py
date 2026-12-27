#!/usr/bin/env python3
"""Export and re-import LithTech CRES PE string tables.

The game strings live in RT_STRING resources (type 6) inside CRES.DLL.  This
tool deliberately works on a copy extracted from a local legal installation;
it does not distribute any game DLL or REZ archive.
"""

from __future__ import annotations

import argparse
import csv
import ctypes
import json
import shutil
import struct
import sys
from pathlib import Path


RT_STRING = 6


def fail(message: str) -> None:
    raise RuntimeError(message)


class PeResources:
    def __init__(self, path: Path):
        self.path = path
        self.data = path.read_bytes()
        if self.data[:2] != b"MZ":
            fail(f"{path} is not a PE file")
        self.pe_offset = self.u32(0x3C)
        if self.data[self.pe_offset:self.pe_offset + 4] != b"PE\0\0":
            fail(f"{path} has no PE signature")
        coff = self.pe_offset + 4
        self.section_count = self.u16(coff + 2)
        optional_size = self.u16(coff + 16)
        optional = coff + 20
        magic = self.u16(optional)
        if magic == 0x10B:
            directories = optional + 96
        elif magic == 0x20B:
            directories = optional + 112
        else:
            fail(f"unsupported optional header magic 0x{magic:04X}")
        resource_rva = self.u32(directories + 8 * 2)
        if not resource_rva:
            fail(f"{path} has no resource directory")
        self.sections: list[tuple[int, int, int, int]] = []
        section = optional + optional_size
        for index in range(self.section_count):
            off = section + index * 40
            virtual_size = self.u32(off + 8)
            virtual_address = self.u32(off + 12)
            raw_size = self.u32(off + 16)
            raw_offset = self.u32(off + 20)
            self.sections.append((virtual_address, virtual_size, raw_offset, raw_size))
        self.resource_rva = resource_rva
        self.resource_offset = self.rva_to_offset(resource_rva)

    def u16(self, offset: int) -> int:
        return struct.unpack_from("<H", self.data, offset)[0]

    def u32(self, offset: int) -> int:
        return struct.unpack_from("<I", self.data, offset)[0]

    def rva_to_offset(self, rva: int) -> int:
        for va, virtual_size, raw_offset, raw_size in self.sections:
            size = max(virtual_size, raw_size)
            if va <= rva < va + size:
                return raw_offset + (rva - va)
        fail(f"RVA 0x{rva:X} is outside all PE sections")

    def directory_entries(self, relative_offset: int):
        offset = self.resource_offset + relative_offset
        named = self.u16(offset + 12)
        numeric = self.u16(offset + 14)
        cursor = offset + 16
        for _ in range(named + numeric):
            ident = self.u32(cursor)
            target = self.u32(cursor + 4)
            cursor += 8
            # CRES only uses numeric type, block and language identifiers.
            if ident & 0x80000000:
                continue
            yield ident, bool(target & 0x80000000), target & 0x7FFFFFFF

    def string_blocks(self) -> dict[tuple[int, int], list[str]]:
        type_target = None
        for ident, is_dir, target in self.directory_entries(0):
            if ident == RT_STRING and is_dir:
                type_target = target
                break
        if type_target is None:
            fail(f"{self.path} has no RT_STRING resources")

        blocks: dict[tuple[int, int], list[str]] = {}
        for block_id, is_dir, block_target in self.directory_entries(type_target):
            if not is_dir:
                continue
            for language, is_dir, data_target in self.directory_entries(block_target):
                if is_dir:
                    continue
                data_entry = self.resource_offset + data_target
                rva = self.u32(data_entry)
                size = self.u32(data_entry + 4)
                raw = self.rva_to_offset(rva)
                payload = self.data[raw:raw + size]
                blocks[(block_id, language)] = decode_string_block(payload)
        return blocks


def decode_string_block(payload: bytes) -> list[str]:
    strings: list[str] = []
    cursor = 0
    for _ in range(16):
        if cursor + 2 > len(payload):
            fail("truncated RT_STRING block")
        length = struct.unpack_from("<H", payload, cursor)[0]
        cursor += 2
        end = cursor + length * 2
        if end > len(payload):
            fail("invalid RT_STRING character count")
        strings.append(payload[cursor:end].decode("utf-16le"))
        cursor = end
    return strings


def encode_string_block(strings: list[str]) -> bytes:
    if len(strings) != 16:
        fail("RT_STRING blocks must contain exactly 16 entries")
    result = bytearray()
    for text in strings:
        if "\0" in text:
            fail("strings may not contain NUL")
        encoded = text.encode("utf-16le")
        units = len(encoded) // 2
        if units > 0xFFFF:
            fail("one string exceeds the Windows resource limit")
        result += struct.pack("<H", units)
        result += encoded
    return bytes(result)


def indexed_strings(path: Path) -> dict[tuple[int, int], str]:
    values: dict[tuple[int, int], str] = {}
    for (block_id, language), block in PeResources(path).string_blocks().items():
        for index, text in enumerate(block):
            values[((block_id - 1) * 16 + index, language)] = text
    return values


def matching_english(values: dict[tuple[int, int], str], string_id: int,
                     language: int) -> str:
    direct = values.get((string_id, language))
    if direct is not None:
        return direct
    for (candidate_id, _candidate_lang), text in values.items():
        if candidate_id == string_id:
            return text
    return ""


def collect_pairs(english_dll: Path, chinese_dll: Path,
                  include_identical: bool) -> list[dict]:
    english = indexed_strings(english_dll)
    chinese = indexed_strings(chinese_dll)
    entries = []
    for (string_id, language), chinese_text in sorted(chinese.items()):
        english_text = matching_english(english, string_id, language)
        if not include_identical and chinese_text == english_text:
            continue
        if not chinese_text and not english_text:
            continue
        entries.append({
            "id": string_id,
            "language": language,
            "english": english_text,
            "chinese": chinese_text,
        })
    return entries


def escape_tsv(text: str) -> str:
    return (text.replace("\\", "\\\\")
                .replace("\r", "\\r")
                .replace("\n", "\\n")
                .replace("\t", "\\t"))


def unescape_tsv(text: str) -> str:
    result: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char != "\\" or index + 1 >= len(text):
            result.append(char)
            index += 1
            continue
        following = text[index + 1]
        result.append({"n": "\n", "r": "\r", "t": "\t", "\\": "\\"}
                      .get(following, "\\" + following))
        index += 2
    return "".join(result)


def validate_tsv_escapes(text: str, line_number: int, column: str) -> None:
    """Reject accidental escapes such as \\m before they reach the game."""
    index = 0
    allowed = {"n", "r", "t", "\\"}
    while index < len(text):
        if text[index] != "\\":
            index += 1
            continue
        if index + 1 >= len(text):
            fail(f"TSV line {line_number} has a trailing backslash in {column}")
        if text[index + 1] not in allowed:
            fail(f"TSV line {line_number} has invalid escape \\{text[index + 1]} in {column}; use \\n, \\t, \\r, or " + "\\\\")
        index += 2


def write_json(entries: list[dict], output: Path) -> None:
    document = {
        "format": "NOLF CRES EN-ZH string table v1",
        "editing_notes": [
            "只编辑 chinese 字段；english、id 与 language 是定位信息。",
            "保留 %1!s!、%2!d! 等格式标记，不要翻译或删除。",
            "换行请写成 JSON 的 \\n 转义，保存为 UTF-8。",
            "不要添加 NUL 字符。",
        ],
        "entries": entries,
    }
    output.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")


def write_tsv(entries: list[dict], output: Path) -> None:
    # UTF-8 BOM makes Excel choose UTF-8 when the TSV is opened directly.
    # csv.writer is still used for TSV: it correctly doubles any literal quote
    # in a field, which Excel and spreadsheet libraries require.
    with output.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\r\n")
        writer.writerow(["# NOLF CRES EN-ZH TSV v1"])
        writer.writerow(["# Only edit the chinese column. Keep id, language, English text, and %1!s! / %2!d! tokens."])
        writer.writerow(["# Literal newlines, tabs and backslashes are written as \\n, \\t and \\\\."])
        writer.writerow(["id", "language", "english", "chinese"])
        for entry in entries:
            writer.writerow((entry["id"], entry["language"],
                             escape_tsv(entry["english"]),
                             escape_tsv(entry["chinese"])))


def export_pairs(english_dll: Path, chinese_dll: Path, output: Path,
                 include_identical: bool) -> None:
    entries = collect_pairs(english_dll, chinese_dll, include_identical)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.suffix.lower() == ".tsv":
        write_tsv(entries, output)
    else:
        write_json(entries, output)
    print(f"exported {len(entries)} bilingual strings to {output}")


def read_pairs_json(path: Path) -> list[dict]:
    document = json.loads(path.read_text(encoding="utf-8-sig"))
    if document.get("format") != "NOLF CRES EN-ZH string table v1":
        fail("unrecognized pair-file format")
    return document.get("entries", [])


def read_pairs_tsv(path: Path) -> list[dict]:
    entries: list[dict] = []
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle, delimiter="\t", strict=True)
            for fields in reader:
                line_number = reader.line_num
                if not fields or not fields[0] or fields[0].startswith("#") or fields[0] == "id":
                    continue
                if len(fields) != 4:
                    fail(f"TSV line {line_number} must contain exactly four columns")
                try:
                    string_id = int(fields[0])
                    language = int(fields[1])
                except ValueError:
                    fail(f"TSV line {line_number} has an invalid id or language")
                validate_tsv_escapes(fields[2], line_number, "english")
                validate_tsv_escapes(fields[3], line_number, "chinese")
                entries.append({
                    "id": string_id,
                    "language": language,
                    "english": unescape_tsv(fields[2]),
                    "chinese": unescape_tsv(fields[3]),
                })
    except csv.Error as exc:
        fail(f"malformed TSV near line {reader.line_num}: {exc}")
    if not entries:
        fail("TSV contains no text entries")
    return entries


def import_pairs(source_dll: Path, pairs_file: Path, output_dll: Path) -> None:
    entries = (read_pairs_tsv(pairs_file) if pairs_file.suffix.lower() == ".tsv"
               else read_pairs_json(pairs_file))
    blocks = PeResources(source_dll).string_blocks()
    changes: dict[tuple[int, int], dict[int, str]] = {}
    for entry in entries:
        string_id = int(entry["id"])
        language = int(entry.get("language", 1033))
        text = entry.get("chinese")
        if not isinstance(text, str):
            fail(f"id {string_id} has a non-string chinese value")
        block_id = string_id // 16 + 1
        changes.setdefault((block_id, language), {})[string_id % 16] = text

    shutil.copy2(source_dll, output_dll)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    begin = kernel32.BeginUpdateResourceW
    begin.argtypes = [ctypes.c_wchar_p, ctypes.c_bool]
    begin.restype = ctypes.c_void_p
    update = kernel32.UpdateResourceW
    update.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                       ctypes.c_ushort, ctypes.c_void_p, ctypes.c_uint]
    update.restype = ctypes.c_bool
    end = kernel32.EndUpdateResourceW
    end.argtypes = [ctypes.c_void_p, ctypes.c_bool]
    end.restype = ctypes.c_bool

    handle = begin(str(output_dll), False)
    if not handle:
        fail(f"BeginUpdateResourceW failed: {ctypes.get_last_error()}")
    try:
        changed_blocks = 0
        for (block_id, language), replacement in sorted(changes.items()):
            block = list(blocks.get((block_id, language), [""] * 16))
            for index, text in replacement.items():
                block[index] = text
            payload = encode_string_block(block)
            buffer = ctypes.create_string_buffer(payload)
            ok = update(handle, ctypes.c_void_p(RT_STRING),
                        ctypes.c_void_p(block_id), language,
                        ctypes.cast(buffer, ctypes.c_void_p), len(payload))
            if not ok:
                fail(f"UpdateResourceW failed for block {block_id}: "
                     f"{ctypes.get_last_error()}")
            changed_blocks += 1
        if not end(handle, False):
            fail(f"EndUpdateResourceW failed: {ctypes.get_last_error()}")
        handle = None
        print(f"wrote {changed_blocks} RT_STRING blocks to {output_dll}")
    finally:
        if handle:
            end(handle, True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    export = sub.add_parser("export", help="write an editable EN/ZH JSON or TSV table")
    export.add_argument("english_cres", type=Path)
    export.add_argument("chinese_cres", type=Path)
    export.add_argument("output", type=Path)
    export.add_argument("--all", action="store_true",
                        help="also include entries whose English and Chinese match")
    imp = sub.add_parser("import", help="apply chinese fields from JSON or TSV to a copied CRES DLL")
    imp.add_argument("source_cres", type=Path)
    imp.add_argument("pairs_file", type=Path)
    imp.add_argument("output_cres", type=Path)
    args = parser.parse_args()
    if args.command == "export":
        export_pairs(args.english_cres, args.chinese_cres, args.output, args.all)
    else:
        import_pairs(args.source_cres, args.pairs_file, args.output_cres)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)

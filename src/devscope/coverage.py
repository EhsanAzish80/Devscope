"""Import supplied LCOV/Cobertura line coverage; never infer it from file names."""

import re
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath
from typing import Optional

Coverage = dict[str, dict[int, bool]]


def normalize_path(value: str, root: str) -> Optional[str]:
    value = value.replace("\\", "/")
    root = root.replace("\\", "/").rstrip("/")
    if value.startswith(root + "/"):
        value = value[len(root) + 1 :]
    if value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        return None
    path = PurePosixPath(value)
    if ".." in path.parts or not path.parts:
        return None
    return path.as_posix()


def read_coverage(path: Path, source_root: str) -> Coverage:
    if path.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("Coverage report exceeds 64 MiB")
    text = path.read_text(encoding="utf-8-sig")
    result: Coverage = {}

    def record(filename: str, line: int, hits: int) -> None:
        if line < 1 or hits < 0:
            raise ValueError("Coverage line numbers must be positive and hits nonnegative")
        normalized = normalize_path(filename, source_root)
        if normalized:
            lines = result.setdefault(normalized, {})
            lines[line] = lines.get(line, False) or hits > 0

    if text.lstrip().startswith("<"):
        if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
            raise ValueError("Coverage XML may not contain a DTD or entities")
        document = ET.fromstring(text)
        if document.tag != "coverage":
            raise ValueError("Expected Cobertura coverage XML")
        sources = [
            item.text.strip()
            for item in document.findall("./sources/source")
            if item.text and item.text.strip()
        ]
        for element in document.findall(".//class"):
            filename = element.get("filename")
            if not filename:
                raise ValueError("Cobertura class is missing its filename")
            if (
                sources
                and not filename.startswith(("/", "\\"))
                and not re.match(r"^[A-Za-z]:", filename)
            ):
                candidates = {
                    normalized
                    for source in sources
                    if (
                        normalized := normalize_path(
                            source.rstrip("/\\") + "/" + filename, source_root
                        )
                    )
                    is not None
                }
                if len(candidates) > 1:
                    raise ValueError(
                        "Ambiguous Cobertura sources; generate repository-relative filenames with a single source root"
                    )
                if not candidates:
                    continue
                filename = candidates.pop()
            for line in element.findall("./lines/line"):
                record(filename, int(line.attrib["number"]), int(line.attrib["hits"]))
    else:
        filename = None
        for entry in text.splitlines():
            if entry.startswith("SF:"):
                filename = entry[3:]
            elif entry.startswith("DA:"):
                if filename is None:
                    raise ValueError("LCOV line data without a source file")
                values = entry[3:].split(",")
                record(filename, int(values[0]), int(values[1]))
            elif entry == "end_of_record":
                filename = None
    if not result:
        raise ValueError("No usable line coverage found; check the format and coverage source root")
    return result

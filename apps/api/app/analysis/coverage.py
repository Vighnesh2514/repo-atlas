"""Safe parsers for aggregate coverage reports.

Only aggregate line/branch evidence is accepted. The parsers never execute a
test or command, never read source files, and never trust report paths. XML is
parsed without DTD/entity processing and every input is size-bounded.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any

MAX_COVERAGE_BYTES = 5_242_880
MAX_COVERAGE_FILES = 20_000
MAX_COVERAGE_LINES = 2_000_000
MAX_COVERAGE_WARNINGS = 200


class CoverageError(Exception):
    def __init__(self, message: str, *, code: str = "invalid_coverage_report") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass(slots=True)
class ParsedLine:
    line: int
    hits: int | None
    covered: bool
    branch_covered: int = 0
    branch_total: int = 0


@dataclass(slots=True)
class ParsedFile:
    path: str
    lines: dict[int, ParsedLine] = field(default_factory=dict)
    branch_covered: int = 0
    branch_total: int = 0


@dataclass(slots=True)
class ParsedCoverage:
    format: str
    files: list[ParsedFile]
    warnings: list[str]
    report_timestamp: str | None = None
    declared_line_rate: float | None = None

    @property
    def executable_lines(self) -> int:
        return sum(len(item.lines) for item in self.files)

    @property
    def covered_lines(self) -> int:
        return sum(
            1 for item in self.files for line in item.lines.values() if line.covered
        )


_CONDITION = re.compile(r"(\d+(?:\.\d+)?)%\s*\((\d+)\s*/\s*(\d+)\)")


def parse_coverage(content: bytes | str, requested_format: str = "auto") -> ParsedCoverage:
    if isinstance(content, str):
        raw = content.encode("utf-8")
    else:
        raw = content
    if len(raw) > MAX_COVERAGE_BYTES:
        raise CoverageError(
            f"Coverage report exceeds the {MAX_COVERAGE_BYTES}-byte limit.",
            code="coverage_report_too_large",
        )
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CoverageError("Coverage report is not valid UTF-8.") from exc

    fmt = requested_format.strip().lower() if requested_format else "auto"
    if fmt == "auto":
        stripped = text.lstrip()
        if stripped.startswith("<"):
            fmt = "coverage_xml"
        elif "SF:" in text or "DA:" in text:
            fmt = "lcov"
        else:
            raise CoverageError(
                "Could not detect the coverage report format.",
                code="unsupported_coverage_format",
            )
    if fmt not in {"coverage_xml", "cobertura", "lcov"}:
        raise CoverageError(
            f"Unsupported coverage format {requested_format!r}.",
            code="unsupported_coverage_format",
        )
    if fmt == "lcov":
        return _parse_lcov(text)
    return _parse_xml(text, fmt)


def _parse_xml(text: str, fmt: str) -> ParsedCoverage:
    lowered = text.lower()
    if "<!doctype" in lowered or "<!entity" in lowered:
        raise CoverageError(
            "DTD and entity declarations are not allowed in coverage XML."
        )
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise CoverageError("Coverage XML is malformed.") from exc
    if _local_name(root.tag) != "coverage":
        raise CoverageError("The XML root is not a Cobertura/coverage report.")

    warnings: list[str] = []
    files: dict[str, ParsedFile] = {}
    line_records = 0
    for element in root.iter():
        if _local_name(element.tag) != "class":
            continue
        filename = element.attrib.get("filename")
        if not filename:
            continue
        parsed = files.setdefault(filename.replace("\\", "/"), ParsedFile(filename.replace("\\", "/")))
        lines_element = next(
            (child for child in element if _local_name(child.tag) == "lines"), None
        )
        if lines_element is None:
            continue
        for line_element in lines_element:
            if _local_name(line_element.tag) != "line":
                continue
            line_records += 1
            if line_records > MAX_COVERAGE_LINES:
                raise CoverageError("Coverage report exceeds the line-record limit.")
            try:
                number = int(line_element.attrib.get("number", ""))
            except ValueError:
                _warn(warnings, f"Ignored a line with an invalid number in {filename}.")
                continue
            if number < 1:
                _warn(warnings, f"Ignored non-positive line {number} in {filename}.")
                continue
            hits_raw = line_element.attrib.get("hits", line_element.attrib.get("count"))
            hits: int | None = None
            if hits_raw is not None:
                try:
                    hits = max(0, int(hits_raw))
                except ValueError:
                    _warn(warnings, f"Ignored invalid hit count at {filename}:{number}.")
            covered_attr = line_element.attrib.get("covered")
            covered = bool(hits and hits > 0) or covered_attr in {"true", "1"}
            branch_covered = branch_total = 0
            condition = line_element.attrib.get("condition-coverage")
            if condition:
                match = _CONDITION.search(condition)
                if match:
                    branch_covered = int(match.group(2))
                    branch_total = int(match.group(3))
            existing = parsed.lines.get(number)
            if existing is None:
                parsed.lines[number] = ParsedLine(
                    line=number,
                    hits=hits,
                    covered=covered,
                    branch_covered=branch_covered,
                    branch_total=branch_total,
                )
            else:
                if hits is not None:
                    existing.hits = max(existing.hits or 0, hits)
                existing.covered = existing.covered or covered
                existing.branch_covered = max(existing.branch_covered, branch_covered)
                existing.branch_total = max(existing.branch_total, branch_total)
                _warn(warnings, f"Merged duplicate line {filename}:{number}.")
        if len(files) > MAX_COVERAGE_FILES:
            raise CoverageError("Coverage report exceeds the file limit.")

    if not files:
        return ParsedCoverage(format=fmt, files=[], warnings=warnings)
    for item in files.values():
        item.branch_covered = sum(line.branch_covered for line in item.lines.values())
        item.branch_total = sum(line.branch_total for line in item.lines.values())
    line_rate = None
    try:
        raw_rate = root.attrib.get("line-rate")
        if raw_rate is not None:
            line_rate = float(raw_rate)
    except ValueError:
        line_rate = None
    timestamp = root.attrib.get("timestamp")
    return ParsedCoverage(
        format="cobertura" if fmt == "cobertura" else "coverage_xml",
        files=sorted(files.values(), key=lambda item: item.path.casefold()),
        warnings=warnings,
        report_timestamp=timestamp,
        declared_line_rate=line_rate,
    )


def _parse_lcov(text: str) -> ParsedCoverage:
    files: dict[str, ParsedFile] = {}
    warnings: list[str] = []
    current: ParsedFile | None = None
    line_records = 0
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("SF:"):
            path = line[3:].strip().replace("\\", "/")
            if not path:
                _warn(warnings, "Ignored an LCOV record with an empty source path.")
                current = None
                continue
            current = files.setdefault(path, ParsedFile(path=path))
            continue
        if line == "end_of_record":
            current = None
            continue
        if current is None:
            continue
        if line.startswith("DA:"):
            line_records += 1
            if line_records > MAX_COVERAGE_LINES:
                raise CoverageError("Coverage report exceeds the line-record limit.")
            parts = line[3:].split(",")
            if len(parts) < 2:
                _warn(warnings, f"Ignored malformed LCOV DA record for {current.path}.")
                continue
            try:
                number = int(parts[0])
                hits = max(0, int(parts[1]))
            except ValueError:
                _warn(warnings, f"Ignored malformed LCOV DA record for {current.path}.")
                continue
            if number < 1:
                _warn(warnings, f"Ignored non-positive LCOV line {number} in {current.path}.")
                continue
            existing = current.lines.get(number)
            if existing is None:
                current.lines[number] = ParsedLine(number, hits, hits > 0)
            else:
                existing.hits = max(existing.hits or 0, hits)
                existing.covered = existing.covered or hits > 0
                _warn(warnings, f"Merged duplicate LCOV line {current.path}:{number}.")
        elif line.startswith("BRF:"):
            try:
                current.branch_total = max(current.branch_total, int(line[4:]))
            except ValueError:
                pass
        elif line.startswith("BRH:"):
            try:
                current.branch_covered = max(current.branch_covered, int(line[4:]))
            except ValueError:
                pass
        elif line.startswith(("FN:", "FNDA:", "LF:", "LH:", "TN:", "VER:")):
            continue
        elif line.startswith(("BRDA:", "FNF:", "FNH:")):
            continue
        else:
            _warn(warnings, f"Ignored unrecognized LCOV record {line[:40]!r}.")
    if len(files) > MAX_COVERAGE_FILES:
        raise CoverageError("Coverage report exceeds the file limit.")
    return ParsedCoverage(
        format="lcov",
        files=sorted(files.values(), key=lambda item: item.path.casefold()),
        warnings=warnings,
    )


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _warn(warnings: list[str], message: str) -> None:
    if len(warnings) < MAX_COVERAGE_WARNINGS and message not in warnings:
        warnings.append(message)

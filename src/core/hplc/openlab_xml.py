from __future__ import annotations

import math
import re
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET


IDENTITY_BOUNDARY = "unassigned_manual_mapping_required"


def _parse_result_set_context(result_set_dir: Path) -> dict[str, Any]:
    acaml_files = sorted(result_set_dir.glob("*.acaml"))
    if not acaml_files:
        return {
            "processing_method": "",
            "sequence_name": "",
            "sequence_file": "",
            "result_name": "",
            "instrument_modules": "",
            "injections_by_raw_file": {},
            "sample_setups": {},
            "signals": {},
        }
    root = ET.parse(acaml_files[0]).getroot()

    sequence_name = ""
    sequence_file = ""
    result_name = ""
    sample_contexts = _first_descendant(root, "SampleContexts")
    if sample_contexts is not None:
        setup_context = next(iter(_direct_local(sample_contexts, "Setup")), None)
        result_context = next(iter(_direct_local(sample_contexts, "MeasData")), None)
        if setup_context is not None:
            ident = next(iter(_direct_local(setup_context, "IdentParam")), None)
            if ident is not None:
                sequence_name = _text_of_direct(ident, "Name")
            binary = next(iter(_direct_local(setup_context, "BinaryData")), None)
            if binary is not None:
                for data_item in _direct_local(binary, "DataItem"):
                    candidate = _text_of_direct(data_item, "Name")
                    if candidate.casefold().endswith(".sqx"):
                        sequence_file = candidate
                        break
        if result_context is not None:
            ident = next(iter(_direct_local(result_context, "IdentParam")), None)
            if ident is not None:
                result_name = _text_of_direct(ident, "Name")

    injections_by_raw_file: dict[str, dict[str, Any]] = {}
    for element in _iter_local(root, "InjectionMetaData"):
        info = dict(element.attrib)
        order = _first_descendant(element, "SampleOrderNumber")
        if order is not None:
            info["SampleOrderNumber"] = order.get("val")
        raw_file = info.get("RawDataFileName")
        if raw_file:
            injections_by_raw_file[str(raw_file)] = info

    sample_setups: dict[str, dict[str, Any]] = {}
    for setup in _iter_local(root, "Setup"):
        setup_id = setup.get("id")
        if not setup_id:
            continue
        volume = _first_descendant(setup, "InjectionVolume")
        sample_setups[setup_id] = {
            "injection_volume_ul": _float_attr(volume, "val"),
            "vial_position": _text_of_first(setup, "VialNumber"),
            "sample_name": _text_of_first(setup, "Name"),
        }

    signals: dict[str, dict[str, Any]] = {}
    for signal in _iter_local(root, "Signal"):
        signal_id = signal.get("id")
        if not signal_id:
            continue
        signals[signal_id] = {
            "name": _text_of_direct(signal, "Name"),
            "description": _text_of_direct(signal, "Description"),
            "type": _text_of_direct(signal, "Type"),
            "trace_id": _text_of_direct(signal, "TraceID"),
            "detector": _text_of_direct(signal, "DetectorName"),
        }

    method_names = [
        _text_of_direct(method, "Name")
        for method in _iter_local(root, "Method")
        if _text_of_direct(method, "Name")
    ]
    module_parts: list[str] = []
    for module in _iter_local(root, "Module"):
        module_type = _text_of_direct(module, "Type")
        part_no = _text_of_direct(module, "PartNo")
        serial = _text_of_direct(module, "SerialNo")
        name = _text_of_direct(module, "Name")
        rendered = "/".join(part for part in (module_type or name, part_no, serial) if part)
        if rendered:
            module_parts.append(rendered)

    return {
        "processing_method": method_names[0] if method_names else "",
        "sequence_name": sequence_name,
        "sequence_file": sequence_file,
        "result_name": result_name,
        "instrument_modules": "; ".join(dict.fromkeys(module_parts)),
        "injections_by_raw_file": injections_by_raw_file,
        "sample_setups": sample_setups,
        "signals": signals,
    }


def _parse_rx_result(rx_path: Path, context: dict[str, Any]) -> dict[str, Any]:
    if not rx_path.is_file():
        return {"peaks": [], "state": "missing_rx", "warning": "配套 .rx 结果文件缺失"}
    with zipfile.ZipFile(rx_path) as archive:
        try:
            xml_bytes = archive.read("Base/InjectionACAML")
        except KeyError as exc:
            raise ValueError(f"{rx_path.name} does not contain Base/InjectionACAML") from exc
    root = ET.fromstring(xml_bytes)
    result = next(iter(_iter_local(root, "Result")), None)
    if result is None:
        return {"peaks": [], "state": "missing_result", "warning": "配套 .rx 中没有 Result 节点"}

    peaks: list[dict[str, Any]] = []
    signal_peak_groups: dict[tuple[str, str | int], list[dict[str, Any]]] = {}
    for signal_result_index, signal_result in enumerate(
        _direct_local(result, "SignalResult")
    ):
        signal_ref = _first_descendant(signal_result, "Signal_ID")
        signal_id = signal_ref.get("id") if signal_ref is not None else ""
        signal_info = context["signals"].get(signal_id, {})
        signal_type = str(signal_info.get("type") or "")
        signal_peaks = list(_direct_local(signal_result, "Peak"))
        if signal_type and signal_type.casefold() != "chromatogram":
            continue
        group_key: tuple[str, str | int] = (
            ("signal_id", signal_id)
            if signal_id
            else ("signal_result", signal_result_index)
        )
        parsed_signal_peaks = signal_peak_groups.setdefault(group_key, [])
        parsed_signal_peaks.extend(
            _peak_record(peak, signal_info, 0) for peak in signal_peaks
        )

    for parsed_signal_peaks in signal_peak_groups.values():
        parsed_signal_peaks.sort(key=_vendor_peak_retention_order)
        for ordinal, peak_record in enumerate(parsed_signal_peaks, start=1):
            peak_record["peak_ordinal"] = ordinal
            peaks.append(peak_record)

    status_items: list[str] = []
    state = _text_of_first(result, "TransformationChainState") or "not_recorded"
    for item in _iter_local(result, "ProcessingStatusItem"):
        category = _text_of_direct(item, "Category")
        item_state = _text_of_direct(item, "TransformationState")
        message = _text_of_direct(item, "Message")
        status_items.append(": ".join(part for part in (category, item_state, message) if part))
    return {
        "peaks": peaks,
        "state": state,
        "warning": " | ".join(status_items),
    }


def _parse_optional_rx_result(
    rx_path: Path,
    context: dict[str, Any],
) -> dict[str, Any]:
    """Read optional vendor results without blocking independent raw .dx decoding."""
    try:
        return _parse_rx_result(rx_path, context)
    except (OSError, ValueError, zipfile.BadZipFile, ET.ParseError) as exc:
        return {
            "peaks": [],
            "state": "vendor_result_unreadable",
            "warning": f"配套 .rx 厂商对照不可读：{type(exc).__name__}: {exc}",
        }


def _peak_record(peak: ET.Element, signal_info: dict[str, Any], ordinal: int) -> dict[str, Any]:
    return {
        "signal_name": str(signal_info.get("name") or ""),
        "signal_description": str(signal_info.get("description") or ""),
        "peak_ordinal": ordinal,
        "retention_time_min": _value(peak, "RetentionTime"),
        "begin_time_min": _value(peak, "BeginTime"),
        "end_time_min": _value(peak, "EndTime"),
        "width_base_min": _value(peak, "WidthBase"),
        "area": _value(peak, "Area"),
        "area_unit": _unit(peak, "Area"),
        "area_percent": _value(peak, "AreaPercent"),
        "height": _value(peak, "Height"),
        "height_unit": _unit(peak, "Height"),
        "height_percent": _value(peak, "HeightPercent"),
        "symmetry": _value(peak, "Symmetry"),
        "peak_type": _text_of_direct(peak, "Type"),
        "baseline_code": _text_of_direct(peak, "BaselineCode").strip(),
        "baseline_start": _value(peak, "BaselineStart"),
        "baseline_end": _value(peak, "BaselineEnd"),
        "baseline_model": _text_of_direct(peak, "BaselineModel"),
        "purity_passed": _bool_text(_text_of_direct(peak, "PurityPassed")),
        "ms_purity_passed": _bool_text(_text_of_direct(peak, "MSPurityPassed")),
        "identity_assignment": IDENTITY_BOUNDARY,
        "manual_check_required": True,
    }


def _vendor_peak_retention_order(peak: dict[str, Any]) -> tuple[float, float, float, float]:
    """Return a chronological key; Python's stable sort preserves exact XML ties."""

    def ordered_number(value: Any) -> float:
        return float(value) if value is not None else math.inf

    return (
        ordered_number(peak.get("retention_time_min")),
        ordered_number(peak.get("begin_time_min")),
        ordered_number(peak.get("end_time_min")),
        ordered_number(peak.get("area")),
    )


def _parse_acquisition_datetime(value: object) -> datetime:
    text = str(value or "").strip()
    if not text:
        raise ValueError("OpenLab manifest does not contain an acquisition date")
    # OpenLab serializes .NET DateTime values with variable fractional-second
    # precision.  The bundled runtime requires exactly six digits when a
    # fraction is present, so pad short values and truncate excess precision
    # while retaining the original UTC offset.
    text = re.sub(
        r"\.(\d+)(?=(?:Z|[+-]\d{2}:\d{2})?$)",
        lambda match: f".{match.group(1)[:6].ljust(6, '0')}",
        text,
    )
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    return datetime.fromisoformat(normalized)


def _resolve_acquisition_datetime(
    *,
    raw_metadata: dict[str, Any],
    raw_file_info: dict[str, Any],
) -> tuple[datetime, str]:
    """Resolve the injection-specific time and retain the .dx local UTC offset."""
    manifest_time = _parse_acquisition_datetime(raw_metadata.get("date"))
    result_set_value = str(raw_file_info.get("InjectionAcqDateTime") or "").strip()
    if not result_set_value:
        return manifest_time, "dx_injection_acmd.RunDateTime"
    injection_time = _parse_acquisition_datetime(result_set_value)
    if manifest_time.tzinfo is not None:
        if injection_time.tzinfo is None:
            injection_time = injection_time.replace(tzinfo=manifest_time.tzinfo)
        else:
            injection_time = injection_time.astimezone(manifest_time.tzinfo)
    return injection_time, "result_set_acaml.InjectionMetaData.InjectionAcqDateTime"


def _relative_text(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.name


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _iter_local(element: ET.Element, name: str):
    return (item for item in element.iter() if _local_name(item.tag) == name)


def _direct_local(element: ET.Element, name: str):
    return (item for item in list(element) if _local_name(item.tag) == name)


def _first_descendant(element: ET.Element, name: str) -> ET.Element | None:
    return next(iter(_iter_local(element, name)), None)


def _text_of_first(element: ET.Element, name: str) -> str:
    item = _first_descendant(element, name)
    return (item.text or "").strip() if item is not None else ""


def _text_of_direct(element: ET.Element, name: str) -> str:
    item = next(iter(_direct_local(element, name)), None)
    return (item.text or "").strip() if item is not None else ""


def _float_attr(element: ET.Element | None, attr: str) -> float | None:
    if element is None:
        return None
    return _finite_float(element.get(attr))


def _value(element: ET.Element, name: str) -> float | None:
    return _float_attr(next(iter(_direct_local(element, name)), None), "val")


def _unit(element: ET.Element, name: str) -> str:
    item = next(iter(_direct_local(element, name)), None)
    return str(item.get("unit") or "") if item is not None else ""


def _finite_float(value: object) -> float | None:
    try:
        result = float(str(value))
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _as_int(value: object) -> int | None:
    number = _finite_float(value)
    return int(number) if number is not None else None


def _bool_text(value: str) -> bool | None:
    normalized = value.strip().casefold()
    if normalized == "true":
        return True
    if normalized == "false":
        return False
    return None


def _excel_column(index: int) -> str:
    if index <= 0:
        raise ValueError("Excel column index must be positive")
    letters = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters

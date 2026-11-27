from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from src.core.file_utils import (
    ensure_safe_output_file_target,
    lexical_absolute_path,
)


_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def _validate_workbook_builder_inputs(project_root: Path, node_exe: Path) -> Path:
    resolved_node = node_exe.resolve()
    if not resolved_node.is_file():
        raise FileNotFoundError(f"Node.js executable does not exist: {resolved_node}")
    builder_source = project_root / "scripts" / "data_types" / "hplc_lc" / "build_openlab_workbook.mjs"
    if not builder_source.is_file():
        raise FileNotFoundError(f"OpenLab workbook builder is missing: {builder_source}")
    return builder_source.resolve()


def _build_workbook_plan(
    dataset: dict[str, Any],
    summary_workbook_path: Path,
) -> dict[str, Any]:
    if dataset.get("analysis"):
        return {
            "summary_workbook": summary_workbook_path.name,
            "batch_directory": "",
            "batch_workbooks": [],
            "analysis_sheet_names": [
                "样品结果",
                "峰明细",
                "数据处理记录",
                "排除数据",
                "重打分组明细",
                "待人工复核",
                "分析参数",
            ],
            "excel_includes_raw_signals": False,
            "raw_signal_handling": (
                "decoded and validated in the processed audit dataset; intentionally omitted "
                "from the compact analysis workbook"
            ),
        }
    batch_names = list(
        dict.fromkeys(
            str(item.get("batch_folder") or "未命名批次")
            for item in dataset.get("injections", [])
        )
    )
    batch_directory = f"{summary_workbook_path.stem}_批次工作簿"
    batch_workbooks: list[dict[str, Any]] = []
    for index, batch_name in enumerate(batch_names, start=1):
        batch_id = f"B{index:02d}"
        filename = f"{batch_id}_{_safe_filename_component(batch_name)}.xlsx"
        result_set_ids = [
            str(item["result_set_id"])
            for item in dataset.get("result_sets", [])
            if str(item.get("batch_folder") or "") == batch_name
        ]
        injection_ids = [
            str(item["injection_id"])
            for item in dataset.get("injections", [])
            if str(item.get("batch_folder") or "") == batch_name
        ]
        batch_workbooks.append(
            {
                "batch_id": batch_id,
                "batch_folder": batch_name,
                "filename": filename,
                "relative_path": (Path(batch_directory) / filename).as_posix(),
                "result_set_ids": result_set_ids,
                "injection_ids": injection_ids,
            }
        )
    return {
        "summary_workbook": summary_workbook_path.name,
        "batch_directory": batch_directory,
        "batch_workbooks": batch_workbooks,
        "excel_includes_raw_signals": False,
        "raw_signal_handling": (
            "decoded and validated in the processed dataset; intentionally omitted "
            "from user-facing Excel workbooks"
        ),
    }


def _safe_filename_component(value: str, *, max_length: int = 80) -> str:
    cleaned = _INVALID_FILENAME_CHARS.sub("_", str(value))
    cleaned = re.sub(r"\s+", " ", cleaned).strip().rstrip(". ")
    cleaned = cleaned[:max_length].rstrip(". ")
    return cleaned or "未命名批次"


def _planned_workbook_paths(
    output_root: Path,
    summary_workbook_path: Path,
    workbook_plan: dict[str, Any],
) -> list[Path]:
    planned = [lexical_absolute_path(summary_workbook_path)]
    for item in workbook_plan.get("batch_workbooks", []):
        relative_path = Path(str(item.get("relative_path") or ""))
        if not str(relative_path) or relative_path.is_absolute() or ".." in relative_path.parts:
            raise ValueError(f"Invalid planned batch workbook path: {relative_path}")
        planned.append(lexical_absolute_path(output_root / relative_path))
    return planned


def _run_workbook_builder(
    *,
    project_root: Path,
    node_exe: Path,
    builder_workdir: Path,
    builder_copy_path: Path,
    dataset_path: Path,
    workbook_path: Path,
    previews_dir: Path,
    verification_path: Path,
    log_path: Path,
) -> None:
    builder_source = _validate_workbook_builder_inputs(project_root, node_exe)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    resolved_node = node_exe.resolve()
    builder_copy = ensure_safe_output_file_target(
        builder_copy_path,
        output_root=builder_workdir.parent,
    )
    if builder_copy.resolve() == builder_source.resolve():
        raise ValueError("OpenLab workbook builder source and output copy must be different files")
    builder_copy.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(builder_source, builder_copy)
    command = [
        str(resolved_node),
        str(builder_copy),
        "--input",
        str(dataset_path.resolve()),
        "--output",
        str(workbook_path.resolve()),
        "--preview-dir",
        str(previews_dir.resolve()),
        "--verification",
        str(verification_path.resolve()),
    ]
    completed = subprocess.run(
        command,
        cwd=builder_workdir,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    log_lines = [
        f"exit_code={completed.returncode}",
        "[stdout]",
        completed.stdout,
        "[stderr]",
        completed.stderr,
    ]
    if completed.returncode != 0:
        log_path.write_text("\n".join(log_lines), encoding="utf-8")
        raise RuntimeError(
            "Excel workbook builder failed; see log: "
            f"{log_path}. Last error: {(completed.stderr or completed.stdout)[-1200:]}"
        )
    try:
        payload = json.loads(dataset_path.read_text(encoding="utf-8"))
        built_workbooks = _planned_workbook_paths(
            workbook_path.parent,
            workbook_path,
            payload["workbook_plan"],
        )
        freeze_evidence = {
            str(path.resolve()): _patch_xlsx_top_row_freeze(path)
            for path in built_workbooks
        }
        verification = json.loads(verification_path.read_text(encoding="utf-8"))
        verification["top_row_freeze"] = {
            "implementation": "controlled OOXML compatibility patch after artifact-tool export",
            "reason": "artifact-tool 2.8.6 freezeRows does not serialize worksheet panes",
            "workbooks": freeze_evidence,
        }
        verification_path.write_text(
            json.dumps(verification, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        log_lines.extend(
            [
                "[top_row_freeze]",
                json.dumps(freeze_evidence, ensure_ascii=False),
            ]
        )
    except Exception as exc:
        log_lines.extend(["[top_row_freeze_error]", f"{type(exc).__name__}: {exc}"])
        log_path.write_text("\n".join(log_lines), encoding="utf-8")
        raise RuntimeError(
            "Excel workbook was exported but the required frozen top row could not be verified"
        ) from exc
    log_path.write_text("\n".join(log_lines), encoding="utf-8")


def _patch_xlsx_top_row_freeze(workbook_path: Path) -> dict[str, Any]:
    """Apply and read back a one-row freeze pane without changing workbook data."""
    workbook = workbook_path.resolve()
    if not workbook.is_file() or not zipfile.is_zipfile(workbook):
        raise RuntimeError(f"Workbook is missing or invalid before freeze patch: {workbook}")
    temporary_handle = tempfile.NamedTemporaryFile(
        prefix=f".{workbook.stem}.freeze-",
        suffix=".xlsx",
        dir=workbook.parent,
        delete=False,
    )
    temporary_path = Path(temporary_handle.name)
    temporary_handle.close()
    worksheet_names: list[str] = []
    try:
        with zipfile.ZipFile(workbook, "r") as source, zipfile.ZipFile(
            temporary_path,
            "w",
            allowZip64=True,
        ) as target:
            for info in source.infolist():
                payload = source.read(info.filename)
                if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", info.filename):
                    payload = _freeze_top_row_in_worksheet_xml(payload)
                    worksheet_names.append(info.filename)
                target.writestr(info, payload)
        if not worksheet_names:
            raise RuntimeError("Workbook contains no worksheet XML parts")
        os.replace(temporary_path, workbook)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise
    evidence = _read_xlsx_top_row_freeze(workbook)
    if evidence["worksheet_count"] != len(worksheet_names) or not evidence["all_frozen"]:
        raise RuntimeError(f"Frozen top-row readback failed: {evidence}")
    return evidence


def _freeze_top_row_in_worksheet_xml(payload: bytes) -> bytes:
    for _, namespace in ET.iterparse(BytesIO(payload), events=("start-ns",)):
        prefix, uri = namespace
        try:
            ET.register_namespace(prefix or "", uri)
        except ValueError:
            pass
    root = ET.fromstring(payload)
    namespace_uri = root.tag[1:].split("}", 1)[0] if root.tag.startswith("{") else ""

    def qualified(local_name: str) -> str:
        return f"{{{namespace_uri}}}{local_name}" if namespace_uri else local_name

    sheet_views = root.find(qualified("sheetViews"))
    if sheet_views is None:
        sheet_views = ET.Element(qualified("sheetViews"))
        children = list(root)
        dimension = root.find(qualified("dimension"))
        insert_at = children.index(dimension) + 1 if dimension is not None else 0
        root.insert(insert_at, sheet_views)
    sheet_view = sheet_views.find(qualified("sheetView"))
    if sheet_view is None:
        sheet_view = ET.SubElement(sheet_views, qualified("sheetView"), {"workbookViewId": "0"})
    pane = sheet_view.find(qualified("pane"))
    if pane is None:
        pane = ET.Element(qualified("pane"))
        sheet_view.insert(0, pane)
    pane.attrib.clear()
    pane.attrib.update(
        {
            "ySplit": "1",
            "topLeftCell": "A2",
            "activePane": "bottomLeft",
            "state": "frozen",
        }
    )
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _read_xlsx_top_row_freeze(workbook_path: Path) -> dict[str, Any]:
    frozen: list[str] = []
    worksheets: list[str] = []
    with zipfile.ZipFile(workbook_path, "r") as archive:
        for name in archive.namelist():
            if not re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name):
                continue
            worksheets.append(name)
            root = ET.fromstring(archive.read(name))
            namespace_uri = root.tag[1:].split("}", 1)[0] if root.tag.startswith("{") else ""
            prefix = f"{{{namespace_uri}}}" if namespace_uri else ""
            pane = root.find(f"{prefix}sheetViews/{prefix}sheetView/{prefix}pane")
            if (
                pane is not None
                and pane.get("state") == "frozen"
                and pane.get("ySplit") == "1"
                and pane.get("topLeftCell") == "A2"
            ):
                frozen.append(name)
    return {
        "worksheet_count": len(worksheets),
        "frozen_top_row_count": len(frozen),
        "all_frozen": bool(worksheets) and len(frozen) == len(worksheets),
        "worksheet_parts": worksheets,
    }


def _metadata_payload(
    dataset: dict[str, Any],
    workbook_paths: list[Path],
    output_root: Path,
    dataset_path: Path,
    verification_path: Path,
) -> dict[str, Any]:
    relative_workbooks = [
        path.resolve().relative_to(output_root.resolve()).as_posix()
        for path in workbook_paths
    ]
    analysis = dataset.get("analysis") or {}
    algorithm_provenance = dict(dataset["library_provenance"])
    if analysis.get("analysis_version"):
        vendor_reprocessing = algorithm_provenance.get("vendor_reprocessing")
        algorithm_provenance["peak_integration"] = {
            "name": "Agilent OpenLab vendor integration",
            "analysis_version": analysis["analysis_version"],
            "vendor_method_required": bool(vendor_reprocessing),
            "source_priority": (
                "Agilent Processing Server complete-PMX reprocessed .rx"
                if vendor_reprocessing
                else "successful stored Agilent .rx only"
            ),
            "vendor_results_role": (
                "sole target source after explicit complete-PMX vendor reprocessing"
                if vendor_reprocessing
                else "sole target source when stored result is successful"
            ),
            "native_fallback_removed": True,
        }
    return {
        "dataset_id": f"hplc_openlab_{dataset['cutoff_date'].replace('-', '')}_plus",
        "data_type": dataset["data_type"],
        "processor_name": dataset["processor_name"],
        "processing_status": (
            "processed_to_compact_analysis_excel_no_plot"
            if dataset.get("analysis")
            else "processed_to_split_excel_no_plot"
        ),
        "source_root_name": dataset["source_root_name"],
        "cutoff_date": dataset["cutoff_date"],
        "processed_workbook": relative_workbooks[0],
        "processed_workbooks": relative_workbooks,
        "excel_output_layout": dataset["workbook_plan"],
        "processed_dataset": dataset_path.name,
        "verification_report": verification_path.name,
        "manual_check_required": True,
        "manual_check_items": [
            "目标峰使用用户提供的RT窗口候选映射，化学身份及峰积分边界仍需人工复核",
            "转化率、选择性、产率和回收率依据用户提供标曲与稀释倍数计算，属于待复核候选结果",
            "请优先复核待人工复核工作表、重打分组、同批次C₀及原厂结果可用性提示",
            "原始色谱信号已完整解码并保存在审计数据集中，但按用户要求不放入简化 Excel",
        ],
        "forbidden_claims": dataset["scientific_boundary"]["forbidden_outputs"],
        "key_results": {
            "decode": dataset["summary"],
            "analysis": analysis.get("summary", {}),
        },
        "algorithm_provenance": algorithm_provenance,
    }


def _summary_markdown(
    dataset: dict[str, Any],
    workbook_paths: list[Path],
    output_root: Path,
) -> str:
    summary = dataset["summary"]
    analysis_summary = dataset.get("analysis", {}).get("summary", {})
    vendor_reprocessing = dataset.get("library_provenance", {}).get("vendor_reprocessing")
    relative_workbooks = [
        path.resolve().relative_to(output_root.resolve()).as_posix()
        for path in workbook_paths
    ]
    return "\n".join(
        [
            "# Agilent OpenLab HPLC Raw Data Processing Summary",
            "",
            f"- Cutoff (inclusive): `{summary['cutoff_date']}`",
            f"- Selected injections: `{summary['selected_injection_count']}`",
            f"- Result sets: `{summary['result_set_count']}`",
            f"- Batches: `{summary['batch_count']}`",
            f"- Vendor peaks retained for validation: `{summary['peak_count']}`",
            f"- Agilent Processing Server reprocessed: `{'yes' if vendor_reprocessing else 'no'}`",
            f"- Raw signal points: `{summary['signal_point_count']}`",
            f"- Vendor-result unavailable injections: `{analysis_summary.get('vendor_result_unavailable_injection_count', 0)}`",
            f"- Final sample rows: `{analysis_summary.get('final_sample_row_count', 0)}`",
            f"- Manual-review items: `{analysis_summary.get('manual_review_item_count', 0)}`",
            f"- Excel workbooks: `{len(relative_workbooks)}`",
            f"- Summary workbook: `{relative_workbooks[0]}`",
            *[f"- Batch workbook: `{path}`" for path in relative_workbooks[1:]],
            "- Raw signal points in Excel: `no` (retained in the processed audit dataset)",
            "- Plots created: `no`",
            "- Candidate conversion/selectivity/yield calculations: `yes` (user-supplied RT mapping/calibration; manual review required)",
            "- Automatic final chemical or mechanistic claims: `no`",
            "",
        ]
    )

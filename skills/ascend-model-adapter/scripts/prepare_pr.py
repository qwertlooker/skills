#!/usr/bin/env python3
"""Assemble a clean Ascend ModelZoo ACL candidate and prepare PR materials.

Enforces strict separation between internal adaptation records (S0-S4, worklog,
NPU_ADAPTATION.md, ACCEPTANCE_PLAN.md, private paths) and public PR deliverables
(README.md, scripts, ModeList.md, PR_DESCRIPTION.md).
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from delivery import check_candidate, public_text_findings

EXCLUDED_DIRS = {
    ".ascend-adaptation",
    ".codex-reference",
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "upstream",
    "cache",
    ".cache",
    "outputs",
    "logs",
    "datasets",
    "weights",
    "checkpoints",
    "prof_out",
    "tmp",
}

EXCLUDED_FILES = {
    "NPU_ADAPTATION.md",
    "ACCEPTANCE_PLAN.md",
    "README_old.md",
    "PR_DESCRIPTION.md",
    "public-facts.json",
    "publication-provenance.json",
    "candidate-files.json",
    "delivery-report.json",
    "worklog.json",
    "worklog.lock",
    ".DS_Store",
    "Thumbs.db",
}

EXCLUDED_SUFFIXES = {
    ".log",
    ".onnx",
    ".om",
    ".pth",
    ".pt",
    ".bin",
    ".safetensors",
    ".ckpt",
    ".pyc",
    ".pyo",
    ".tar",
    ".gz",
    ".zip",
    ".whl",
}

PRIVATE_PATH_PATTERN = re.compile(
    r"(?:^|\s)(?:/tmp/|/home/|/root/|/Users/|[A-Za-z]:\\|\.ascend-adaptation/)",
    re.I,
)

SCRIPTS_DIR = Path(__file__).resolve().parent


def atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    try:
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def should_exclude(rel_path: Path, extra_excludes: list[str]) -> bool:
    for part in rel_path.parts[:-1]:
        if part in EXCLUDED_DIRS:
            return True
    name = rel_path.name
    if name in EXCLUDED_FILES or name in EXCLUDED_DIRS:
        return True
    if rel_path.suffix.lower() in EXCLUDED_SUFFIXES:
        return True
    posix = rel_path.as_posix()
    for pattern in extra_excludes:
        if fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(posix, pattern):
            return True
    return False


def collect_candidate_files(
    source_dir: Path, extra_excludes: list[str]
) -> list[Path]:
    files: list[Path] = []
    for path in sorted(source_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(source_dir)
        if not should_exclude(rel, extra_excludes):
            files.append(rel)
    return files


def assemble_candidate(
    source_dir: Path,
    target_dir: Path,
    files: list[Path],
    force: bool,
    dry_run: bool,
) -> list[Path]:
    if target_dir.exists() and any(target_dir.iterdir()) and not force:
        raise FileExistsError(
            f"target directory already exists and is non-empty: {target_dir} (pass --force to replace)"
        )
    if dry_run:
        return files
    if target_dir.exists() and force:
        shutil.rmtree(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    for rel in files:
        dest = target_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_dir / rel, dest)
    return files


def _increment_header_count(text: str, pattern: str) -> tuple[str, int | None]:
    match = re.search(pattern, text)
    if not match:
        return text, None
    old_val = int(match.group(1))
    new_val = old_val + 1
    start, end = match.span(1)
    updated = text[:start] + str(new_val) + text[end:]
    return updated, new_val


def update_modelist(
    repo_dir: Path,
    target_path: str,
    model_name: str,
    dry_run: bool = False,
    model_desc: str = "",
) -> tuple[bool, str]:
    modelist = repo_dir / "ACL_PyTorch" / "ModeList.md"
    if not modelist.exists():
        return False, f"ModeList.md not found at {modelist}"

    text = modelist.read_text(encoding="utf-8")
    norm_target = target_path.strip("/").replace("\\", "/")
    rel_link = (
        norm_target[len("ACL_PyTorch/") :]
        if norm_target.startswith("ACL_PyTorch/")
        else norm_target
    )
    folder_name = Path(rel_link).name

    if (
        f"({rel_link})" in text
        or f"({norm_target})" in text
        or f"[{folder_name}]({rel_link})" in text
        or f"[{model_name}](" in text
    ):
        return False, f"{model_name} ({rel_link}) is already listed in ModeList.md"

    parts = rel_link.split("/")
    category = parts[1] if len(parts) >= 3 and parts[0] in {"built-in", "contrib"} else ""

    lines = text.splitlines()
    insert_idx: int | None = None
    template_row = ""

    if category:
        cat_marker = f"built-in/{category}/"
        for idx, line in enumerate(lines):
            if line.startswith("| ") and cat_marker in line:
                insert_idx = idx + 1
                template_row = line

    if insert_idx is None:
        for idx, line in enumerate(lines):
            if line.startswith("| ") and "](" in line:
                insert_idx = idx + 1
                template_row = line

    if insert_idx is None:
        return False, "No markdown table rows found in ModeList.md"

    col_count = max(1, template_row.count("|") - 1)
    desc = model_desc.strip() or f"{model_name} Ascend NPU 推理适配"
    if col_count == 1:
        new_row = f"| [{folder_name}]({rel_link}) |"
    elif col_count == 2:
        col1 = category or model_name
        new_row = f"| {col1} | [{folder_name}]({rel_link}) |"
    elif col_count == 3:
        # Standard ModelZoo ModeList.md format: | 模型名称 | 文件夹名 | 简介 |
        new_row = f"| {model_name} | [{folder_name}]({rel_link}) | {desc} |"
    else:
        cells = [model_name, f"[{folder_name}]({rel_link})", desc] + ["-"] * (col_count - 3)
        new_row = "| " + " | ".join(cells) + " |"

    lines.insert(insert_idx, new_row)
    updated = "\n".join(lines) + ("\n" if text.endswith("\n") else "")

    if not dry_run:
        atomic_write(modelist, updated)
    return True, f"Updated ModeList.md (inserted row for {model_name}; header counts unchanged)"


def load_worklog(
    worklog_path: Path | None, workspace: Path | None, project_id: str | None
) -> tuple[dict | None, Path | None]:
    if worklog_path is not None:
        if not worklog_path.is_file():
            raise FileNotFoundError(f"worklog does not exist: {worklog_path}")
        return json.loads(worklog_path.read_text(encoding="utf-8")), worklog_path
    if workspace is not None and project_id is not None:
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", project_id).strip("-._")
        candidate = workspace.resolve() / ".ascend-adaptation" / slug / "worklog.json"
        if not candidate.is_file():
            raise FileNotFoundError(f"worklog does not exist: {candidate}")
        return json.loads(candidate.read_text(encoding="utf-8")), candidate
    return None, None


def _latest_evidence(worklog: dict | None, types: tuple[str, ...]) -> dict | None:
    if not worklog:
        return None
    matches = [
        item
        for item in worklog.get("evidence", [])
        if item.get("type") in types and item.get("exit_code") == 0
    ]
    return matches[-1] if matches else None


def _sanitize_public_cell(text: str, max_len: int = 100) -> str:
    cleaned = " ".join(text.split()).replace("|", "\\|")
    if public_text_findings(cleaned, "cell") or PRIVATE_PATH_PATTERN.search(cleaned):
        return "详见 README 实测记录"
    if len(cleaned) > max_len:
        return cleaned[: max_len - 3] + "..."
    return cleaned


def detect_copyleft_license(upstream_dir: Path | None) -> str | None:
    if upstream_dir is None or not upstream_dir.is_dir():
        return None
    for name in ("LICENSE", "LICENSE.txt", "LICENSE.md", "COPYING", "setup.py", "pyproject.toml"):
        candidate = upstream_dir / name
        if not candidate.is_file():
            continue
        snippet = candidate.read_text(encoding="utf-8", errors="ignore")[:4000]
        if re.search(r"AFFERO\s+GENERAL\s+PUBLIC\s+LICENSE|\bAGPL", snippet, re.I):
            return f"AGPL detected in {name}"
        if re.search(r"GNU\s+GENERAL\s+PUBLIC\s+LICENSE|\bGPLv[23]|\bGPL-[23]", snippet, re.I):
            return f"GPL detected in {name}"
    return None


def _public_value(raw: object, fallback: str = "待补充") -> str:
    text = str(raw or "").strip()
    if not text or text.lower() in {"unconfirmed", "undecided", "none", "null"}:
        return fallback
    return text


def generate_pr_description(
    model_name: str,
    target_path: str,
    candidate_files: list[Path],
    worklog: dict | None,
    checks_passed: bool | None,
    modelist_updated: bool,
) -> str:
    """Build a public, ModelZoo-ready PR description with zero internal process jargon."""
    model_url = _public_value(worklog.get("model_url") if worklog else None)
    source_rev = _public_value(worklog.get("source_revision") if worklog else None)
    checkpoint = _public_value(worklog.get("checkpoint") if worklog else None)
    route = _public_value(worklog.get("route") if worklog else None)
    hardware = _public_value(
        worklog.get("hardware_model") if worklog else None,
        fallback="待 NPU 实测确认",
    )
    patch_required = bool(worklog.get("patch_required")) if worklog else False

    row_specs = [
        (
            "上游代码与补丁检查",
            ("patch_check",) if patch_required else ("patch_check", "static_check"),
        ),
        ("依赖与脚本接口检查", ("static_check", "dependency_smoke")),
        ("模型导出/转换或服务启动", ("atc_compile", "onnx_check", "service_smoke")),
        ("Ascend NPU 单样例推理", ("functional_inference", "npu_inference")),
        ("Ascend NPU 精度评测", ("npu_accuracy", "comparison_report")),
        ("Ascend NPU 性能评测（3次中位数）", ("npu_performance",)),
        ("Ascend NPU 性能优化回归", ("perf_optimization",)),
        ("独立干净目录复现", ("clean_room_replay",)),
    ]

    self_test_lines = [
        "| 测试项 | 执行命令 / 环境 | 结果 | 备注 |",
        "|---|---|---|---|",
    ]
    for label, ev_types in row_specs:
        ev = _latest_evidence(worklog, ev_types)
        if ev is None:
            self_test_lines.append(f"| {label} | 待补充 | 待验证 | - |")
        else:
            cmd = _sanitize_public_cell(str(ev.get("command", "")), 72)
            env = _sanitize_public_cell(str(ev.get("environment", "")), 40)
            cmd_env = f"`{cmd}`" + (f" ({env})" if env and env != "详见 README 实测记录" else "")
            claim = _sanitize_public_cell(str(ev.get("claim", "通过")), 64)
            self_test_lines.append(f"| {label} | {cmd_env} | PASS | {claim} |")

    file_bullets = "\n".join(
        f"- `{target_path.rstrip('/')}/{rel.as_posix()}`" for rel in candidate_files
    )
    if modelist_updated:
        file_bullets += "\n- `ACL_PyTorch/ModeList.md`"

    has_acc = _latest_evidence(worklog, ("npu_accuracy",)) is not None
    has_perf = _latest_evidence(worklog, ("npu_performance",)) is not None
    has_opt = _latest_evidence(worklog, ("perf_optimization",)) is not None
    has_replay = _latest_evidence(worklog, ("clean_room_replay",)) is not None
    mark = lambda ok: "x" if ok else " "

    return (
        f"# Add {model_name} Ascend NPU Inference Adaptation\n\n"
        f"## Motivation\n\n"
        f"将 `{model_name}` 适配至昇腾 Ascend NPU 并合入 `ModelZoo-PyTorch`，提供可复现的推理指导、评测脚本与性能优化配置。\n\n"
        f"- 上游仓库：{model_url}\n"
        f"- 固定版本：`{source_rev}`\n"
        f"- 权重/Checkpoint：`{checkpoint}`\n"
        f"- 推理路线：`{route}`\n"
        f"- 实测硬件：`{hardware}`\n\n"
        f"## Modification\n\n"
        f"新增/更新以下 ModelZoo 交付文件：\n\n"
        f"{file_bullets}\n\n"
        f"## Self-test\n\n"
        + "\n".join(self_test_lines)
        + "\n\n"
        f"## BC-breaking\n\n"
        f"- 否。本次变更为独立模型目录新增/更新，不影响仓库中已有模型。\n\n"
        f"## Checklist\n\n"
        f"- [{mark(has_acc and has_perf)}] 已完成 Ascend NPU 完整精度评测与 3 次独立性能测速（中位数）\n"
        f"- [{mark(has_opt)}] 已完成 Ascend NPU 性能优化并验证精度无回归\n"
        f"- [{mark(bool(checks_passed))}] 已通过 README 自包含检查、公网链接核对与静态代码检查\n"
        f"- [{mark(has_replay)}] 已从独立干净目录按 README 步骤完整复现\n"
        f"- [{mark(modelist_updated)}] 已在 `ACL_PyTorch/ModeList.md` 表格中添加本模型条目\n"
    )


def run_pre_pr_checks(
    repo_dir: Path, target_path: str, pr_desc_text: str
) -> tuple[bool, list[str]]:
    target_dir = repo_dir / target_path
    messages: list[str] = []
    all_ok = True

    boundary_findings = check_candidate(target_dir)
    if boundary_findings:
        all_ok = False
        messages.append(
            "[FAIL] delivery.py boundary check (candidate):\n"
            + "\n".join(f"  - {item}" for item in boundary_findings)
        )
    else:
        messages.append("[PASS] delivery.py boundary check (candidate)")

    pr_desc_findings = public_text_findings(pr_desc_text, "PR_DESCRIPTION.md")
    if pr_desc_findings:
        all_ok = False
        messages.append(
            "[FAIL] delivery.py boundary check (PR_DESCRIPTION.md):\n"
            + "\n".join(f"  - {item}" for item in pr_desc_findings)
        )
    else:
        messages.append("[PASS] delivery.py boundary check (PR_DESCRIPTION.md)")

    readme = target_dir / "README.md"
    audit_script = SCRIPTS_DIR / "audit_readme.py"
    if readme.is_file() and audit_script.is_file():
        res = subprocess.run(
            [sys.executable, str(audit_script), str(readme)],
            text=True,
            capture_output=True,
        )
        if res.returncode != 0:
            all_ok = False
            messages.append(
                f"[FAIL] audit_readme.py:\n{res.stdout}{res.stderr}".strip()
            )
        else:
            messages.append("[PASS] audit_readme.py")
    elif not readme.is_file():
        all_ok = False
        messages.append(f"[FAIL] README.md missing at {readme}")

    quickcheck_script = SCRIPTS_DIR / "modelzoo_pr_quickcheck.py"
    if quickcheck_script.is_file():
        res = subprocess.run(
            [
                sys.executable,
                str(quickcheck_script),
                str(repo_dir),
                "--target",
                target_path,
                "--strict",
            ],
            text=True,
            capture_output=True,
        )
        if res.returncode != 0:
            all_ok = False
            messages.append(
                f"[FAIL] modelzoo_pr_quickcheck.py --strict:\n{res.stdout}{res.stderr}".strip()
            )
        else:
            messages.append("[PASS] modelzoo_pr_quickcheck.py --strict")

    return all_ok, messages


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source-dir",
        type=Path,
        required=True,
        help="Workspace model directory containing adapted files",
    )
    parser.add_argument(
        "--repo-dir",
        type=Path,
        required=True,
        help="Local ModelZoo-PyTorch repository root",
    )
    parser.add_argument(
        "--target-path",
        required=True,
        help="Relative target path in repo, e.g. ACL_PyTorch/built-in/cv/MyModel",
    )
    parser.add_argument("--workspace", type=Path, help="Workspace root for worklog lookup")
    parser.add_argument("--project-id", help="Project ID for worklog lookup")
    parser.add_argument("--worklog", type=Path, help="Explicit path to worklog.json")
    parser.add_argument("--model-name", help="Display name for ModeList.md and PR description")
    parser.add_argument("--model-desc", default="", help="Brief Chinese description for ModeList.md 3rd column")
    parser.add_argument("--upstream-dir", type=Path, help="Optional upstream checkout for copyleft license check")
    parser.add_argument(
        "--update-modelist",
        action="store_true",
        help="Insert model row into ACL_PyTorch/ModeList.md table without modifying header counts",
    )
    parser.add_argument(
        "--pr-desc-out",
        type=Path,
        help="Output path for generated PR_DESCRIPTION.md (kept outside ModelZoo repo by default)",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="Additional file/glob patterns to exclude from ACL candidate",
    )
    parser.add_argument("--force", action="store_true", help="Overwrite existing target directory")
    parser.add_argument("--dry-run", action="store_true", help="Preview without modifying files")
    parser.add_argument(
        "--skip-checks",
        action="store_true",
        help="Skip running delivery/audit/quickcheck gates",
    )
    args = parser.parse_args()

    source_dir = args.source_dir.resolve()
    repo_dir = args.repo_dir.resolve()
    if not source_dir.is_dir():
        raise FileNotFoundError(f"source directory does not exist: {source_dir}")
    if not repo_dir.is_dir():
        raise FileNotFoundError(f"repo directory does not exist: {repo_dir}")

    norm_target = args.target_path.strip("/").replace("\\", "/")
    target_dir = repo_dir / norm_target
    model_name = args.model_name or Path(norm_target).name

    worklog, worklog_path = load_worklog(args.worklog, args.workspace, args.project_id)
    candidate_files = collect_candidate_files(source_dir, args.exclude)
    if not candidate_files:
        raise ValueError(f"no candidate files found in {source_dir}")

    assemble_candidate(source_dir, target_dir, candidate_files, args.force, args.dry_run)
    print(f"Candidate directory: {target_dir} ({len(candidate_files)} files)")
    for rel in candidate_files:
        print(f"  - {rel.as_posix()}")

    license_notice = detect_copyleft_license(args.upstream_dir)
    if license_notice:
        print(
            f"[WARN] License compliance notice: {license_notice}. "
            "Do NOT copy upstream source files into ModelZoo-PyTorch; verify whether modelzoo-GPL is required."
        )

    modelist_updated = False
    if args.update_modelist:
        modelist_updated, ml_msg = update_modelist(
            repo_dir,
            norm_target,
            model_name,
            dry_run=args.dry_run,
            model_desc=args.model_desc,
        )
        print(f"ModeList: {ml_msg}")

    draft_pr_desc = generate_pr_description(
        model_name=model_name,
        target_path=norm_target,
        candidate_files=candidate_files,
        worklog=worklog,
        checks_passed=None,
        modelist_updated=modelist_updated,
    )

    checks_passed: bool | None = None
    if not args.skip_checks and not args.dry_run:
        checks_passed, check_msgs = run_pre_pr_checks(repo_dir, norm_target, draft_pr_desc)
        for msg in check_msgs:
            print(msg)

    pr_desc = generate_pr_description(
        model_name=model_name,
        target_path=norm_target,
        candidate_files=candidate_files,
        worklog=worklog,
        checks_passed=checks_passed,
        modelist_updated=modelist_updated,
    )

    if args.pr_desc_out is not None:
        pr_desc_path = args.pr_desc_out.resolve()
    elif worklog_path is not None:
        pr_desc_path = worklog_path.parent / "PR_DESCRIPTION.md"
    else:
        pr_desc_path = source_dir / ".pr_description.md"

    if not args.dry_run:
        atomic_write(pr_desc_path, pr_desc)
        print(f"Generated PR description: {pr_desc_path}")
    else:
        print(f"[DRY-RUN] Would write PR description to: {pr_desc_path}")

    branch_slug = re.sub(r"[^a-z0-9._-]+", "-", model_name.lower()).strip("-") or "model"
    print("\nNext steps (review before pushing):")
    print(f"  cd {repo_dir}")
    print(f"  git checkout -b feat/add-{branch_slug}")
    print("  git status")
    print(f"  git add {norm_target}" + (" ACL_PyTorch/ModeList.md" if modelist_updated else ""))
    print(f'  git commit -m "Add {model_name} Ascend NPU inference adaptation"')
    print(f"  git push -u origin feat/add-{branch_slug}")

    if checks_passed is False:
        return 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (FileExistsError, FileNotFoundError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc

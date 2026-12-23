#!/usr/bin/env python3
"""Quick local checks for Ascend ModelZoo PR review.

This script intentionally runs only cheap, source-level checks. It does not
review documentation or implementation semantics, replace patch/data dry-run,
or certify real NPU accuracy/performance tests.
"""

from __future__ import annotations

import argparse
import ast
import json
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

TEXT_SUFFIXES = {
    ".md",
    ".py",
    ".sh",
    ".patch",
    ".txt",
    ".yaml",
    ".yml",
    ".toml",
    ".json",
}


@dataclass
class Finding:
    level: str
    message: str


def rel(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def check_conflict_markers(root: Path, paths: list[Path]) -> list[Finding]:
    findings: list[Finding] = []
    for base in paths:
        if not base.exists():
            continue
        files = (
            [base] if base.is_file() else [p for p in base.rglob("*") if p.is_file()]
        )
        for path in files:
            if "__pycache__" in path.parts or path.suffix not in TEXT_SUFFIXES:
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            conflict = re.search(
                r"^<<<<<<< .*$.*?^=======$.*?^>>>>>>> .*$", text, flags=re.MULTILINE | re.DOTALL
            )
            if conflict:
                line = text.count("\n", 0, conflict.start()) + 1
                findings.append(
                    Finding(
                        "ERROR", f"{rel(path, root)}:{line}: unresolved conflict block"
                    )
                )
    return findings


def _parse_modelist_counts(text: str) -> tuple[int, int, int | None, int | None]:
    rows = [
        line for line in text.splitlines() if line.startswith("| ") and "](" in line
    ]
    gpl_rows = [line for line in rows if "modelzoo-GPL" in line]
    builtin_contrib = len(rows) - len(gpl_rows)
    total = len(rows)
    m1 = re.search(r"built-in.*?contrib.*?合计(\d+)个模型", text)
    m2 = re.search(r"项目中合计共(\d+)个模型", text)
    h1 = int(m1.group(1)) if m1 else None
    h2 = int(m2.group(1)) if m2 else None
    return builtin_contrib, total, h1, h2


def check_modelist(root: Path) -> list[Finding]:
    """Verify ModeList.md table integrity without requiring header count edits."""
    path = root / "ACL_PyTorch" / "ModeList.md"
    if not path.exists():
        return []

    findings: list[Finding] = []
    text = path.read_text(encoding="utf-8", errors="ignore")
    _, _, h1, h2 = _parse_modelist_counts(text)

    # Warn if header counts were unexpectedly modified compared to git HEAD.
    base_res = subprocess.run(
        ["git", "-C", str(root), "show", "HEAD:ACL_PyTorch/ModeList.md"],
        text=True,
        capture_output=True,
    )
    if base_res.returncode == 0 and base_res.stdout:
        _, _, old_h1, old_h2 = _parse_modelist_counts(base_res.stdout)
        if (h1 is not None and old_h1 is not None and h1 != old_h1) or (
            h2 is not None and old_h2 is not None and h2 != old_h2
        ):
            findings.append(
                Finding(
                    "WARN",
                    "ACL_PyTorch/ModeList.md: header total counts changed; prefer adding only the table row without modifying header counts",
                )
            )
    return findings


def check_py_compile(target: Path) -> list[Finding]:
    py_files = (
        sorted(target.rglob("*.py"))
        if target.is_dir()
        else ([target] if target.suffix == ".py" else [])
    )
    if not py_files:
        return []
    findings: list[Finding] = []
    with tempfile.TemporaryDirectory(prefix="modelzoo-pycompile-") as temp_dir:
        for index, path in enumerate(py_files):
            try:
                py_compile.compile(
                    str(path), cfile=str(Path(temp_dir) / f"{index}.pyc"), doraise=True
                )
            except py_compile.PyCompileError as exc:
                findings.append(
                    Finding(
                        "ERROR",
                        f"{rel(path, target)}: Python compilation failed: {exc.msg}",
                    )
                )
    return findings


def run_ruff(target: Path) -> list[Finding]:
    ruff = shutil.which("ruff")
    if ruff is None:
        return [Finding("WARN", "ruff not found; skip lint quickcheck")]
    proc = subprocess.run(
        [ruff, "check", str(target), "--output-format=concise", "--no-cache",
         "--no-fix", "--no-fix-only"],
        text=True,
        check=False, capture_output=True,
    )
    if proc.returncode == 0:
        return []
    detail = (proc.stdout + proc.stderr).strip().splitlines()
    summary = "; ".join(detail[:5])
    return [Finding("ERROR", f"ruff failed: {summary}")]


def _argparse_defaults(path: Path) -> dict[str, object]:
    defaults: dict[str, object] = {}
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, SyntaxError):
        return defaults
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if not isinstance(node.func, ast.Attribute) or node.func.attr != "add_argument":
            continue
        arg_name = None
        for arg in node.args:
            if (
                isinstance(arg, ast.Constant)
                and isinstance(arg.value, str)
                and arg.value.startswith("--")
            ):
                arg_name = arg.value[2:].replace("-", "_")
                break
        if not arg_name:
            continue
        for kw in node.keywords:
            if kw.arg == "default" and isinstance(kw.value, ast.Constant):
                defaults[arg_name] = kw.value.value
    return defaults


def check_batch_size_consistency(root: Path, target: Path) -> list[Finding]:
    readme = target / "README.md"
    if not readme.exists():
        return []
    text = readme.read_text(encoding="utf-8", errors="ignore")
    mentioned = {
        int(x)
        for x in re.findall(
            r"(?:默认|default)[^\n]{0,40}?batch[_-]?size\s*[=：]\s*(\d+)",
            text,
            flags=re.IGNORECASE,
        )
    }
    if not mentioned:
        return []
    findings: list[Finding] = []
    for script in target.rglob("*.py"):
        defaults = _argparse_defaults(script)
        if "batch_size" in defaults and isinstance(defaults["batch_size"], int):
            default = int(defaults["batch_size"])
            if default not in mentioned:
                findings.append(
                    Finding(
                        "WARN",
                        f"{rel(script, root)} default --batch_size={default}, README mentions {sorted(mentioned)}; verify commands/results use one口径",
                    )
                )
    return findings


def check_readme_references(root: Path, target: Path) -> list[Finding]:
    readme = target / "README.md"
    if not readme.exists():
        return [Finding("ERROR", f"{rel(target, root)}: README.md is missing")]
    text = readme.read_text(encoding="utf-8", errors="ignore")
    patterns = [
        r"(?:python3?|bash)\s+([A-Za-z0-9_./-]+\.(?:py|sh))",
        r"git\s+apply(?:\s+--check)?\s+([A-Za-z0-9_./-]+\.(?:patch|diff))",
        r"pip\s+install\s+-r\s+([A-Za-z0-9_./-]+\.txt)",
    ]
    findings: list[Finding] = []
    seen: set[str] = set()
    for pattern in patterns:
        for raw in re.findall(pattern, text):
            if raw in seen:
                continue
            seen.add(raw)
            if "<" in raw or raw.startswith(("http://", "https://")):
                continue
            candidate = (target / raw).resolve()
            if candidate.exists():
                continue
            findings.append(
                Finding(
                    "INFO",
                    f"{rel(readme, root)}: referenced file is not in the PR directory; verify clone/cwd provides it: {raw}",
                )
            )
    return findings


def check_review_patterns(root: Path, target: Path) -> list[Finding]:
    findings: list[Finding] = []
    for path in target.rglob("*.py"):
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "# noqa" in text or "pylint: disable" in text:
            findings.append(
                Finding(
                    "WARN",
                    f"{rel(path, root)}: lint suppression requires explicit review",
                )
            )
        if (
            re.search(r"(?:time\.time|perf_counter)\s*\(", text)
            and "npu" in text.lower()
            and "synchronize" not in text
        ):
            findings.append(
                Finding(
                    "WARN",
                    f"{rel(path, root)}: NPU timing detected without synchronize; verify E2E vs device timing",
                )
            )
        if (
            "subprocess.run" in text
            and "check=True" not in text
            and ".returncode" not in text
        ):
            findings.append(
                Finding(
                    "WARN",
                    f"{rel(path, root)}: subprocess.run may not propagate child failure",
                )
            )
    for path in target.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in {".md", ".py", ".sh"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "huggingface.co" in text and "/blob/" in text:
            findings.append(
                Finding(
                    "INFO",
                    f"{rel(path, root)}: Hugging Face /blob/ URL; valid as a source link, but verify download commands do not save HTML",
                )
            )
    return findings


def check_template_placeholders(root: Path, target: Path) -> list[Finding]:
    findings: list[Finding] = []
    placeholder = re.compile(
        r"<(?:container-name|宿主机工程目录|upstream[^>]*|fixed-commit|checkpoint[^>]*|soc-version|target[^>]*)>",
        flags=re.IGNORECASE,
    )
    for path in target.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in {
            ".md",
            ".py",
            ".sh",
            ".txt",
        }:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "TODO" in text:
            findings.append(
                Finding("WARN", f"{rel(path, root)}: contains unresolved TODO")
            )
        if placeholder.search(text):
            findings.append(
                Finding(
                    "WARN",
                    f"{rel(path, root)}: contains unresolved template placeholder",
                )
            )
    return findings


def check_modelzoo_constraints(root: Path, target: Path) -> list[Finding]:
    findings: list[Finding] = []
    for path in target.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in {".md", ".py", ".sh"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for device in ("npu:0", "cuda:0"):
            if device in text:
                findings.append(
                    Finding(
                        "INFO",
                        f"{rel(path, root)}: indexed device {device}; verify logical index vs physical selection and visibility env vars",
                    )
                )
        if path.suffix.lower() == ".py":
            lowered_name = path.name.lower()
            runtime_download = any(
                pattern in text
                for pattern in (
                    "nltk.download(",
                    "datasets.load_dataset(",
                    "hf_hub_download(",
                    "snapshot_download(",
                )
            )
            if runtime_download and not any(
                token in lowered_name for token in ("prepare", "download")
            ):
                findings.append(
                    Finding(
                        "INFO",
                        f"{rel(path, root)}: data-loading API in runtime entry; verify preparation, local-only mode, and missing-file behavior",
                    )
                )
            if re.search(
                r"except\s+Exception(?:\s+as\s+\w+)?\s*:\s*(?:pass|continue|return\b)",
                text,
            ):
                findings.append(
                    Finding(
                        "WARN",
                        f"{rel(path, root)}: broad exception may silently hide a required failure",
                    )
                )
        if (
            path.name == "README.md"
            and "download.pytorch.org/whl/cpu" in text
            and re.search(r"torch[-_]npu", text, flags=re.IGNORECASE)
        ):
            findings.append(
                Finding(
                    "ERROR",
                    f"{rel(path, root)}: CPU-only PyTorch install is mixed with torch_npu guidance",
                )
            )
    return findings


def check_trailing_whitespace(root: Path, target: Path) -> list[Finding]:
    findings: list[Finding] = []
    for path in target.rglob("*"):
        if (
            "__pycache__" in path.parts
            or not path.is_file()
            or path.suffix.lower() not in {".md", ".py", ".sh", ".patch", ".txt"}
        ):
            continue
        for i, line in enumerate(
            path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1
        ):
            if path.suffix == ".patch" and line in {" ", "+", "-"}:
                continue
            if line.endswith((" ", "\t")):
                findings.append(
                    Finding("WARN", f"{rel(path, root)}:{i}: trailing whitespace")
                )
                break
    return findings


def check_public_conventions(root: Path, target: Path) -> list[Finding]:
    """Catch domestic mirror mentions and standalone weight-download scripts in existing implementations."""
    findings: list[Finding] = []
    files = [target] if target.is_file() else [p for p in sorted(target.rglob("*")) if p.is_file()]
    weight_script_re = re.compile(
        r"^(?:download|fetch|get|prepare)[_-]?(?:weight|weights|ckpt|checkpoint|model)s?\.(?:py|sh)$",
        re.I,
    )
    mirror_re = re.compile(r"hf-mirror\.com|\bHF_ENDPOINT\b|国内镜像|镜像加速站", re.I)

    for path in files:
        if "__pycache__" in path.parts:
            continue
        if weight_script_re.match(path.name):
            findings.append(
                Finding(
                    "WARN",
                    f"{rel(path, root)}: standalone weight-download script; prefer direct hf/modelscope/curl/wget CLI commands in README",
                )
            )
        if path.suffix in {".md", ".py", ".sh", ".txt"}:
            text = path.read_text(encoding="utf-8", errors="ignore")
            for idx, line in enumerate(text.splitlines(), 1):
                if mirror_re.search(line):
                    findings.append(
                        Finding(
                            "ERROR",
                            f"{rel(path, root)}:{idx}: domestic mirror workaround should not appear in public ModelZoo files",
                        )
                    )
                    break
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run cheap Ascend ModelZoo PR quick checks"
    )
    parser.add_argument("repo", type=Path, help="ModelZoo repository root")
    parser.add_argument(
        "--target",
        required=True,
        type=Path,
        help="Changed model directory, relative to repo or absolute",
    )
    parser.add_argument(
        "--no-ruff", action="store_true", help="Skip ruff even if installed"
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Treat warnings, including unavailable ruff, as failures",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional structured findings output",
    )
    args = parser.parse_args()

    if args.json_out and (args.json_out.exists() or args.json_out.is_symlink()):
        print("ERROR: refusing to overwrite existing review output", file=sys.stderr)
        return 2

    root = args.repo.resolve()
    target = args.target if args.target.is_absolute() else root / args.target
    target = target.resolve()
    if not root.exists() or not target.exists():
        print("ERROR: repo or target path does not exist", file=sys.stderr)
        return 2
    try:
        target.relative_to(root)
    except ValueError:
        print("ERROR: --target must be inside the repository root", file=sys.stderr)
        return 2

    findings: list[Finding] = []
    findings += check_conflict_markers(
        root, [root / "ACL_PyTorch" / "ModeList.md", target]
    )
    findings += check_modelist(root)
    findings += check_py_compile(target)
    if not args.no_ruff:
        findings += run_ruff(target)
    findings += check_batch_size_consistency(root, target)
    findings += check_readme_references(root, target)
    findings += check_public_conventions(root, target)
    findings += check_review_patterns(root, target)
    findings += check_template_placeholders(root, target)
    findings += check_modelzoo_constraints(root, target)
    findings += check_trailing_whitespace(root, target)

    errors = [f for f in findings if f.level == "ERROR"]
    warnings = [f for f in findings if f.level == "WARN"]
    infos = [f for f in findings if f.level == "INFO"]
    for finding in findings:
        print(f"{finding.level}: {finding.message}")
    print(
        f"SUMMARY: {len(errors)} error(s), {len(warnings)} warning(s), {len(infos)} info item(s)"
    )
    print("Source checks only; content review and runtime validation are not performed.")
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        try:
            with args.json_out.open("x", encoding="utf-8") as handle:
                handle.write(json.dumps(
                    [finding.__dict__ for finding in findings], ensure_ascii=False, indent=2
                ) + "\n")
        except OSError as exc:
            print(f"ERROR: cannot create review output: {exc}", file=sys.stderr)
            return 2
    return 1 if errors or (args.strict and warnings) else 0


if __name__ == "__main__":
    raise SystemExit(main())

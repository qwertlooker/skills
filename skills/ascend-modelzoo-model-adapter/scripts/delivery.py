#!/usr/bin/env python3
"""Render public facts, check delivery boundaries, and assemble explicit files.

This tool does not execute model commands or certify validation claims. Natural
language, evidence validity, and reproducibility still require review.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path, PurePosixPath
from string import Template

PUBLIC_FIELDS = {
    "title", "overview", "environment", "installation", "data", "inference",
    "evaluation", "limitations", "faq", "sources",
}
PRIVATE_NAMES = {
    ".ascend-adaptation", "worklog.json", "worklog.lock", "npu_adaptation.md",
    "acceptance_plan.md", "pr_description.md", "public-facts.json",
    "publication-provenance.json", "candidate-files.json",
    "delivery-report.json", ".git", "__pycache__",
    ".cache", "upstream", ".codex-reference",
}
PRIVATE_REFERENCE = re.compile(
    r"\.ascend-adaptation|\.codex-reference|worklog\.json|NPU_ADAPTATION\.md|ACCEPTANCE_PLAN\.md|"
    r"public-facts\.json|publication-provenance\.json|candidate-files\.json|"
    r"delivery-report\.json|\btarget_ready\b|\btarget_audit\b|\bclean_room_replay\b|"
    r"\bevidence_id\s*[:=]|上库候选就绪|clean-room\s*重放|项目日志|证据日志",
    re.I,
)
PROCESS_STATE = re.compile(
    r"(?:当前|内部|技术|适配|项目|验收|验证)(?:状态|阶段|等级|进度)\s*[:：=]?\s*S[0-4](?![A-Za-z0-9])|"
    r"(?:达到|停在|通过|完成|提升至|晋级|处于)\s*S[0-4](?![A-Za-z0-9])|"
    r"\b(?:status|stage)[\"']?\s*[:=]\s*['\"]?S[0-4](?![A-Za-z0-9])|"
    r"(?<![\w-])S0\s*[–—-]\s*S4(?![\w-])|"
    r"(?<![\w-])S[0-4]\s*(?:/|->|→)\s*S[0-4](?![\w-])|"
    r"(?<![\w-])S[0-4]\s*(?:分析完成|静态适配|功能验证|L2\s*迁移|扩展验收|基线|门禁|阶段|等级)|"
    r"[（(]\s*S[0-4]\s*[）)]|"
    r"L[23]\s*(?:迁移对齐|验收|门禁)|"
    r"未定级",
    re.I,
)
PROCESS_HEADING = re.compile(
    r"^\s*#{1,6}\s+(?:内部状态|内部验收|当前进度|适配进度|门禁进度|"
    r"验收门禁|证据日志|后续计划|待办事项|工作日志|"
    r"adaptation\s+status|internal\s+status|internal\s+next\s+steps|work\s*log)\b",
    re.I,
)
DOMESTIC_MIRROR = re.compile(
    r"hf-mirror\.com|\bHF_ENDPOINT\b|国内镜像|镜像加速站",
    re.I,
)


def public_text_findings(text: str, label: str) -> list[str]:
    findings = []
    for number, line in enumerate(text.splitlines(), 1):
        process_line = re.sub(r"[*`_]", "", line)
        if PRIVATE_REFERENCE.search(line):
            findings.append(f"{label}:{number}: internal field or record reference")
        elif PROCESS_STATE.search(process_line) or PROCESS_HEADING.search(process_line):
            findings.append(f"{label}:{number}: internal process state or heading")
        elif DOMESTIC_MIRROR.search(line):
            findings.append(f"{label}:{number}: domestic mirror workaround should not appear in public docs")
    return findings


def private_reason(path: PurePosixPath) -> str | None:
    if any(part.casefold() in PRIVATE_NAMES for part in path.parts):
        return "internal record, development checkout, or cache"
    if path.suffix.casefold() in {".log", ".pyc"}:
        return "runtime log or bytecode"
    return None


def check_candidate(root: Path) -> list[str]:
    if root.is_file() and not root.is_symlink() and root.suffix.casefold() == ".md":
        reason = private_reason(PurePosixPath(root.name))
        if reason:
            return [f"{root}: {reason}"]
        return public_text_findings(root.read_text(encoding="utf-8"), root.name)
    if not root.is_dir() or root.is_symlink():
        return [f"{root}: expected a candidate directory, not a link"]
    findings = []
    if not (root / "README.md").is_file():
        findings.append("README.md: missing")
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if path.is_symlink():
            findings.append(f"{relative}: symbolic links are not delivery files")
            continue
        reason = private_reason(PurePosixPath(relative.as_posix()))
        if reason:
            findings.append(f"{relative}: {reason}")
        elif path.is_file() and path.suffix.casefold() == ".md":
            findings.extend(public_text_findings(path.read_text(encoding="utf-8"), str(relative)))
    return findings


def require_clean(findings: list[str]) -> None:
    if findings:
        raise ValueError("\n".join(findings))


def render_facts(facts: object) -> str:
    if not isinstance(facts, dict):
        raise ValueError("public facts must be a JSON object")
    unknown = set(facts) - PUBLIC_FIELDS
    missing = (PUBLIC_FIELDS - {"faq", "sources"}) - set(facts)
    if unknown or missing:
        raise ValueError(f"unknown public fields: {sorted(unknown)}; missing: {sorted(missing)}")
    for name, value in facts.items():
        if not isinstance(value, str) or (name not in {"faq", "sources"} and not value.strip()):
            raise ValueError(f"public field {name} must be a nonempty Markdown string")
    if "\n" in facts["title"] or "\r" in facts["title"]:
        raise ValueError("title must be a single line")
    template = Path(__file__).resolve().parents[1] / "assets" / "readme.md.template"
    faq = facts.get("faq", "").strip()
    sources = facts.get("sources", "").strip()
    values = {
        **facts,
        "faq_section": f"\n## 常见问题\n\n{faq}\n" if faq else "",
        "sources_section": f"\n## 参考来源\n\n{sources}\n" if sources else "",
    }
    result = Template(template.read_text(encoding="utf-8")).substitute(values)
    require_clean(public_text_findings(result, "README.md"))
    return result


def atomic_write(path: Path, content: str, force: bool = False) -> os.stat_result:
    if path.is_symlink() or (path.exists() and not force):
        raise FileExistsError(f"refusing to overwrite {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(content)
            handle.close()
            temporary.chmod(path.stat().st_mode & 0o777 if force and path.exists() else 0o644)
            published = temporary.stat()
            if force:
                temporary.replace(path)
            else:
                # Publish a complete file without replacing a competing writer's file.
                os.link(temporary, path)
            return published
        finally:
            temporary.unlink(missing_ok=True)


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def selected_files(source: Path, entries: object) -> list[Path]:
    if not isinstance(entries, list) or not entries:
        raise ValueError("candidate file list must be a nonempty JSON array")
    selected = []
    seen = set()
    for entry in entries:
        if not isinstance(entry, str) or not entry or "\\" in entry:
            raise ValueError("each candidate entry must be a relative POSIX file path")
        relative = PurePosixPath(entry)
        if relative.is_absolute() or any(part in {"", ".", ".."} for part in entry.split("/")):
            raise ValueError(f"candidate path escapes or is not canonical: {entry}")
        if entry in seen:
            raise ValueError(f"duplicate candidate file: {entry}")
        seen.add(entry)
        reason = private_reason(relative)
        if reason:
            raise ValueError(f"{entry}: {reason}")
        path = source
        for part in relative.parts:
            path = path / part
            if path.is_symlink():
                raise ValueError(f"{entry}: symbolic links are not delivery files")
        if not path.is_file() or not path.resolve().is_relative_to(source):
            raise ValueError(f"{entry}: expected a file inside source")
        selected.append(path)
    if "README.md" not in seen:
        raise ValueError("candidate file list must include README.md")
    return selected


def verify_manifest(report: Path) -> None:
    """Check the current candidate against its assembly report."""
    data = json.loads(report.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("candidate"), str):
        raise ValueError("candidate manifest must name the assembled candidate directory")
    candidate = Path(data["candidate"])
    if not candidate.is_absolute() or candidate.resolve() != candidate:
        raise ValueError("candidate manifest must name an absolute, resolved directory")
    require_clean(check_candidate(candidate))
    expected = data.get("files")
    if not isinstance(expected, dict) or not expected:
        raise ValueError("candidate manifest must contain file digests")
    actual = {path.relative_to(candidate).as_posix(): path
              for path in candidate.rglob("*") if path.is_file()}
    if actual.keys() != expected.keys():
        raise ValueError("candidate file set changed; assemble, audit and replay the current candidate")
    if any(digest(path) != expected[name] for name, path in actual.items()):
        raise ValueError("candidate file digest changed; assemble, audit and replay the current candidate")
    if os.name == "posix":
        executable_bits = {name: path.stat().st_mode & 0o111 for name, path in actual.items()}
        if data.get("executable_bits") != executable_bits:
            raise ValueError("candidate executable bits are missing or changed; assemble and replay on POSIX")


def assemble(source: Path, entries: object, output: Path, report: Path) -> dict:
    if source.is_symlink() or not source.is_dir():
        raise ValueError("source must be a directory, not a symbolic link")
    if output.is_symlink() or output.exists():
        raise FileExistsError(f"refusing to replace candidate directory: {output}")
    source = source.resolve()
    output = output.absolute()
    resolved_output = output.resolve()
    if source.is_relative_to(resolved_output):
        raise ValueError("candidate cannot be the source or contain the source")
    if report.resolve().is_relative_to(resolved_output):
        raise ValueError("delivery report must stay outside the candidate")
    paths = selected_files(source, entries)
    if report.resolve() in {path.resolve() for path in paths}:
        raise ValueError("delivery report cannot overwrite a source file")
    if report.exists() or report.is_symlink():
        raise FileExistsError(f"refusing to overwrite delivery report: {report}")
    findings = []
    for path in paths:
        if path.suffix.casefold() == ".md":
            findings.extend(public_text_findings(path.read_text(encoding="utf-8"), str(path.relative_to(source))))
    require_clean(findings)
    hashes = {path.relative_to(source).as_posix(): digest(path) for path in paths}
    result = {"source": str(source), "candidate": str(resolved_output), "files": hashes}
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ascend-delivery-", dir=output.parent) as temporary:
        staged = Path(temporary) / "candidate"
        staged.mkdir()
        for path in paths:
            relative = path.relative_to(source)
            destination = staged / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
            if digest(destination) != hashes[relative.as_posix()]:
                raise ValueError(f"source changed during assembly: {relative}")
        require_clean(check_candidate(staged))
        if os.name == "posix":
            result["executable_bits"] = {
                name: (staged / name).stat().st_mode & 0o111 for name in hashes
            }
        if output.exists() or output.is_symlink():
            raise FileExistsError(f"candidate directory appeared during assembly: {output}")
        # Write provenance outside the candidate before exposing the new directory.
        published = atomic_write(report, json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        try:
            os.rename(staged, output)
        except BaseException:
            try:
                if os.path.samestat(published, report.lstat()):
                    report.unlink()
            except FileNotFoundError:
                pass
            raise
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    render = commands.add_parser("render", help="Render only approved public fields")
    render.add_argument("--facts", type=Path, required=True)
    render.add_argument("--output", type=Path, required=True)
    render.add_argument("--force", action="store_true")
    check = commands.add_parser("check", help="Check explicit information boundaries")
    check.add_argument("candidate", type=Path, help="A public Markdown file or an assembled candidate directory")
    verify = commands.add_parser("verify", help="Recheck an assembled candidate against its report")
    verify.add_argument("--report", type=Path, required=True)
    package = commands.add_parser("assemble", help="Copy an explicit list into a new candidate")
    package.add_argument("--source", type=Path, required=True)
    package.add_argument("--files", type=Path, required=True)
    package.add_argument("--output", type=Path, required=True)
    package.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.action == "render":
            content = render_facts(json.loads(args.facts.read_text(encoding="utf-8")))
            atomic_write(args.output, content, force=args.force)
            print(args.output)
        elif args.action == "check":
            require_clean(check_candidate(args.candidate))
            print("Delivery boundary checks passed; semantic review and runtime validation remain required.")
        elif args.action == "verify":
            verify_manifest(args.report)
            print("Candidate files match the assembly report.")
        else:
            if args.report.resolve() == args.files.resolve():
                raise ValueError("delivery report cannot overwrite the candidate file list")
            result = assemble(args.source, json.loads(args.files.read_text(encoding="utf-8")), args.output, args.report)
            print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError) as exc:
        parser.exit(2, f"error: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_DIR / "scripts"


def load_script(name: str):
    path = SCRIPTS / name
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(f"test_mod_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def clean_readme() -> str:
    return (
        "# DemoModel 推理指导\n\n"
        "## 概述\n\n"
        "- 上游仓库：https://github.com/example/DemoModel\n"
        "- 固定 commit：`abc1234`\n"
        "- 推理路线：`torch-npu`\n\n"
        "## 数据准备\n\n"
        "数据来源：https://example.com/dataset.tar.gz\n\n"
        "目录结构：\n\n"
        "```text\n"
        "datasets/\n"
        "└── val/\n"
        "    └── sample.wav\n"
        "```\n\n"
        "```bash\n"
        "export DATA_DIR=./datasets\n"
        "mkdir -p ${DATA_DIR}/val\n"
        "```\n\n"
        "## 推理与评测\n\n"
        "```bash\n"
        "export ASCEND_RT_VISIBLE_DEVICES=0\n"
        "python3 infer.py --device npu --data-dir ${DATA_DIR}\n"
        "```\n\n"
        "## 精度与性能\n\n"
        "| 数据集 | 指标 | 官方基线 | NPU 实测 |\n"
        "|---|---|---:|---:|\n"
        "| val | Acc | 95.0% | 94.9% |\n\n"
        "## 公网地址说明\n\n"
        "| 类型 | 地址 |\n"
        "|---|---|\n"
        "| 上游源码 | https://github.com/example/DemoModel |\n"
        "| 数据集 | https://example.com/dataset.tar.gz |\n"
    )


class PublicBoundaryGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.delivery = load_script("delivery.py")

    def test_blocks_internal_process_jargon_and_allows_legitimate_s3(self):
        leaked_samples = [
            "当前已达到 S3，准备上库。",
            "本地无卡，停在 S2。",
            "已完成 S1/S2 验证。",
            "从 S2 -> S3 升级。",
            "验证阶段（S2）通过。",
            "已完成 L2 迁移对齐。",
            "当前状态为未定级。",
            "已满足上库候选就绪条件。",
            "详见 NPU_ADAPTATION.md 与 ACCEPTANCE_PLAN.md。",
            "请参考 worklog.json 和 clean_room_replay 结果。",
            "export HF_ENDPOINT=https://hf-mirror.com",
            "如无法访问 Hugging Face，可使用国内镜像站下载。",
        ]
        for line in leaked_samples:
            findings = self.delivery.public_text_findings(line, "PR_DESCRIPTION.md")
            self.assertTrue(findings, f"Expected blocker for: {line}")

        legitimate_samples = [
            "# Demo-S3 推理指导",
            "Weights can be downloaded from AWS S3 storage.",
            "L2 cache and L2 norm are enabled.",
            "Supports SAM3 and Stage 1 feature extraction.",
            "huggingface-cli download 2Noise/ChatTTS --local-dir ./checkpoints",
            "modelscope download --model 2Noise/ChatTTS --local_dir ./checkpoints",
        ]
        for line in legitimate_samples:
            findings = self.delivery.public_text_findings(line, "README.md")
            self.assertEqual([], findings, f"Unexpected false positive for: {line}")


class PreparePrTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.prepare_pr = load_script("prepare_pr.py")
        cls.delivery = load_script("delivery.py")

    def _make_worklog(self, workspace: Path) -> Path:
        log_dir = workspace / ".ascend-adaptation" / "cv__DemoModel"
        log_dir.mkdir(parents=True, exist_ok=True)
        worklog = {
            "schema_version": 2,
            "project_id": "cv__DemoModel",
            "model_url": "https://github.com/example/DemoModel",
            "source_revision": "abc1234",
            "checkpoint": "demo-v1.safetensors",
            "target_repo_commit": "deadbeef",
            "target_path_exists": "no",
            "patch_required": False,
            "target_path": "ACL_PyTorch/built-in/cv/DemoModel",
            "mode": "adapt",
            "route": "torch-npu",
            "hardware_model": "Atlas 800I A2",
            "status": "S3",
            "target_ready": True,
            "evidence": [
                {
                    "type": "static_check",
                    "command": "python3 -m py_compile infer.py",
                    "exit_code": 0,
                    "claim": "S1 静态适配完成",
                    "environment": "Python 3.10",
                    "log_path": "/tmp/static.log",
                },
                {
                    "type": "npu_accuracy",
                    "command": "python3 infer.py --eval",
                    "exit_code": 0,
                    "claim": "val Acc 94.9% (baseline 95.0%)",
                    "environment": "Atlas 800I A2",
                    "log_path": "/home/dev/.ascend-adaptation/acc.log",
                },
                {
                    "type": "npu_performance",
                    "command": "python3 infer.py --bench --runs 3",
                    "exit_code": 0,
                    "claim": "median 12.4 ms (80.6 FPS)",
                    "environment": "Atlas 800I A2",
                    "log_path": "/tmp/perf.log",
                },
                {
                    "type": "perf_optimization",
                    "command": "python3 infer.py --bench --bf16 --torchair",
                    "exit_code": 0,
                    "claim": "bf16+ACLGraph 3.1x speedup, Acc 94.9%",
                    "environment": "Atlas 800I A2",
                    "log_path": "/tmp/opt.log",
                },
                {
                    "type": "clean_room_replay",
                    "command": "python3 infer.py --device npu",
                    "exit_code": 0,
                    "claim": "independent directory replay passed",
                    "environment": "Atlas 800I A2",
                },
            ],
        }
        path = log_dir / "worklog.json"
        path.write_text(json.dumps(worklog, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def test_assemble_excludes_internal_files_updates_modelist_and_sanitizes_pr_desc(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            source_dir = workspace / "DemoModel"
            source_dir.mkdir(parents=True)
            (source_dir / "README.md").write_text(clean_readme(), encoding="utf-8")
            (source_dir / "requirements.txt").write_text("numpy>=1.24\n", encoding="utf-8")
            (source_dir / "infer.py").write_text("print('ok')\n", encoding="utf-8")
            # Internal / large files that MUST NOT enter ACL candidate
            (source_dir / "NPU_ADAPTATION.md").write_text("status=S3\n", encoding="utf-8")
            (source_dir / "ACCEPTANCE_PLAN.md").write_text("S0-S4\n", encoding="utf-8")
            (source_dir / "model.onnx").write_bytes(b"fake")
            (source_dir / "run.log").write_text("log\n", encoding="utf-8")
            (source_dir / "upstream").mkdir()
            (source_dir / "upstream" / "orig.py").write_text("x = 1\n", encoding="utf-8")

            self._make_worklog(workspace)

            repo_dir = root / "ModelZoo-PyTorch"
            (repo_dir / "ACL_PyTorch").mkdir(parents=True)
            modelist = repo_dir / "ACL_PyTorch" / "ModeList.md"
            modelist.write_text(
                "# ModeList\n\n"
                "built-in和contrib目录合计1个模型，项目中合计共1个模型。\n\n"
                "| Category | Model |\n"
                "|---|---|\n"
                "| cv | [OldModel](built-in/cv/OldModel) |\n",
                encoding="utf-8",
            )

            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "prepare_pr.py"),
                    "--source-dir",
                    str(source_dir),
                    "--repo-dir",
                    str(repo_dir),
                    "--target-path",
                    "ACL_PyTorch/built-in/cv/DemoModel",
                    "--workspace",
                    str(workspace),
                    "--project-id",
                    "cv__DemoModel",
                    "--update-modelist",
                ],
                text=True,
                capture_output=True,
            )
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)

            target_dir = repo_dir / "ACL_PyTorch/built-in/cv/DemoModel"
            self.assertTrue((target_dir / "README.md").is_file())
            self.assertTrue((target_dir / "infer.py").is_file())
            self.assertFalse((target_dir / "NPU_ADAPTATION.md").exists())
            self.assertFalse((target_dir / "ACCEPTANCE_PLAN.md").exists())
            self.assertFalse((target_dir / "model.onnx").exists())
            self.assertFalse((target_dir / "run.log").exists())
            self.assertFalse((target_dir / "upstream").exists())

            updated_ml = modelist.read_text(encoding="utf-8")
            self.assertIn("合计1个模型", updated_ml)
            self.assertIn("项目中合计共1个模型", updated_ml)
            self.assertIn("| cv | [DemoModel](built-in/cv/DemoModel) |", updated_ml)

            # Re-running update_modelist must be idempotent (no duplicate)
            changed, _ = self.prepare_pr.update_modelist(
                repo_dir, "ACL_PyTorch/built-in/cv/DemoModel", "DemoModel"
            )
            self.assertFalse(changed)

            pr_desc_path = workspace / ".ascend-adaptation/cv__DemoModel/PR_DESCRIPTION.md"
            self.assertTrue(pr_desc_path.is_file())
            pr_desc = pr_desc_path.read_text(encoding="utf-8")
            # Must contain zero internal process jargon or private paths!
            self.assertEqual([], self.delivery.public_text_findings(pr_desc, "PR_DESCRIPTION.md"))
            self.assertNotIn("S1 静态适配", pr_desc)
            self.assertNotIn("target_ready", pr_desc)
            self.assertNotIn("/tmp/", pr_desc)
            self.assertNotIn(".ascend-adaptation", pr_desc)
            self.assertIn("bf16+ACLGraph 3.1x speedup", pr_desc)

    def test_update_modelist_only_adds_table_row_without_changing_header_counts(self):
        with tempfile.TemporaryDirectory() as temp:
            repo_dir = Path(temp)
            (repo_dir / "ACL_PyTorch").mkdir(parents=True)
            modelist = repo_dir / "ACL_PyTorch" / "ModeList.md"
            modelist.write_text(
                "# ModeList\n\n"
                "built-in和contrib目录合计200个模型，项目中合计共210个模型。\n\n"
                "| 模型名称 | 文件夹名 | 简介 |\n"
                "|---|---|---|\n"
                "| OldModel | [OldModel](built-in/cv/OldModel) | 示例模型 |\n",
                encoding="utf-8",
            )
            changed, _ = self.prepare_pr.update_modelist(
                repo_dir,
                "ACL_PyTorch/built-in/cv/DemoModel",
                "DemoModel",
                model_desc="图像推理模型",
            )
            self.assertTrue(changed)
            updated = modelist.read_text(encoding="utf-8")
            self.assertIn("合计200个模型", updated)
            self.assertIn("项目中合计共210个模型", updated)
            self.assertIn("| DemoModel | [DemoModel](built-in/cv/DemoModel) | 图像推理模型 |", updated)

    def test_blocks_pr_when_readme_leaks_internal_jargon(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source_dir = root / "src"
            source_dir.mkdir()
            leaked_readme = clean_readme() + "\n当前适配已达到 S2，等待 S3 验收。\n"
            (source_dir / "README.md").write_text(leaked_readme, encoding="utf-8")
            repo_dir = root / "repo"
            repo_dir.mkdir()

            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "prepare_pr.py"),
                    "--source-dir",
                    str(source_dir),
                    "--repo-dir",
                    str(repo_dir),
                    "--target-path",
                    "ACL_PyTorch/built-in/cv/BadModel",
                ],
                text=True,
                capture_output=True,
            )
            self.assertNotEqual(0, result.returncode)
            self.assertIn("boundary check", result.stdout)

    def test_project_log_perf_optimization_and_summary(self):
        with tempfile.TemporaryDirectory() as temp:
            common = ["--workspace", temp, "--project-id", "cv__OptDemo"]
            init_res = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "project_log.py"),
                    "init",
                    *common,
                    "--model-url",
                    "https://example.com/opt",
                    "--target-path",
                    "ACL_PyTorch/built-in/cv/OptDemo",
                ],
                text=True,
                capture_output=True,
            )
            self.assertEqual(0, init_res.returncode, init_res.stderr)

            log_file = Path(temp) / "opt.log"
            log_file.write_text("median 10ms -> 3ms\n", encoding="utf-8")
            ev_res = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "project_log.py"),
                    "add-evidence",
                    *common,
                    "--type",
                    "perf_optimization",
                    "--command",
                    "python3 bench.py --bf16",
                    "--exit-code",
                    "0",
                    "--claim",
                    "3.3x speedup with bf16",
                    "--log-path",
                    str(log_file),
                ],
                text=True,
                capture_output=True,
            )
            self.assertEqual(0, ev_res.returncode, ev_res.stderr)

            sum_res = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "project_log.py"),
                    "summary",
                    *common,
                    "--json",
                ],
                text=True,
                capture_output=True,
            )
            self.assertEqual(0, sum_res.returncode, sum_res.stderr)
            info = json.loads(sum_res.stdout)
            self.assertEqual(1, info["perf_optimization_runs"])
            self.assertIn("perf_optimization", info["successful_evidence"])

    def test_review_checks_catch_default_vars_mirrors_and_weight_download_scripts(self):
        audit_readme = load_script("audit_readme.py")
        quickcheck = load_script("modelzoo_pr_quickcheck.py")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "ACL_PyTorch/built-in/cv/ExistingModel"
            target.mkdir(parents=True)
            readme = target / "README.md"
            readme.write_text(
                clean_readme()
                + "\n```bash\nexport CONTAINER=${CONTAINER:-demo}\nexport HF_ENDPOINT=https://hf-mirror.com\n```\n",
                encoding="utf-8",
            )
            (target / "download_weights.py").write_text("print('dl')\n", encoding="utf-8")

            report = audit_readme.audit(readme)
            cats = {f.category for f in report.blockers}
            self.assertIn("显式环境变量", cats)
            self.assertIn("下载渠道规范", cats)

            qc_findings = quickcheck.check_public_conventions(root, target)
            qc_msgs = [f.message for f in qc_findings]
            self.assertTrue(any("weight-download script" in m for m in qc_msgs))
            self.assertTrue(any("domestic mirror" in m for m in qc_msgs))

    def test_audit_readme_catches_missing_patch_docs_param_table_and_duplicate_env(self):
        audit_readme = load_script("audit_readme.py")
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp)
            (target / "diff.patch").write_text("--- a/x.py\n+++ b/x.py\n", encoding="utf-8")
            (target / "infer.py").write_text("print('ok')\n", encoding="utf-8")
            readme = target / "README.md"
            readme.write_text(
                clean_readme()
                + "\n```bash\nexport ASCEND_RT_VISIBLE_DEVICES=0\n```\n",
                encoding="utf-8",
            )
            report = audit_readme.audit(readme)
            blocker_cats = {f.category for f in report.blockers}
            suggestion_cats = {f.category for f in report.suggestions}
            self.assertIn("补丁修改说明", blocker_cats)
            self.assertIn("镜像与容器说明", suggestion_cats)
            self.assertIn("脚本参数说明", suggestion_cats)
            self.assertIn("环境变量冗余", suggestion_cats)


if __name__ == "__main__":
    unittest.main()

---
name: ascend-modelzoo-model-adapter
description: 专注于华为昇腾 Ascend ModelZoo-PyTorch (ACL_PyTorch/built-in) 的模型自动适配、精度与性能验证、NPU 性能优化以及上库 PR 准备。用户提出适配某个模型后，自动完成环境探测、基线审计、路线选择、代码/patch 适配、NPU 精度与性能验证、Profiling 与性能优化、洁净室重放、ModeList 更新与零内部话术 PR 组装；同时支持接手续跑与 PR 检视。
---

# Ascend-ModelZoo-Model-Adapter

专注于 **Ascend ModelZoo-PyTorch (`ACL_PyTorch/built-in/<category>/<model>`)** 的端到端模型适配与上库交付。收到用户指定模型（模型名、Hugging Face / GitHub URL 或本地工程）后，默认**自动连续推进全流程，直至准备好可直接提交的干净 PR**；仅在无 NPU 设备、权重/数据受限、许可证冲突或最终 `git push`/提 PR 确认时暂停。

开始前将本 `SKILL.md` 所在目录绝对路径记为 `SKILL_DIR`；所有自带脚本均使用 `python3 "$SKILL_DIR/scripts/<name>.py"` 调用。若当前仓库存在 `AGENTS.md`，仓库硬约束优先。

## 自动适配与上库主流程（默认入口）

按以下 6 个阶段自动推进，详细步骤见 [适配与上库工作流](references/workflow-adaptation.md)：

| 阶段 | 自动执行动作 | 结束判据 | 参考 |
|---|---|---|---|
| 1. 环境与基线 | 探测 NPU/CANN/框架栈；实时查 ModelZoo `master` HEAD 与同类近期样本；固定上游 commit、权重、官方指标与许可证；初始化私有日志 | 参照基线明确、依赖无栈冲突、私有目录建好 | [环境](references/environment-container.md)、[采样](references/modelzoo-sampling.md) |
| 2. 路线与适配 | 用最便宜探针选定路线（`onnx-om`/`ort-cann`/`torch-npu`/`torchair`/`vllm-ascend`/`hybrid`）；最小 patch 上游或补必要入口；跑 `git apply --check`、`py_compile`、`ruff`、`--help` 与数据 fixture | 静态与接口零错误，无隐藏下载或硬编码设备 | [路线选择](references/route-selection.md)、[补丁模式](references/patch-modification-patterns.md) |
| 3. 功能与基线验证 | 干净环境装业务依赖；真实权重与输入跑通 NPU 单样例；跑官方完整 split 精度与 3 次独立 NPU 性能基线（中位数） | 精度对齐官方/参照，NPU 性能基线可复现 | [验证契约](references/validation-contract.md)、[适配经验](references/adaptation-heuristics.md) |
| 4. NPU 性能优化 | `torch_npu.profiler` / `msprof` / `ais_bench --profiler=1` 定位瓶颈；按 ROI 迭代优化（去同步/AICPU -> BF16/FP16/HF32 -> 融合算子 -> TorchAir ACLGraph / ATC 调优）；每轮重跑精度门禁与 3 次中位数测速 | 精度零回归且取得可复现 NPU 加速，记录前后对比 | [性能优化指南](references/performance-optimization.md) |
| 5. 公开文档与重放 | 仅按公开事实编写自包含 `README.md`；跑 `delivery.py check` 与 `audit_readme.py`；组装独立候选并在临时副本按 README 完整重放 | README 可直接复制执行、零内部话术、重放通过 | [交付工作流](references/workflow-delivery.md)、[风格指南](references/style-guide.md) |
| 6. PR 组装与准备 | 运行 `prepare_pr.py` 组装 `ACL_PyTorch/built-in/<category>/<model>`、在 `ModeList.md` 表格追加模型行（不改顶部合计数字）、跑 `modelzoo_pr_quickcheck.py --strict` 与边界双重检查、生成干净的 `PR_DESCRIPTION.md` | 候选目录与 PR 描述全部通过门禁，给出 `git` 提交命令待确认 | [ModelZoo 上库清单](references/modelzoo-delivery.md)、[输出契约](references/output-contract.md) |

## 不可违反的红线

1. **公开 PR 文档与内部过程彻底隔离（最高优先级）**：
   - 内部过程记录（`worklog.json`、`NPU_ADAPTATION.md`、`ACCEPTANCE_PLAN.md`、`delivery-report.json`、`public-facts.json`、`candidate-files.json`、`.ascend-adaptation/`）**只留在私有目录，严禁进入 ModelZoo PR 仓库**。
   - **内部话术严禁渗入 `README.md`、交付脚本注释和 `PR_DESCRIPTION.md`**：禁止出现 `S0`–`S4`、未定级、`target_ready`、`target_audit`、`clean_room_replay`、`L2 迁移对齐`、门禁进度、失败排障尝试、证据 ID 或私有路径（`/tmp/...`、`.ascend-adaptation/...`）。
   - 交付前必须对**候选目录**与 **`PR_DESCRIPTION.md`** 同时运行 `delivery.py check`；检出任何内部术语或私有文件必须立即清理。
2. **绝不伪造 NPU 证据**：默认设备为 NPU（物理卡用 `ASCEND_RT_VISIBLE_DEVICES` 选择）；CPU-only、静态检查、ONNX 导出或脚手架不能宣称为 NPU 验证通过。未在 NPU 实测时用自然语言如实说明限制（例如“已完成 CPU 功能验证，暂缺 Ascend NPU 实测”），不写内部状态码。
3. **性能优化不以牺牲精度为代价**：任何精度模式、融合算子、图编译或 ATC 参数优化都必须通过完整精度回归校验，并以同口径至少 3 次独立 NPU 运行的中位数证明收益。
4. **`ModeList.md` 只增表格行、不改数字**：更新 `ACL_PyTorch/ModeList.md` 时只向对应分类表格添加模型条目，不修改文件顶部的合计数字（由 `prepare_pr.py --update-modelist` 自动处理）。
5. **默认使用官方 Docker 镜像环境**：环境安装默认基于 Docker 容器镜像，优先选用 **vLLM-Ascend 官方镜像**或 **Ascend ModelZoo 社区官方镜像**（已有满足条件的容器可直接复用）；`requirements.txt` 只放业务依赖，不覆盖镜像预装的 `torch`/`torch_npu`/`torchvision`/`torchaudio`。
6. **最小新增脚本与官方下载渠道**：新增脚本尽量少，**能通过 patch 上游解决的就不要新增脚本**；**准备权重不要编写下载脚本**，直接在 README 中给出可执行命令行命令。下载优先使用 **Hugging Face (`hf` / `huggingface-cli`)** 或 **ModelScope (`modelscope`)** 官方命令；若资源不在这两个平台，尽量直接使用 `curl` 或 `wget` 下载。**严禁在公开文档或脚本中提及 `hf-mirror`、`HF_ENDPOINT` 等国内镜像站说明**。

## 关键脚本命令

```bash
# 1. 初始化/查看私有项目日志（默认位于 <workspace>/.ascend-adaptation/<project-id>/）
python3 "$SKILL_DIR/scripts/project_log.py" init \
  --workspace <工作区> --project-id <category>__<model> \
  --model-url <URL> --target-path ACL_PyTorch/built-in/<category>/<model>
python3 "$SKILL_DIR/scripts/project_log.py" summary --workspace <工作区> --project-id <category>__<model>

# 2. 公开边界与 README 审计（拦截 S0-S4/内部文档/未定义占位符/URL 遗漏）
python3 "$SKILL_DIR/scripts/delivery.py" check <模型目录>/README.md
python3 "$SKILL_DIR/scripts/audit_readme.py" <模型目录>/README.md

# 3. 一键组装干净 ACL 候选、追加 ModeList 表格行（不改数字）、双重门禁校验并生成零内部话术 PR_DESCRIPTION.md
python3 "$SKILL_DIR/scripts/prepare_pr.py" \
  --source-dir <工作区模型目录> \
  --repo-dir <本地 ModelZoo-PyTorch 仓库> \
  --target-path ACL_PyTorch/built-in/<category>/<model> \
  --workspace <工作区> --project-id <category>__<model> \
  --update-modelist
```

## 接手续跑、检视与检视修改

- **接手已有工程（resume）**：先运行 `project_log.py summary` 并复核已有产物与 README，从尚未完成的阶段继续，不重建日志、不重复执行仍有效的昂贵评测；日志规范见 [项目日志](references/adaptation-process-log.md)。
- **检视（只读 review）**：**严格只读，不修改仓内任何源码、脚本、README 或 `ModeList.md`**。按 [内容审阅](references/content-review.md)、[审阅清单](references/review-checklist.md) 与 [ModelZoo 上库清单](references/modelzoo-delivery.md) 逐项核对，运行 `delivery.py check`、`audit_readme.py` 与 `modelzoo_pr_quickcheck.py --strict`，输出逐项 findings、严重级别、修复建议，以及是否建议进入重构的判定。
- **检视修改（review & fix / 整改）**：允许直接修改代码与文档。执行时先做以下检查：
  1. **常规必查并就地修复项**：
     - 公开 `README.md` / `PR_DESCRIPTION.md` / 代码注释中混入 `S0`–`S4`、`target_ready`、`worklog`、`NPU_ADAPTATION.md`、`ACCEPTANCE_PLAN.md`、私有路径等内部过程话术；
     - 公开文档或脚本中提及 `hf-mirror.com`、`HF_ENDPOINT` 等国内镜像站说明，或未按“HF / ModelScope 官方命令优先，其他来源优先 `curl` / `wget`”书写下载命令；
     - 容器启动未使用官方 Docker 镜像（`vllm-ascend` / ModelZoo 社区官方镜像），或使用 `${CONTAINER:-...}` / `${WORKDIR:-...}` 等默认值写法而非显式 `export`；
     - 存在本可用上游 patch 替代的多余脚本，或存在专门的权重下载脚本（删掉脚本改为 README 命令行）；
     - `ACL_PyTorch/ModeList.md` 改动了顶部合计数字（恢复顶部数字，只保留新增模型表格行）；
     - 性能测试口径未优先对齐官方/GPU 测试方法，或无根据地编造峰值 HBM。
  2. **差版本自动升级重构（Rebuild Trigger）**：检视修改首轮先做 **5 项结构性体检**；只要命中任意一条，**解除“局部修补”限制，直接切入完整 6 阶段主流程推倒重构**（仅复用本地已有权重、数据集和仍有效的参照证据），直至达到与从头实现同等的上库质量：
     - **路线/设备错误**：路线明显不合理或核心计算误落 CPU；
     - **非最小侵入**：直接拷贝/魔改上游代码而非最小 patch，或冗余包装/下载脚本泛滥；
     - **性能未优化**：仅停留在低效基线，未经过 NPU Profiling 与性能优化闭环；
     - **验证缺失或不可信**：无官方/GPU 同口径精度与性能验证，或结果无法复现；
     - **README 严重残缺**：超过半数核心章节缺失、命令不可执行或结构混乱，局部修补成本高于按标杆重写。

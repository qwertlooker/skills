# ModelZoo 自动适配、优化与上库工作流

本工作流专注于 **Ascend ModelZoo-PyTorch (`ACL_PyTorch/built-in/<category>/<model>`)** 的端到端模型交付。用户提出要适配某个模型（给出模型名称、Hugging Face / GitHub URL 或本地路径）后，自动按 **6 个阶段**连续推进，直到准备好干净、零内部话术的上库 PR。

## 1. 自主推进与人工确认边界

- **默认全自动执行**：环境探测、目标仓基线与同类样本采样、上游与权重审计、路线探针、最小 patch/脚本编写、静态与接口检查、功能与完整精度/性能评测、NPU profiling 与性能优化迭代、自包含文档编写、边界检查、独立候选组装与重放、PR 组装与描述生成。
- **仅在硬阻塞时暂停询问用户**：
  1. 本地/容器无 Ascend NPU 或 `torch_npu` 不可用（完成可做的 CPU 参照与静态准备，如实报告缺口，不伪造 NPU 结果）。
  2. 权重或数据集需要私有 token、人工协议授权或内网地址。
  3. 许可证/再分发条款与 ModelZoo 冲突。
  4. 最终 `git push` 到远端或在 GitCode 创建正式 PR 前，展示变更摘要与 `PR_DESCRIPTION.md` 请用户确认。

## 2. 阶段 1：环境探测、目标仓基线与上游审计

1. **探测与准备 Docker 运行环境**（参考 `environment-container.md`）：默认基于 Docker 镜像部署，优先选用 **vLLM-Ascend 官方镜像**或 **Ascend ModelZoo 社区官方镜像**；检查 `npu-smi info`、`ASCEND_RT_VISIBLE_DEVICES`、对外硬件型号、CANN、Python、`torch`/`torch_npu`、`atc`、`ais_bench`、`torchair`、`vllm` 等实际可用组件。读取当前仓适用的 `AGENTS.md`。
2. **查询 ModelZoo 基线与近期样本**（参考 `modelzoo-delivery.md`、`modelzoo-sampling.md`）：
   ```bash
   git ls-remote https://gitcode.com/Ascend/ModelZoo-PyTorch.git refs/heads/master
   python3 "$SKILL_DIR/scripts/modelzoo_sampler.py" --count 10 --category <category> \
     --keyword <route-or-task> --out /tmp/modelzoo-samples.md
   ```
   确认拟合入路径 `ACL_PyTorch/built-in/<category>/<model>` 是否已存在及本次范围。
3. **审计上游并建立参照**：
   - 固定上游 commit/revision、模型变体、权重 revision/SHA256、config/tokenizer/辅助模型与 license。
   - 盘点官方数据集/split、样本规模、metric、evaluator、预后处理与解码参数。
   - **改动前留下可判错参照**：保存未改上游在代表性输入上的输出或官方指标依据（见 `validation-contract.md`）。
   - 审计依赖文件（`requirements.txt`/`setup.py`/`pyproject.toml`），确保不覆盖镜像配套 CANN 框架栈。
4. **初始化私有记录**：所有过程文档（`worklog.json`、`NPU_ADAPTATION.md`、`ACCEPTANCE_PLAN.md`）统一放在项目私有目录 `<workspace>/.ascend-adaptation/<category>__<model>/`，严禁放入待提交的 ModelZoo 目录。

## 3. 阶段 2：路线探针与最小静态适配

1. 读取 `route-selection.md`，用最便宜的探针验证关键阻塞点，选定 `onnx-om`、`ort-cann`、`torch-npu`、`torchair`、`vllm-ascend` 或 `hybrid`。
2. 需要骨架时按已选路线初始化，已有工程优先直接最小修补（不用脚手架覆盖已有实现）：
   - **新增脚本尽量少**：优先基于固定 commit patch 上游已有入口（生成可重复 `diff.patch` / `<model>_NPU.patch`），**能用 patch 解决就不要新增脚本**，不为了目录整齐复制冗余 wrapper；参考 `patch-modification-patterns.md`。
   - **权重准备不写脚本**：直接由 README 给出 `hf download` / `huggingface-cli download` 或 `modelscope download` 官方命令；若资源不在 Hugging Face 或 ModelScope 上，尽量直接使用 `curl` 或 `wget`，不要新增权重下载脚本。
   - 默认 `--device npu`，选卡用 `ASCEND_RT_VISIBLE_DEVICES`，保持 CPU/CUDA 原行为，不静默 fallback。
   - `requirements.txt` 只放业务依赖，不重装镜像 `torch`/`torch_npu`/`torchvision`/`torchaudio`。
   - 数据准备与推理/评测解耦，支持离线复用且缺文件严格失败。
   - 脚本与注释按 `style-guide.md` 与 `adaptation-heuristics.md` 保持简洁、无 `sys.exit()` 滥用、子进程错误必传播、原生推理会话在 `finally`/上下文退出释放资源。
3. 执行静态与接口验证：`git apply --check`、`python3 -m py_compile`、`ruff check`（零错误）、各入口 `--help`、数据最小 fixture dry run。

## 4. 阶段 3：功能验证与 NPU 精度/性能基线

1. **真实单样例功能验证**：在干净环境中安装业务依赖，用真实权重与输入在 Ascend NPU 上跑通端到端输出，确认计算确实落在 NPU 且输出含义正确。若输出偏离，按 `validation-contract.md` 逐层定位（预处理 -> 中间激活 -> 解码）。
2. **NPU 完整精度基线**：使用与官方一致的 checkpoint、完整 split、预后处理和 evaluator 评测；先校准 compare/判定脚本能拒绝已知错误结果（可用 `project_log.py check-report` 复核 JSON 报告）。若官方基线不可比或 patch 改变语义，补同环境 `--device cpu` 精度对照。
3. **NPU 性能基线**：优先采用与官方/GPU 口径对齐的测试方法，区分纯模型（前后 `torch.npu.synchronize()`）与端到端计时，剔除首次编译/warmup，**至少独立运行 3 次并报告中位数**，记录每次结果与 batch/并发（峰值显存按需记录，非必选项）。

## 5. 阶段 4：昇腾 NPU 性能优化闭环

在精度与性能基线确立后，**自动执行性能优化闭环**（详细清单见 `performance-optimization.md`）：

1. **Profile 定位瓶颈**：
   - `torch_npu`/`TorchAir`：`torch_npu.profiler` / `msprof` 分析 Host 调度空隙、AICPU/CPU fallback、未融合小算子与拷贝开销；
   - `ONNX/OM`：`ais_bench --profiler=1` + ATC `fusion_result.json`；
   - `vLLM-Ascend`：TTFT/TPOT/吞吐、图捕获与 KV Cache 利用率。
2. **按 ROI 迭代优化**：
   - 消除循环内隐式同步与 AICPU/CPU fallback -> 混合精度（BF16/FP16/HF32/ATC 精度模式） -> `torch_npu` 融合算子 -> `TorchAir` ACLGraph / GE 图编译或 ATC 调优 -> 数据/流水线重叠。
3. **严格回归门禁**：
   - 每次改动后重跑 **完整 NPU 精度评测**（超阈值立即回滚）+ **3 次独立 NPU 性能测速（中位数）**。
   - 性能提升不足 2% 且显著增加复杂度的改动予以回滚。
   - 用 `project_log.py add-evidence --type perf_optimization` 记录有效优化前后对比，并刷新最终版精度、性能与 patch 证据。

## 6. 阶段 5：公开文档收口与独立干净目录重放

参考 `output-contract.md`、`style-guide.md`、`workflow-delivery.md` 与 `content-review.md`：

1. **仅以公开事实编写/更新自包含 `README.md`**：
   - 按 `style-guide.md` 中的**ModelZoo 推理指导标准章节与共性要求**组织内容（目录导航、元数据块与输入输出表、3 列配套表与官方 Docker 镜像、集中 `环境变量` 小节、命令行权重/数据下载与目录结构、推理/精度/性能命令+预期输出+参数表+实测表、`适配修改说明` 4 列表与 `公网地址说明` 3 列表）。
   - **严格隔离内部话术与网络限制说明**：`README.md` 与交付脚本中**严禁出现** `S0`–`S4`、未定级、`target_ready`、`L2 迁移对齐`、`worklog.json`、`NPU_ADAPTATION.md`、`ACCEPTANCE_PLAN.md`、`clean_room_replay`、门禁进度、失败尝试、私有路径，以及 `hf-mirror`、`HF_ENDPOINT` 等国内镜像站说明（资源下载优先用 Hugging Face / ModelScope 官方命令，其他来源尽量用 `curl` / `wget`）。
2. **自动边界与文档审计**：
   ```bash
   python3 "$SKILL_DIR/scripts/delivery.py" check <模型源码目录>/README.md
   python3 "$SKILL_DIR/scripts/audit_readme.py" <模型源码目录>/README.md
   ```
3. **独立候选组装与干净目录重放**：
   - 按 `workflow-delivery.md` 用 `delivery.py assemble` 组装独立候选并生成 `delivery-report.json`，在临时副本中严格按 `README.md` 重放最低正式路径，验证零隐藏依赖；交付前用 `delivery.py verify --report <delivery-report.json>` 核对哈希与执行位。

## 7. 阶段 6：PR 组装与零内部话术 PR 描述生成

运行 `prepare_pr.py` 自动完成 ModelZoo 上库组装与双重门禁校验：

```bash
python3 "$SKILL_DIR/scripts/prepare_pr.py" \
  --source-dir <模型源码目录> \
  --repo-dir <本地 ModelZoo-PyTorch 仓库路径> \
  --target-path ACL_PyTorch/built-in/<category>/<model> \
  --workspace <工作区> \
  --project-id <category>__<model> \
  --model-name <模型展示名> \
  --update-modelist
```

脚本自动完成：
1. 仅复制正式公开交付文件到 `ACL_PyTorch/built-in/<category>/<model>`（自动排除内部过程文档、日志、权重、cache、`upstream/`）。
2. 更新 `ACL_PyTorch/ModeList.md`：只在对应分类表格中追加模型行，**不修改顶部合计数字**。
3. 生成**完全去除内部过程话术**的 `PR_DESCRIPTION.md`（输出至项目私有目录，不污染仓库），并对**候选目录**与 **`PR_DESCRIPTION.md`** 同时执行 `delivery.py check`、`audit_readme.py` 与 `modelzoo_pr_quickcheck.py --strict`——只要检出任何 S0–S4/内部术语/私有路径即非零拦截。
4. 汇总交付文件、最终精度与优化前后 NPU 性能对比、`PR_DESCRIPTION.md` 路径和可直接执行的 `git` 提交命令，待用户确认后推送并提 PR。

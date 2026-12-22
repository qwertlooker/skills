# Ascend NPU 性能优化闭环指南

在达到 **S3 基线**（NPU 完整精度通过 + 3 次独立性能基线已记录）后，进入本性能优化阶段。目标是在**不破坏精度门禁、不引入未声明 CPU fallback、不牺牲可复现性**的前提下，系统化提升模型在昇腾 NPU 上的吞吐或降低时延。

## 1. 优化闭环原则

每次优化迭代必须遵守固定闭环：

```text
Baseline (S3) -> Profile 定位瓶颈 -> 单项高收益优化 -> 精度回归门禁 -> 3 次独立 NPU 性能测速 -> 保留或回滚 -> 记录 worklog.json
```

硬约束：
1. **先定位再优化**：禁止盲改代码；先用 profiler 识别真实耗时热点（AI Core / AI CPU / Host 调度 / H2D-D2H / Graph Break）。
2. **精度门禁不可突破**：任何精度模式调整（FP16/BF16/HF32/量化）、融合算子替换或 ATC 融合开关，都必须重新运行完整精度评测并与 `ACCEPTANCE_PLAN.md` 阈值比对。精度超阈立即回滚。
3. **同口径 3 次中位数对比**：优化前后必须使用完全相同的硬件、batch、序列/输入尺寸、warmup、loop、同步边界和计时口径，至少独立运行 3 次取中位数。
4. **收益-复杂度权衡**：单项改动若性能提升不足 2%（或落入运行噪声内）且显著增加 patch 维护复杂度，应回滚并在 `worklog.json` 记录原因。
5. **证据留痕**：通过 `project_log.py add-evidence --type perf_optimization` 记录优化前后的命令、指标对比、日志与产物；重要路线或开关决策用 `add-decision` 记录；最终更新 `npu_accuracy` 与 `npu_performance` 证据使 README/PR 数字完全一致。

## 2. 性能采集与瓶颈定位

### 2.1 `torch_npu` / `TorchAir` 路线

使用 `torch_npu.profiler` 采集短窗口（例如 warmup 后采集 3–5 step，避免 trace 过大）：

```python
import torch
import torch_npu

experimental_config = torch_npu.profiler._ExperimentalConfig(
    aic_metrics=torch_npu.profiler.AiCMetrics.PipeUtilization,
    profiler_level=torch_npu.profiler.ProfilerLevel.Level1,
    l2_cache=False,
)
with torch_npu.profiler.profile(
    activities=[
        torch_npu.profiler.ProfilerActivity.CPU,
        torch_npu.profiler.ProfilerActivity.NPU,
    ],
    schedule=torch_npu.profiler.schedule(wait=1, warmup=2, active=3, repeat=1),
    on_trace_ready=torch_npu.profiler.tensorboard_trace_handler("./prof_out"),
    record_shapes=True,
    profile_memory=True,
    with_stack=False,
    experimental_config=experimental_config,
) as prof:
    for step in range(6):
        run_one_step()
        torch.npu.synchronize()
        prof.step()
```

重点检查导出目录中的 `kernel_details.csv`、`op_statistic.csv` 和 `trace_view.json`：
- **Host-Bound（大量空隙/泡）**：Python 调度开销大、频繁 `.item()`/`.cpu()` 触发同步，或未启用图模式/ACLGraph。
- **AI CPU / CPU Fallback 占比高**：存在 NPU 不支持或低效 dtype（如 `int64` 索引、`float64`、`complex`）导致回落到 AI CPU 或 Host CPU。
- **AI Core 利用率低（大量碎片小算子）**：Attention、RMSNorm、RoPE、SwiGLU、LayerNorm 等未融合。
- **Memory-Bound / 拷贝开销高**：频繁 H2D/D2H 拷贝、动态申请释放显存、未对齐的 layout 转换（TransData）。

### 2.2 `ONNX -> ATC -> OM` 路线

- 使用 `ais_bench --model model.om --profiler=1` 或 `msprof --output=./prof_om --application="..."` 采集 OM 算子耗时。
- 检查 ATC 生成的 `fusion_result.json` 与转换日志，确认关键子图（Attention/MatMul/Conv+BN+Relu/GELU）是否成功融合，是否存在大量 `TransData` 或 `AICPU` 节点。

### 2.3 `vLLM-Ascend` 路线

- 分别统计 TTFT（首字时延）、TPOT（生成时延）、总吞吐（tokens/s）、请求成功率与峰值显存。
- 检查是否误开 `--enforce-eager` 禁用了图捕获、KV Cache 利用率是否偏低、prefill 与 decode 是否互相阻塞。

## 3. 按 ROI 排序的昇腾 NPU 优化清单

### 优先级 1：消除隐式同步与 CPU/AICPU Fallback（通常收益最大且无精度损失）

- **消除循环内隐式同步**：移除推理/解码循环中的 `.item()`、`.cpu()`、`bool(tensor)`、`torch.nonzero()`（能用掩码替代时）及高频日志打印。
- **消除 `float64` / `int64` 触发的 AICPU**：检查输入和中间张量 dtype，将不必要的 `float64` 转为 `float32`，索引与 shape 计算在安全范围内使用 `int32`。
- **异步数据传输与内存复用**：输入张量使用 `pin_memory()` + `.to("npu", non_blocking=True)`；自回归解码/循环推理预分配静态 buffer 或固定 KV Cache 避免反复显存重分配。
- **减少 Hybrid 跨设备拷贝**：若 pipeline 中某子模块在 CPU，合并前后处理或将轻量预处理迁移至 NPU，减少 H2D/D2H 往返次数。

### 优先级 2：精度模式与矩阵计算加速

- **混合精度（FP16 / BF16）**：
  - Atlas 800I A2 / A3 等新架构原生支持 `bfloat16`，数值范围广、溢出风险低，优先评估 `bf16`；
  - Atlas 300I Duo 等设备优先评估 `float16`（需关注 softmax/norm 等易溢出层的 `fp32` 保持）。
- **HF32 开关**（仅在精度门禁通过时启用）：
  ```python
  torch.npu.matmul.allow_hf32 = True
  torch.npu.conv.allow_hf32 = True
  ```
- **ATC 精度模式**：根据模型特性与精度基线尝试 `--precision_mode_v2=mixed_float16`、`mixed_bfloat16` 或 `allow_fp32_to_fp16`；若局部算子掉点，通过 `--keep_dtype=<op_list.txt>` 保持敏感算子为 FP32，而不是整网退回 FP32。

### 优先级 3：昇腾融合算子替换（`torch_npu` 路线）

当 profile 显示 Attention、Norm、RoPE、激活函数占比较高时，优先替换为 `torch_npu` 原生融合算子（按实际 `torch_npu` 版本确认接口签名与 layout）：
- **Attention**：`torch_npu.npu_fusion_attention`、`torch_npu.npu_prompt_flash_attention`、`torch_npu.npu_incre_flash_attention`（或 `F.scaled_dot_product_attention` 走 NPU 融合后端）。
- **Norm**：`torch_npu.npu_rms_norm`、`torch_npu.npu_layer_norm_eval`（或 `npu_add_rms_norm`）。
- **位置编码与激活**：`torch_npu.npu_rotary_mul`、`torch_npu.npu_swiglu`、`torch_npu.fast_gelu`。
- 替换前先做单算子/单层数值对齐，再跑全量精度门禁。

### 优先级 4：图编译与图模式（`TorchAir` / `ACLGraph`）

当 `torch_npu` eager 正确性通过但 Host 调度开销大、AI Core 利用率低时：
- **ACLGraph（`reduce-overhead`）**：适合小 batch、高频小算子（如 LLM/TTS/VLA 解码步），显著降低下发开销：
  ```python
  import torchair as tng
  from torchair.configs.compiler_config import CompilerConfig

  config = CompilerConfig()
  config.mode = "reduce-overhead"
  npu_backend = tng.get_npu_backend(compiler_config=config)
  model = torch.compile(model, backend=npu_backend, dynamic=False)
  ```
- **GE 图编译（`max-autotune` / 默认模式）**：适合计算密集、可做大范围算子融合的前向图；必要时开启编译缓存（`tng.inference.cache_compile`）缩短二次启动耗时。
- **消除 Graph Break**：使用 `TORCH_LOGS="graph_breaks"` 检查断图点，消除推理路径中的动态 Python 控制流、数据依赖分支和外部库调用。
- 必须在 README 中分开报告**首次编译耗时**与**稳定推理性能**。

### 优先级 5：OM / ATC 与 `ais_bench` 专项优化

- **ONNX 图简化**：导出后执行 `onnxsim` / `onnxslim` 或 `MagicONNX` 清理冗余 `Cast`/`Reshape`/`Transpose`/常量折叠，再送入 ATC。
- **ATC 调优参数**：
  - 评估 `--op_select_implmode=high_performance`（需过精度门禁）；
  - 通过 `--fusion_switch_file` 关闭导致掉点或负优化的个别融合规则，而非关闭全部融合；
  - 对 CV 常见小通道输入评估 `--enable_small_channel=1`；
  - 静态最优 batch 优先；动态场景用 `--dynamic_dims` / `--input_shape_range` 合理分档，避免过大档位浪费算力。
- **推理调度**：使用 `ais_bench` 的 `--pipeline`、合理 batch size 与多 stream/多进程并发测试，明确报告最优 batch 与单样本延迟。

### 优先级 6：`vLLM-Ascend` 服务专项优化

- 确保开启图捕获/ACLGraph（避免无故设置 `--enforce-eager`）。
- 调优 `--max-num-batched-tokens`、`--max-num-seqs`、`--gpu-memory-utilization`、chunked prefill 与 automatic prefix caching。
- 若业务允许且精度门禁通过，可评估 W8A8 / KV Cache 量化，并明确标注量化前后精度与吞吐变化。

## 4. 优化记录与交付要求

优化完成后，在 `NPU_ADAPTATION.md` 与 `PR_DESCRIPTION.md` 中保留清晰的优化前后对照表：

| 阶段 | 路线/关键优化项 | 精度指标 | NPU 性能（3次中位数） | 相比基线变化 |
|---|---|---|---|---|
| S3 基线 | 例：`torch_npu` eager (fp32) | 78.42% | 42.1 ms / 23.8 FPS | 1.00x |
| 优化 1 | 例：开启 `bf16` + `allow_hf32` | 78.39% | 19.5 ms / 51.3 FPS | 2.16x |
| 优化 2 | 例：替换 `npu_rms_norm` + `TorchAir reduce-overhead` | 78.38% | 11.2 ms / 89.3 FPS | 3.76x |

`README.md` 默认展示**最终推荐配置**的可直接复现命令和实测精度/性能结果；若存在“默认高精度 vs 高性能开关”，须明确参数与各自实测数据，不混写口径。

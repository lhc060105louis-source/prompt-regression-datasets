# 从官方训练集留出验证集

以下计数按发布的监督样本统计。验证样本全部取自原训练集。逐条比对后，三个测试集的样本 ID 与原测试集完全一致。

| 来源 | 训练 | 验证 | 测试 | 验证占原训练集 |
|---|---:|---:|---:|---:|
| ASAP 2.0 作文评分 | 14,711 | 2,596 | 7,421 | 15.00% |
| NASA C-MAPSS 发动机寿命 | 12,689 | 2,248 | 690 | 15.05% |
| UJIIndoorLoc 室内定位 | 32,240 | 6,060 | 2,222 | 15.82% |

- **ASAP 2.0** 在七个写作题目内分别留出作文。对全文做 Unicode NFKC、大小写和空白归一化后，没有相同作文跨区。来源缺少学生 ID，因此这里衡量的是对新作文的预测能力。官方测试集覆盖其中五个题目。
- **C-MAPSS** 在四个模拟场景内分别留出整台发动机。审计核对了发动机 ID 和每个历史窗口引用的原始传感器行。同一台发动机的所有观测只在一个分区内。
- **UJIIndoorLoc** 使用发布的关联分组，按用户、手机和 UTC 日期组成的采集会话及相同 Wi-Fi 指纹隔离。每次扫描的两个坐标任务共用分区，验证集每个坐标各 3,030 条。这里衡量同一校园中的新采集会话；个别用户、手机或地点可能再次出现。

每层以官方训练样本数的 15% 为目标。使用固定字符串 `official-validation-v1`、来源 ID 和发布分组 ID 的 SHA-256 为各组排序，取样本总数最接近目标的非空前缀，同时至少留一组训练。整个分配过程不读取标签来做划分决定。

## 读取与核验

```python
from scripts.read_dataset import iter_official_holdout

for row in iter_official_holdout("uci_310", "validation"):
    assert row["split"] == "validation"
    # row["task_id"] 区分 map_x 和 map_y。
```

也可按 `sample_id` 将[建议分区表](assignments.csv.gz)与原分片关联。直接调用 `iter_records` 时，`split` 仍表示原始发布分区。使用建议验证集选择模型时，训练数据也应从同一个建议划分读取。

[来源计数](summary.json)和[逐任务、逐层审计](audit.json)记录了核对结果。在仓库根目录运行 `python -m preprocessing.official_validation --verify-only` 可从已发布分片复核分配文件。去掉该参数可重建分配表与审计结果。

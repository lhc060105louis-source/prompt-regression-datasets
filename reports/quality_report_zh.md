# 三领域回归数据 v2.6.0

新增 9 个来源、9 个标量任务和 486,239 条样本。v2.6.0 共有 64 个来源、73 个任务、2,838,975 条样本。下列数量均来自已生成的分片。

| 任务 | 去重前候选 | 发布样本 | 建议训练 | 建议验证 | 建议测试 |
|---|---:|---:|---:|---:|---:|
| [QM9 小分子](../datasets/qm9_qm9/metadata.json) | 130,831 | 130,831 | 91,582 | 19,625 | 19,624 |
| [钙钛矿太阳能电池](../datasets/perovskite_db_perovskite/metadata.json) | 37,910 | 33,800 | 23,660 | 5,070 | 5,070 |
| [Paderborn 电机热测量](../datasets/paderborn_pmsm_pmsm/metadata.json) | 11,061 | 11,061 | 7,737 | 1,670 | 1,654 |
| [NASA OMNI 2 太阳风](../datasets/omni2_omni2/metadata.json) | 10,748 | 10,748 | 7,948 | 1,407 | 1,393 |
| [CaloChallenge 电子能量重建](../datasets/calochallenge2_calochallenge2/metadata.json) | 200,000 | 200,000 | 180,025 | 9,975 | 10,000 |
| [TESS–Keck 系外行星径向速度子集](../datasets/tess_keck_rv_tess_keck_rv/metadata.json) | 54 | 54 | 38 | 8 | 8 |
| [Cornell USCrop 玉米单产](../datasets/cornell_uscrop_uscrop/metadata.json) | 77,477 | 77,477 | 62,361 | 7,859 | 7,257 |
| [芒果近红外光谱](../datasets/mango_nir_mango/metadata.json) | 11,691 | 11,691 | 7,413 | 2,830 | 1,448 |
| [世界银行 WDI 实际 GDP 增速](../datasets/worldbank_wdi_wdi/metadata.json) | 10,577 | 10,577 | 8,500 | 1,045 | 1,032 |

每个来源均已核对原文件哈希。打包校验逐条检查题面 JSON 与输入相等、标签和输入按发布精度与来源候选一致、原始引用保留，以及样本 ID 唯一。新批次的划分表逐条覆盖已发布样本，所有已记录的同组样本和相同可见输入均在同一分区。全库的文件哈希、分片样本数和解压哈希通过发布校验。

QM9 剔除了作者标记的 3,054 个几何不一致分子。246 条与现有 FreeSolv 有结构关联，其所属的 101 个分子式组都进入建议训练集。钙钛矿将相同器件描述和来源论文构成的连通组整体划分，最大组共 17,612 条。

CaloChallenge 将 45 层的沉积能量作为输入，从官方第二份文件按入射能量十分位各留 1,000 条作 Jev 测试，其余 90,000 条参与训练。分片中的 split 标明原文件，训练 Jev 时通过 sample_id 关联本批划分表。OMNI 采用不重叠的 12 小时块。系外行星从原调查的 126 个信号中保留 54 颗、49 个宿主，标签来自同行评议论文的径向速度解，并与 NASA 档案交叉核对。测量误差保存在 measurement_uncertainty 中，仅供核验。

USCrop 的 501 个零单产标签暂未采用。芒果保留作者校准、调参与外部验证分区。WDI 采用固定版本的历史修订值，适用于回顾性跨年评价。

本批训练/验证/测试数字为建议划分。跨任务或跨来源推断仍需在训练前指定留出来源。各任务的筛选、标签来源与局限见上表链接。[批次复现与划分说明](../preprocessing/batch7/README.md) · [划分计数](../splits/batch7/summary.json)

# 玻尔云发布回执（experiment-data-quality）

- 发布时间（UTC）：2026-12-17T18:44:34Z 前后（见各回执 `meta.timestamp`）
- 名称：`experiment-data-quality`
- 版本标签：`1.0.0`（versionNumber 1）
- Skill ID：`2583`
- 草稿修订：`draftRevision=1`
- 已发布版本 ID（`versionId`）：`skillver_X1gbaJ2BQOTyN_i--MijkGX-`
- publish-check：`publishable=true`，`fileCount=7`，`totalSizeBytes=120868`，checksum `9536a041feeafa324a6110356353c3c4a229a869d5ad4dbfd848b3cdc3ff96e6`（sha256-v1）
- 随包文件（7 个，另含 SKILL.md 正文）：`LICENSE`、`README.md`、`references/csv-conventions-and-exit-codes.md`、`references/rules.md`、`scripts/README.md`、`scripts/data_quality_check.py`、`tests/test_data_quality_check.py`
- ZIP 链路：preflight → commit --yes → draft get → draft publish-check → draft publish
  - stagingId：`a08dd024-90d2-4614-9799-67205a19b168`
  - 首次 commit 未带 `--yes` 返回 `CONFIRMATION_REQUIRED`（409），按提示补 `--yes` 后成功。
- 可见性：先 `visibility private`（ok，回执 `visibility: "private"`），再按任务要求尝试 `visibility public`（ok，回执 `visibility: "public"`）；`versions list` 中 `skill.visibility="public"`。
- `bohr skills detail experiment-data-quality`：`currentPublishedVersionId=skillver_X1gbaJ2BQOTyN_i--MijkGX-`，`versioningState=ready`，`scixVisible=false`（科学空间展示开关是平台侧另一个闸门，非本 CLI 可设，待用户在网页端确认是否开启）。

## 原始回执文件

| 文件 | 内容 |
|---|---|
| `output/cloud/01_preflight.json` | preflight 回执（stagingId、无同名冲突） |
| `output/cloud/02_commit.json` | commit 回执（id=2583，draftRevision=1） |
| `output/cloud/03_draft_get.json` | draft get（revision=1，7 个文件） |
| `output/cloud/04_publish_check.json` | publish-check（publishable=true） |
| `output/cloud/05_publish.json` | draft publish（versionId） |
| `output/cloud/06_visibility_private.json` | 设为 private |
| `output/cloud/07_visibility_public_attempt.json` | 尝试并成功设为 public |
| `output/cloud/08_detail.json` | detail 复核 |
| `output/cloud/09_versions.json` | versions list 复核（visibility=public） |

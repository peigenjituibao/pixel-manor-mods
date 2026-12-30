# 像素庄园模组市场

[市场目录](https://raw.githubusercontent.com/peigenjituibao/pixel-manor-mods/main/index.json) · [待审清单](candidates.json) · [审核记录](approvals.json)

## 提交模组

在自己的公开 GitHub 仓库添加主题 `pixel-manor-mod`，发布一个正式 Release。标签如 `v1.0.0`，附件包括一个 ZIP 和 `market.json`，可选 `cover.png` 和 `SHA256SUMS.txt`。ZIP 根目录需包含 `mod.json`。建议使用方形 PNG 作为市场图标。可以参考[豆奶皮肤](https://github.com/peigenjituibao/pixel-manor-dounai-skin)。

GitHub Actions 每日发现候选。维护者审核源码和实际 ZIP 后，按仓库、模组 ID、版本及 ZIP 的 SHA-256 登记。更新需要重新审核。待审清单不用于游戏内展示，审核不代表脚本没有风险。

## 管理

在 main 分支修改 `approvals.json` 会触发工作流。将登记的 `revoked` 改为 `true` 可撤销该版本。也可在 Actions 手动运行 Update mod registry。请勿手改自动生成的目录。

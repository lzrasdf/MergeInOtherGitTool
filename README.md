# MergeInOtherGitTool

这是一个用于“从 A 仓库生成补丁，并在 B 仓库应用补丁”的小工具。

## 功能

1. 在 A 仓库使用 `git diff --binary --full-index` 生成补丁。
2. 在 B 仓库使用 `git apply --reject` 应用补丁。
3. 当 `base_commit == target_commit` 时，自动修正为单提交模式：`target^..target`。
4. 支持 `--summary-only`，只输出关键结果和失败摘要，避免长日志刷屏。

## 设计优点

- 流程清晰：先生成，再应用。
- 支持二进制差异（如 `.bytes`、`.xlsx`）。
- 使用 `--reject`，**文本类**失败 hunk 通常会落到对应路径旁的 `.rej` 文件，便于人工合并。
- **Excel（`.xlsx`）等**在补丁里多为 `GIT binary patch`：当 B 仓库基线与补丁期望的 blob 不一致时，Git 只报「内容哈希不匹配」，**一般不会生成 `.xlsx.rej`**；需对齐 `base_commit` 或手动替换文件。若日志里出现 “Rejected hunk”，多半来自**同补丁里其他文本文件**，不代表每个失败路径都有 `.rej`。
- 内置常见错误防护：
  - 仓库路径不是 git 仓库
  - 提交号不存在
  - 补丁为空

## 文件

- `merge_in_other_git_tool.py`：主脚本。
- `config.example.json`：示例配置。

## 使用命令范例

### 1) 查看帮助

```bash
python3 merge_in_other_git_tool.py --help
```

### 2) 仅生成补丁（命令行参数）

```bash
python3 merge_in_other_git_tool.py generate \
  --repo-a /Users/wepie/metabot-workspace/FirstWar/FirstWarGameX \
  --base-commit <base_sha> \
  --target-commit <target_sha> \
  --patch /Users/wepie/Desktop/Patch-BulletV2/out/bullet_v2.patch
```

### 3) 仅应用补丁（命令行参数）

```bash
python3 merge_in_other_git_tool.py apply \
  --repo-b /Users/wepie/metabot-workspace/FirstWar/TowerDefence \
  --patch /Users/wepie/Desktop/Patch-BulletV2/out/bullet_v2.patch
```

### 4) 一步执行：生成 + 应用（命令行参数）

```bash
python3 merge_in_other_git_tool.py run \
  --repo-a /Users/wepie/metabot-workspace/FirstWar/FirstWarGameX \
  --repo-b /Users/wepie/metabot-workspace/FirstWar/TowerDefence \
  --base-commit <base_sha> \
  --target-commit <target_sha> \
  --patch /Users/wepie/Desktop/Patch-BulletV2/out/bullet_v2.patch
```

### 5) 使用配置文件执行（推荐）

注意：`--config` 必须写在子命令前。

```bash
python3 merge_in_other_git_tool.py --config config.json run
```

使用绝对路径：

```bash
python3 merge_in_other_git_tool.py --config /Users/wepie/Desktop/Patch-BulletV2/MergeInOtherGitTool/config.json run
```

### 6) 只看摘要（避免长日志）

```bash
python3 merge_in_other_git_tool.py --summary-only --config config.json run
```

仅应用时只看摘要：

```bash
python3 merge_in_other_git_tool.py --summary-only apply \
  --repo-b /Users/wepie/metabot-workspace/FirstWar/TowerDefence \
  --patch /Users/wepie/Desktop/Patch-BulletV2/out/bullet_v2.patch
```

### 7) 单提交补丁范例

假设只要提交 `273d0eb8e6e84177e6ed1e358c135690332e3de1`：

```bash
python3 merge_in_other_git_tool.py generate \
  --repo-a /Users/wepie/metabot-workspace/FirstWar/FirstWarGameX \
  --base-commit 273d0eb8e6e84177e6ed1e358c135690332e3de1 \
  --target-commit 273d0eb8e6e84177e6ed1e358c135690332e3de1 \
  --patch /Users/wepie/Desktop/Patch-BulletV2/out/one_commit.patch
```

说明：工具会自动修正为 `273d0eb...^..273d0eb...`。

## 配置文件示例

```json
{
  "repo_a": "/Users/wepie/metabot-workspace/FirstWar/FirstWarGameX",
  "repo_b": "/Users/wepie/metabot-workspace/FirstWar/TowerDefence",
  "base_commit": "PUT_BASE_COMMIT_HERE",
  "target_commit": "PUT_TARGET_COMMIT_HERE",
  "patch": "/Users/wepie/Desktop/Patch-BulletV2/out/bullet_v2.patch"
}
```

## 失败时会输出什么

当应用失败时，工具会输出“明确原因摘要”，包括：

- 文件已存在冲突数量
- 文件内容哈希不匹配数量（常见于二进制文件）
- 目标文件不存在数量
- `patch does not apply` 数量
- `Rejected hunk` 数量（仅表示文本 hunk 被拒绝；与是否对每个失败文件都产生 `.rej` 不是一回事，二进制失败常无 `.rej`）
- 结论建议（通常是基线差异过大，建议缩小范围并调整 base）

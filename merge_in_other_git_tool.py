#!/usr/bin/env python3
"""从 A 仓库生成补丁，并应用到 B 仓库。"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional


class ToolError(Exception):
    pass


class Logger:
    def __init__(self, summary_only: bool) -> None:
        self.summary_only = summary_only

    def print(self, message: str) -> None:
        print(message)

    def verbose(self, message: str) -> None:
        if not self.summary_only:
            print(message)

    def dump_process_output(self, result: subprocess.CompletedProcess[str]) -> None:
        if self.summary_only:
            return
        if result.stdout:
            print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
        if result.stderr:
            print(result.stderr, end="" if result.stderr.endswith("\n") else "\n")


def run_cmd(cmd: list[str], *, capture: bool = False, logger: Optional[Logger] = None) -> subprocess.CompletedProcess[str]:
    printable = " ".join(shlex.quote(x) for x in cmd)
    if logger:
        logger.verbose(f"[命令] {printable}")
    else:
        print(f"[命令] {printable}")
    return subprocess.run(
        cmd,
        check=True,
        text=True,
        capture_output=capture,
    )


def assert_git_repo(repo_path: Path, name: str, logger: Logger) -> None:
    if not repo_path.exists() or not repo_path.is_dir():
        raise ToolError(f"{name} 路径不存在或不是目录: {repo_path}")
    try:
        out = run_cmd(["git", "-C", str(repo_path), "rev-parse", "--is-inside-work-tree"], capture=True, logger=logger)
    except subprocess.CalledProcessError as exc:
        raise ToolError(f"{name} 不是 git 仓库: {repo_path}") from exc
    if out.stdout.strip() != "true":
        raise ToolError(f"{name} 不在 git 工作区内: {repo_path}")


def assert_commit_exists(repo_path: Path, commit: str, label: str, logger: Logger) -> None:
    try:
        run_cmd(["git", "-C", str(repo_path), "cat-file", "-e", f"{commit}^{{commit}}"], logger=logger)
    except subprocess.CalledProcessError as exc:
        raise ToolError(f"A 仓库中找不到{label}提交: {commit}") from exc


def normalize_commit_range(repo_a: Path, base_commit: str, target_commit: str, logger: Logger) -> tuple[str, str]:
    if base_commit != target_commit:
        return base_commit, target_commit

    auto_base = f"{target_commit}^"
    logger.print(
        "[提示] 检测到 base_commit 与 target_commit 相同，"
        f"已自动修正为单提交模式: {auto_base}..{target_commit}"
    )

    try:
        run_cmd(["git", "-C", str(repo_a), "cat-file", "-e", f"{auto_base}^{{commit}}"], logger=logger)
    except subprocess.CalledProcessError as exc:
        raise ToolError(
            f"无法自动修正：提交 {target_commit} 的父提交不存在。"
            "这通常发生在根提交（initial commit）。"
        ) from exc

    return auto_base, target_commit


def generate_patch(repo_a: Path, base_commit: str, target_commit: str, patch_path: Path, logger: Logger) -> None:
    assert_git_repo(repo_a, "repo_a", logger)

    base_commit, target_commit = normalize_commit_range(repo_a, base_commit, target_commit, logger)

    assert_commit_exists(repo_a, base_commit, "基线", logger)
    assert_commit_exists(repo_a, target_commit, "目标", logger)

    patch_path.parent.mkdir(parents=True, exist_ok=True)
    diff_range = f"{base_commit}..{target_commit}"
    cmd = ["git", "-C", str(repo_a), "diff", "--binary", "--full-index", diff_range]
    logger.print(f"[信息] 开始生成补丁: {patch_path}")

    with patch_path.open("w", encoding="utf-8", newline="\n") as patch_file:
        printable = " ".join(shlex.quote(x) for x in cmd)
        logger.verbose(f"[命令] {printable} > {patch_path}")
        subprocess.run(cmd, check=True, text=True, stdout=patch_file)

    patch_size = patch_path.stat().st_size
    if patch_size == 0:
        raise ToolError("生成的补丁为空（0 字节），请检查提交范围是否正确。")

    logger.print(f"[完成] 补丁已生成: {patch_path} ({patch_size} bytes)")


def summarize_apply_failure(log_text: str) -> list[str]:
    reasons: list[str] = []

    exists_count = log_text.count("already exists in working directory")
    if exists_count > 0:
        reasons.append(f"有 {exists_count} 处“文件已存在”冲突（补丁把文件当新增，但 B 仓库已存在同名文件）。")

    mismatch_count = log_text.count("does not match the current contents")
    if mismatch_count > 0:
        reasons.append(f"有 {mismatch_count} 处“文件内容哈希不匹配”（常见于二进制文件，基线不一致）。")

    nofile_count = log_text.count("No such file or directory")
    if nofile_count > 0:
        reasons.append(f"有 {nofile_count} 处“目标文件不存在”，通常是目录结构或重命名历史不一致。")

    failed_hunk_count = log_text.count("patch does not apply")
    if failed_hunk_count > 0:
        reasons.append(f"有 {failed_hunk_count} 个 hunk 无法应用（代码上下文差异过大）。")

    reject_hunk_count = log_text.count("Rejected hunk")
    if reject_hunk_count > 0:
        reasons.append(
            f"有 {reject_hunk_count} 个文本类 hunk 被拒绝（Git 一般会在对应源文件旁写入 *.rej，便于人工合并）。"
            "注意：以「GIT binary patch」形式记录的变更（常见如 .xlsx）在基线不一致时通常不会生成 .rej，"
            "只会报哈希不匹配；此时应调整 base_commit 或手动替换该二进制文件，不要依赖 .xlsx.rej。"
        )

    if not reasons:
        reasons.append("git apply 返回非 0，但未匹配到常见模式，请查看上方完整 git 输出。")

    reasons.append("结论：A/B 仓库基线差异较大，建议缩小补丁范围并使用更接近 B 的 base_commit 重新生成。")
    return reasons


def apply_patch(repo_b: Path, patch_path: Path, logger: Logger) -> None:
    assert_git_repo(repo_b, "repo_b", logger)

    if not patch_path.exists() or not patch_path.is_file():
        raise ToolError(f"补丁文件不存在: {patch_path}")
    if patch_path.stat().st_size == 0:
        raise ToolError(f"补丁文件为空: {patch_path}")

    precheck_cmd = ["git", "-C", str(repo_b), "apply", "--check", "--verbose", str(patch_path)]
    logger.verbose(f"[命令] {' '.join(shlex.quote(x) for x in precheck_cmd)}")
    precheck = subprocess.run(precheck_cmd, text=True, capture_output=True)
    logger.dump_process_output(precheck)

    if precheck.returncode == 0:
        logger.print("[完成] 预检查通过，开始应用补丁...")
    else:
        logger.print(
            "[警告] 预检查未通过，仍会执行 --reject；"
            "仅对能以文本 hunk 拒绝的补丁会在工作区留下 *.rej，二进制补丁失败通常不会有 .rej。"
        )

    apply_cmd = ["git", "-C", str(repo_b), "apply", "--reject", str(patch_path)]
    logger.verbose(f"[命令] {' '.join(shlex.quote(x) for x in apply_cmd)}")
    applied = subprocess.run(apply_cmd, text=True, capture_output=True)
    logger.dump_process_output(applied)

    if applied.returncode != 0:
        combined = (applied.stdout or "") + "\n" + (applied.stderr or "") + "\n" + (precheck.stdout or "") + "\n" + (precheck.stderr or "")
        reasons = summarize_apply_failure(combined)
        reason_text = "\n".join(f"- {r}" for r in reasons)
        raise ToolError("补丁应用失败，当前明确原因如下：\n" + reason_text)

    logger.print("[完成] 补丁已应用到 B 仓库。")


def load_json_config(config_path: Path) -> Dict[str, Any]:
    if not config_path.exists() or not config_path.is_file():
        raise ToolError(f"配置文件不存在: {config_path}")
    try:
        with config_path.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as exc:
        raise ToolError(f"配置文件 JSON 格式错误: {config_path}\n{exc}") from exc
    if not isinstance(data, dict):
        raise ToolError("配置文件根节点必须是 JSON 对象")
    return data


def pick_arg(cli_value: Optional[str], config: Dict[str, Any], key: str) -> Optional[str]:
    if cli_value:
        return cli_value
    value = config.get(key)
    if value is None:
        return None
    return str(value)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="在 A 仓库生成补丁并在 B 仓库应用")
    parser.add_argument("--config", help="JSON 配置文件路径", default="")
    parser.add_argument("--summary-only", action="store_true", help="仅输出关键结果与失败摘要，隐藏长日志")

    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="仅在 A 仓库生成补丁")
    gen.add_argument("--repo-a", default="")
    gen.add_argument("--base-commit", default="")
    gen.add_argument("--target-commit", default="")
    gen.add_argument("--patch", default="")

    app = sub.add_parser("apply", help="仅在 B 仓库应用补丁")
    app.add_argument("--repo-b", default="")
    app.add_argument("--patch", default="")

    both = sub.add_parser("run", help="先生成补丁，再应用到 B 仓库")
    both.add_argument("--repo-a", default="")
    both.add_argument("--repo-b", default="")
    both.add_argument("--base-commit", default="")
    both.add_argument("--target-commit", default="")
    both.add_argument("--patch", default="")

    return parser.parse_args()


def required(value: Optional[str], label: str) -> str:
    if value is None or value.strip() == "":
        raise ToolError(f"缺少必填参数: {label}")
    return value


def main() -> int:
    args = parse_args()
    logger = Logger(summary_only=args.summary_only)

    config: Dict[str, Any] = {}
    if args.config:
        config = load_json_config(Path(args.config).expanduser())

    try:
        if args.command == "generate":
            repo_a = required(pick_arg(args.repo_a, config, "repo_a"), "repo_a")
            base = required(pick_arg(args.base_commit, config, "base_commit"), "base_commit")
            target = required(pick_arg(args.target_commit, config, "target_commit"), "target_commit")
            patch = required(pick_arg(args.patch, config, "patch"), "patch")

            generate_patch(Path(repo_a).expanduser(), base, target, Path(patch).expanduser(), logger)
            return 0

        if args.command == "apply":
            repo_b = required(pick_arg(args.repo_b, config, "repo_b"), "repo_b")
            patch = required(pick_arg(args.patch, config, "patch"), "patch")

            apply_patch(Path(repo_b).expanduser(), Path(patch).expanduser(), logger)
            return 0

        if args.command == "run":
            repo_a = required(pick_arg(args.repo_a, config, "repo_a"), "repo_a")
            repo_b = required(pick_arg(args.repo_b, config, "repo_b"), "repo_b")
            base = required(pick_arg(args.base_commit, config, "base_commit"), "base_commit")
            target = required(pick_arg(args.target_commit, config, "target_commit"), "target_commit")
            patch = required(pick_arg(args.patch, config, "patch"), "patch")

            patch_path = Path(patch).expanduser()
            generate_patch(Path(repo_a).expanduser(), base, target, patch_path, logger)
            apply_patch(Path(repo_b).expanduser(), patch_path, logger)
            return 0

        raise ToolError(f"不支持的命令: {args.command}")
    except ToolError as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 2
    except subprocess.CalledProcessError as exc:
        print(f"[错误] 命令执行失败，退出码: {exc.returncode}", file=sys.stderr)
        if exc.stdout and not args.summary_only:
            print(exc.stdout, file=sys.stderr)
        if exc.stderr and not args.summary_only:
            print(exc.stderr, file=sys.stderr)
        return exc.returncode or 1


if __name__ == "__main__":
    sys.exit(main())

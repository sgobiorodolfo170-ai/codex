#!/usr/bin/env python3
"""Generate and maintain docs/project-dashboard.html from live repo state and JSON metadata.

Usage:
    python3 scripts/update_project_dashboard.py          # Regenerate docs/project-dashboard.html
    python3 scripts/update_project_dashboard.py --check  # Exit non-zero if HTML is out of sync
"""

from __future__ import annotations

import argparse
import html
import json
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = REPO_ROOT / "docs" / "project-dashboard-data.json"
OUTPUT_PATH = REPO_ROOT / "docs" / "project-dashboard.html"


def run_git(args: list[str], default: str = "") -> str:
    try:
        res = subprocess.run(
            ["git", *args],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        return res.stdout.strip()
    except Exception:
        return default


def esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def infer_commit_module(subject: str) -> str:
    lower = subject.lower()
    if any(k in lower for k in ("app-server", "app server", "thread/search", "thread/list")):
        return "App Server"
    if any(k in lower for k in ("tui", "status line", "clipboard", "draft")):
        return "TUI / CLI"
    if any(k in lower for k in ("code mode", "code-mode")):
        return "Code Mode"
    if any(k in lower for k in ("guardian", "sandbox", "pty", "execpolicy", "workload identity")):
        return "Sandbox / Security"
    if any(k in lower for k in ("hook", "skill", "plugin", "mcp", "goal")):
        return "Extensions / Hooks"
    if any(k in lower for k in ("subagent", "agent", "reasoning", "settings", "web search")):
        return "Agent Core"
    if any(k in lower for k in ("cloud", "model", "provider", "inference")):
        return "Models / Cloud"
    if any(k in lower for k in ("sdk", "python", "typescript")):
        return "SDK"
    if any(k in lower for k in ("doc", "readme", "changelog", "dashboard")):
        return "Docs"
    return "Core / Infra"


def collect_git_info() -> dict[str, Any]:
    # Exclude dashboard-only sync commits so committing docs/project-dashboard.html
    # does not invalidate its own snapshot or trigger redundant daily commits.
    non_dashboard_scope = ["--", ".", ":(exclude)docs/project-dashboard.html"]

    branch = run_git(["rev-parse", "--abbrev-ref", "HEAD"], "main")
    head_short = run_git(["log", "-1", "--format=%h", "--abbrev=10", *non_dashboard_scope], "unknown")
    head_date = run_git(
        ["log", "-1", "--format=%cd", "--date=format:%Y-%m-%d %H:%M %z", *non_dashboard_scope],
        "unknown",
    )
    head_day = run_git(["log", "-1", "--format=%cd", "--date=short", *non_dashboard_scope], "unknown")
    head_subject = run_git(["log", "-1", "--format=%s", *non_dashboard_scope], "")

    commits_7d = run_git(["rev-list", "--count", "--since=7 days ago", "HEAD", *non_dashboard_scope], "0")
    commits_30d = run_git(["rev-list", "--count", "--since=30 days ago", "HEAD", *non_dashboard_scope], "0")

    authors_30d_raw = run_git(["log", "--since=30 days ago", "--format=%an", *non_dashboard_scope], "")
    authors_30d = sorted({a.strip() for a in authors_30d_raw.splitlines() if a.strip()})

    raw_commits = run_git(
        ["log", "-n", "25", "--format=%H\t%h\t%ad\t%an\t%s", "--date=short", *non_dashboard_scope],
        "",
    )
    commits: list[dict[str, str]] = []
    module_counter: Counter[str] = Counter()
    for line in raw_commits.splitlines():
        parts = line.split("\t", 4)
        if len(parts) != 5:
            continue
        full_sha, short_sha, date_str, author, subject = parts
        pr_match = re.search(r"\(#(\d+)\)", subject)
        pr_num = pr_match.group(1) if pr_match else ""
        module = infer_commit_module(subject)
        module_counter[module] += 1
        commits.append(
            {
                "full_sha": full_sha,
                "sha": short_sha,
                "date": date_str,
                "author": author,
                "subject": subject,
                "pr": pr_num,
                "module": module,
            }
        )

    tags_raw = run_git(["tag", "--sort=-creatordate"], "")
    tags = [t.strip() for t in tags_raw.splitlines() if t.strip()][:8]

    return {
        "branch": branch,
        "head_short": head_short,
        "head_date": head_date,
        "head_day": head_day,
        "head_subject": head_subject,
        "commits_7d": int(commits_7d) if commits_7d.isdigit() else 0,
        "commits_30d": int(commits_30d) if commits_30d.isdigit() else 0,
        "active_authors_30d": len(authors_30d),
        "commits": commits,
        "module_distribution": module_counter.most_common(),
        "tags": tags,
    }


def parse_workspace_crates() -> dict[str, Any]:
    cargo_path = REPO_ROOT / "codex-rs" / "Cargo.toml"
    text = cargo_path.read_text(encoding="utf-8")
    members_match = re.search(r"members\s*=\s*\[(.*?)\]", text, re.S)
    members: list[str] = []
    if members_match:
        members = re.findall(r'"([^"]+)"', members_match.group(1))

    edition_match = re.search(r'edition\s*=\s*"([^"]+)"', text)
    edition = edition_match.group(1) if edition_match else "2024"

    categories: dict[str, list[str]] = {
        "CLI 与终端交互": [],
        "Agent 核心与运行时": [],
        "App Server 与通信协议": [],
        "执行引擎与安全沙箱": [],
        "扩展能力 (ext/* / MCP / Skills / Plugins)": [],
        "模型适配与网络代理": [],
        "状态存储与可观测性": [],
        "基础工具库 (utils/* 等)": [],
    }

    for m in members:
        if m in ("cli", "tui", "arg0", "terminal-detection", "ansi-escape", "user-input"):
            categories["CLI 与终端交互"].append(m)
        elif m.startswith("ext/") or any(
            k in m
            for k in (
                "mcp",
                "skill",
                "plugin",
                "memory",
                "memories",
                "hook",
                "connector",
                "code-mode",
                "mermaid",
                "realtime",
                "voice",
            )
        ):
            categories["扩展能力 (ext/* / MCP / Skills / Plugins)"].append(m)
        elif "app-server" in m or m.startswith("protocol") or m in ("uds", "tcp-tunnel", "websocket-client", "websocket-auth", "codex-experimental-api-macros"):
            categories["App Server 与通信协议"].append(m)
        elif any(k in m for k in ("sandbox", "bwrap", "exec", "apply-patch", "shell-command", "guardian", "hardening", "network-policy", "network-proxy", "file-system", "file-search", "file-watcher", "worktree")):
            categories["执行引擎与安全沙箱"].append(m)
        elif any(k in m for k in ("agent", "core", "config", "features", "prompts", "tools", "tool-call", "turn-", "context", "collaboration", "runtime-agent", "message-board")):
            categories["Agent 核心与运行时"].append(m)
        elif any(k in m for k in ("model", "api", "ollama", "lmstudio", "backend", "cloud", "client", "login", "auth", "secret", "keyring", "http-", "workload-identity")):
            categories["模型适配与网络代理"].append(m)
        elif any(k in m for k in ("state", "thread", "rollout", "history", "otel", "analytics", "diagnostics", "feedback", "statsig", "attachment")):
            categories["状态存储与可观测性"].append(m)
        else:
            categories["基础工具库 (utils/* 等)"].append(m)

    return {
        "total": len(members),
        "edition": edition,
        "categories": categories,
    }


def collect_toolchains() -> dict[str, str]:
    info: dict[str, str] = {}

    rust_tc = REPO_ROOT / "codex-rs" / "rust-toolchain.toml"
    if rust_tc.exists():
        m = re.search(r'channel\s*=\s*"([^"]+)"', rust_tc.read_text(encoding="utf-8"))
        info["rust"] = m.group(1) if m else "stable"

    bazel_v = REPO_ROOT / ".bazelversion"
    if bazel_v.exists():
        info["bazel"] = bazel_v.read_text(encoding="utf-8").strip()

    pkg = REPO_ROOT / "package.json"
    if pkg.exists():
        data = json.loads(pkg.read_text(encoding="utf-8"))
        engines = data.get("engines", {})
        info["node"] = engines.get("node", "N/A")
        info["pnpm"] = engines.get("pnpm", "N/A")

    ts_pkg = REPO_ROOT / "sdk" / "typescript" / "package.json"
    if ts_pkg.exists():
        data = json.loads(ts_pkg.read_text(encoding="utf-8"))
        info["ts_sdk"] = f"{data.get('name', '@openai/codex-sdk')} (TS {data.get('devDependencies', {}).get('typescript', '')})"

    py_proj = REPO_ROOT / "sdk" / "python" / "pyproject.toml"
    if py_proj.exists():
        text = py_proj.read_text(encoding="utf-8")
        py_req = re.search(r'requires-python\s*=\s*"([^"]+)"', text)
        cli_bin = re.search(r'openai-codex-cli-bin==([^"\']+)', text)
        info["python"] = py_req.group(1) if py_req else ">=3.10"
        info["python_cli_bin"] = cli_bin.group(1) if cli_bin else "N/A"

    return info


def collect_docs_index() -> list[dict[str, str]]:
    candidates: list[tuple[str, Path, str, str]] = [
        ("核心入口", REPO_ROOT / "README.md", "../README.md", "项目简介、安装方式、快速开始与官方文档索引"),
        ("核心入口", REPO_ROOT / "CHANGELOG.md", "../CHANGELOG.md", "Unreleased 变更与 GitHub Releases 入口"),
        ("核心入口", REPO_ROOT / "SECURITY.md", "../SECURITY.md", "安全漏洞披露与响应策略"),
        ("核心入口", REPO_ROOT / "codex-rs" / "app-server" / "README.md", "../codex-rs/app-server/README.md", "App Server 协议特性、审批检查点、流式检索与兼容性说明"),
        ("核心入口", REPO_ROOT / "sdk" / "typescript" / "README.md", "../sdk/typescript/README.md", "TypeScript SDK (@openai/codex-sdk) 使用说明"),
        ("核心入口", REPO_ROOT / "sdk" / "python" / "README.md", "../sdk/python/README.md", "Python SDK (openai-codex) 使用与生成说明"),
    ]

    docs_dir = REPO_ROOT / "docs"
    doc_descriptions = {
        "install.md": "系统要求、Rust/just/nextest/DotSlash 源码构建与日志调试指南",
        "contributing.md": "社区贡献政策（Issue 优先）、Bug 报告规范与行为准则",
        "config.md": "Codex 配置项与配置文件路径说明",
        "example-config.md": "常用配置模板与示例",
        "getting-started.md": "新手入门与基础工作流",
        "authentication.md": "ChatGPT 账号登录与 API Key 认证配置",
        "sandbox.md": "本地沙箱隔离模式与安全边界说明",
        "exec.md": "非交互模式（codex exec）与 CI 集成说明",
        "execpolicy.md": "命令执行策略与前缀规则说明",
        "skills.md": "Skills 扩展机制与使用方式",
        "slash_commands.md": "TUI 斜杠命令清单",
        "agents_md.md": "AGENTS.md 指令约定说明",
        "CLA.md": "贡献者许可协议说明",
        "license.md": "开源许可证说明",
        "open-source-fund.md": "开源基金支持计划说明",
    }

    for md in sorted(docs_dir.glob("*.md")):
        candidates.append(
            (
                "docs/ 文档",
                md,
                md.name,
                doc_descriptions.get(md.name, "项目文档"),
            )
        )

    entries: list[dict[str, str]] = []
    for group, path, rel_href, fallback_desc in candidates:
        if not path.exists():
            continue
        rel_repo = path.relative_to(REPO_ROOT).as_posix()
        last_mod = run_git(["log", "-1", "--format=%ad", "--date=short", "--", rel_repo], "-")
        size_kb = max(0.1, round(path.stat().st_size / 1024, 1))
        entries.append(
            {
                "group": group,
                "path": rel_repo,
                "href": rel_href,
                "desc": fallback_desc,
                "updated_at": last_mod or "-",
                "size": f"{size_kb:.1f} KB",
            }
        )
    return entries


def parse_unreleased_changelog() -> list[str]:
    changelog = REPO_ROOT / "CHANGELOG.md"
    if not changelog.exists():
        return []
    lines = changelog.read_text(encoding="utf-8").splitlines()
    items: list[str] = []
    in_unreleased = False
    for line in lines:
        if line.strip().lower().startswith("## unreleased"):
            in_unreleased = True
            continue
        if in_unreleased and line.startswith("## "):
            break
        if in_unreleased and line.lstrip().startswith("- "):
            items.append(line.lstrip()[2:].strip())
    return items


STATUS_META = {
    "completed": ("已完成", "badge-green"),
    "done": ("已完成", "badge-green"),
    "accepted": ("已采纳", "badge-green"),
    "released": ("已发布", "badge-green"),
    "in_progress": ("进行中", "badge-blue"),
    "active": ("活跃关注", "badge-amber"),
    "monitoring": ("持续监控", "badge-blue"),
    "todo": ("待开始", "badge-slate"),
    "planned": ("规划中", "badge-purple"),
    "blocked": ("受阻", "badge-red"),
}

PRIORITY_META = {
    "P0": ("P0 · 高优", "prio-p0"),
    "P1": ("P1 · 中优", "prio-p1"),
    "P2": ("P2 · 常规", "prio-p2"),
}


def render_status_badge(status: str) -> str:
    label, cls = STATUS_META.get(status, (status, "badge-slate"))
    return f'<span class="badge {cls}">{esc(label)}</span>'


def render_priority_badge(priority: str) -> str:
    label, cls = PRIORITY_META.get(priority, (priority, "prio-p2"))
    return f'<span class="badge {cls}">{esc(label)}</span>'


def build_html(
    data: dict[str, Any],
    git_info: dict[str, Any],
    crates: dict[str, Any],
    toolchains: dict[str, str],
    docs_index: list[dict[str, str]],
    unreleased_items: list[str],
    generated_at: str,
) -> str:
    meta = data["meta"]
    milestones = data.get("milestones", [])
    todos = data.get("todos", [])
    decisions = data.get("decisions", [])
    risks = data.get("risks", [])
    conventions = data.get("conventions", [])
    releases = data.get("releases", [])

    todo_total = len(todos)
    todo_done = sum(1 for t in todos if t.get("status") in ("done", "completed"))
    todo_in_progress = sum(1 for t in todos if t.get("status") == "in_progress")
    todo_blocked = sum(1 for t in todos if t.get("status") == "blocked")
    risk_open = sum(1 for r in risks if r.get("status") in ("active", "blocked", "monitoring"))
    risk_p0 = sum(1 for r in risks if r.get("severity") == "P0")

    # Architecture crate rows
    crate_cards_html = []
    for cat_name, cat_crates in crates["categories"].items():
        sample = ", ".join(cat_crates[:8])
        if len(cat_crates) > 8:
            sample += f" 等共 {len(cat_crates)} 个"
        crate_cards_html.append(
            f"""
            <div class="subcard">
              <div class="subcard-head">
                <strong>{esc(cat_name)}</strong>
                <span class="badge badge-slate">{len(cat_crates)} crates</span>
              </div>
              <p class="muted small">{esc(sample)}</p>
            </div>
            """
        )

    # Milestones HTML
    milestone_rows_html = []
    for m in milestones:
        pct = int(m.get("progress", 0))
        milestone_rows_html.append(
            f"""
            <div class="card milestone-card">
              <div class="card-top">
                <div>
                  <span class="phase-tag">{esc(m.get("phase", ""))}</span>
                  <h3>{esc(m.get("id", ""))} · {esc(m.get("title", ""))}</h3>
                </div>
                <div class="badge-group">
                  {render_status_badge(m.get("status", "planned"))}
                  {render_priority_badge(m.get("priority", "P1"))}
                </div>
              </div>
              <p>{esc(m.get("summary", ""))}</p>
              <div class="progress-wrap">
                <div class="progress-bar"><div class="progress-fill" style="width:{pct}%"></div></div>
                <span class="progress-text">{pct}%</span>
              </div>
              <div class="meta-strip">
                <span><strong>负责人:</strong> {esc(m.get("owner", "-"))}</span>
                <span><strong>目标日期:</strong> {esc(m.get("target", "-"))}</span>
                <span><strong>更新时间:</strong> {esc(m.get("updated_at", "-"))}</span>
                <span><strong>数据来源:</strong> <code>{esc(m.get("source", "-"))}</code></span>
              </div>
            </div>
            """
        )

    # Todos HTML
    todo_rows_html = []
    for t in todos:
        paths = " ".join(f"<code>{esc(p)}</code>" for p in t.get("related_paths", []))
        status_val = t.get("status", "todo")
        prio_val = t.get("priority", "P1")
        related_search = " ".join(t.get("related_paths", []))
        todo_rows_html.append(
            f"""
            <tr class="todo-row" data-status="{esc(status_val)}" data-priority="{esc(prio_val)}" data-search="{esc((t.get('id','') + ' ' + t.get('title','') + ' ' + t.get('detail','') + ' ' + t.get('owner','') + ' ' + t.get('category','') + ' ' + related_search).lower())}">
              <td><code>{esc(t.get("id", ""))}</code></td>
              <td>
                <div class="cell-title">{esc(t.get("title", ""))}</div>
                <div class="muted small">{esc(t.get("detail", ""))}</div>
                {f'<div class="path-list">{paths}</div>' if paths else ''}
              </td>
              <td>{render_status_badge(status_val)}</td>
              <td>{render_priority_badge(prio_val)}</td>
              <td>{esc(t.get("owner", "-"))}</td>
              <td class="nowrap">{esc(t.get("updated_at", "-"))}</td>
              <td><code class="small">{esc(t.get("source", "-"))}</code></td>
            </tr>
            """
        )

    # Risks HTML
    risk_cards_html = []
    for r in risks:
        risk_cards_html.append(
            f"""
            <div class="card risk-card">
              <div class="card-top">
                <h3>{esc(r.get("id", ""))} · {esc(r.get("title", ""))}</h3>
                <div class="badge-group">
                  {render_status_badge(r.get("status", "monitoring"))}
                  {render_priority_badge(r.get("severity", "P1"))}
                </div>
              </div>
              <p><strong>影响：</strong>{esc(r.get("impact", ""))}</p>
              <p><strong>缓解与下一步：</strong>{esc(r.get("mitigation", ""))}</p>
              <div class="meta-strip">
                <span><strong>负责人:</strong> {esc(r.get("owner", "-"))}</span>
                <span><strong>更新时间:</strong> {esc(r.get("updated_at", "-"))}</span>
                <span><strong>数据来源:</strong> <code>{esc(r.get("source", "-"))}</code></span>
              </div>
            </div>
            """
        )

    # Commits HTML
    commit_modules = sorted({c["module"] for c in git_info["commits"]})
    commit_filter_opts = "".join(
        f'<option value="{esc(mod)}">{esc(mod)}</option>' for mod in commit_modules
    )
    commit_rows_html = []
    upstream_url = meta.get("upstream_url", "https://github.com/openai/codex")
    for c in git_info["commits"]:
        pr_html = (
            f' <a href="{esc(upstream_url)}/pull/{esc(c["pr"])}" target="_blank" rel="noopener">#{esc(c["pr"])}</a>'
            if c["pr"]
            else ""
        )
        commit_rows_html.append(
            f"""
            <tr class="commit-row" data-module="{esc(c['module'])}" data-search="{esc((c['full_sha'] + ' ' + c['sha'] + ' ' + c['author'] + ' ' + c['subject'] + ' ' + c['module']).lower())}">
              <td class="nowrap"><code>{esc(c["sha"])}</code></td>
              <td class="nowrap">{esc(c["date"])}</td>
              <td><span class="badge badge-slate">{esc(c["module"])}</span></td>
              <td>{esc(c["subject"])}{pr_html}</td>
              <td class="nowrap">{esc(c["author"])}</td>
            </tr>
            """
        )

    # Module distribution pills for recent 25 commits
    dist_pills = "".join(
        f'<span class="pill">{esc(mod)} <strong>{cnt}</strong></span>'
        for mod, cnt in git_info["module_distribution"]
    )

    # Docs table HTML
    doc_rows_html = []
    for d in docs_index:
        doc_rows_html.append(
            f"""
            <tr>
              <td><span class="badge badge-slate">{esc(d["group"])}</span></td>
              <td><a href="{esc(d["href"])}"><code>{esc(d["path"])}</code></a></td>
              <td>{esc(d["desc"])}</td>
              <td class="nowrap">{esc(d["size"])}</td>
              <td class="nowrap">{esc(d["updated_at"])}</td>
            </tr>
            """
        )

    # Conventions HTML
    conv_cards_html = []
    for conv in conventions:
        rules_li = "".join(f"<li>{esc(rule)}</li>" for rule in conv.get("rules", []))
        conv_cards_html.append(
            f"""
            <div class="card">
              <h3>{esc(conv.get("category", ""))}</h3>
              <ul class="clean-list">{rules_li}</ul>
              <div class="meta-strip">
                <span><strong>数据来源:</strong> <code>{esc(conv.get("source", "-"))}</code></span>
              </div>
            </div>
            """
        )

    # Decisions HTML
    decision_rows_html = []
    for d in decisions:
        decision_rows_html.append(
            f"""
            <div class="card">
              <div class="card-top">
                <h3>{esc(d.get("id", ""))} · {esc(d.get("title", ""))}</h3>
                {render_status_badge(d.get("status", "accepted"))}
              </div>
              <p><strong>背景与原因：</strong>{esc(d.get("rationale", ""))}</p>
              <p><strong>影响：</strong>{esc(d.get("impact", ""))}</p>
              <div class="meta-strip">
                <span><strong>负责人:</strong> {esc(d.get("owner", "-"))}</span>
                <span><strong>决策时间:</strong> {esc(d.get("date", "-"))}</span>
                <span><strong>数据来源:</strong> <code>{esc(d.get("source", "-"))}</code></span>
              </div>
            </div>
            """
        )

    # Releases HTML
    release_cards_html = []
    for rel in releases:
        hl_items = "".join(f"<li>{esc(h)}</li>" for h in rel.get("highlights", []))
        release_cards_html.append(
            f"""
            <div class="card">
              <div class="card-top">
                <div>
                  <h3>{esc(rel.get("version", ""))}</h3>
                  <span class="muted small">通道：{esc(rel.get("channel", "-"))} · 日期：{esc(rel.get("date", "-"))}</span>
                </div>
                {render_status_badge(rel.get("status", "released"))}
              </div>
              <ul class="clean-list">{hl_items}</ul>
              <div class="meta-strip">
                <span><strong>数据来源:</strong> <code>{esc(rel.get("source", "-"))}</code></span>
              </div>
            </div>
            """
        )

    unreleased_block = ""
    if unreleased_items:
        u_li = "".join(f"<li>{esc(x)}</li>" for x in unreleased_items)
        unreleased_block = f"""
        <div class="subcard" style="margin-top:12px">
          <div class="subcard-head">
            <strong>CHANGELOG.md · Unreleased 自动摘录</strong>
            <span class="badge badge-blue">自动同步</span>
          </div>
          <ul class="clean-list">{u_li}</ul>
        </div>
        """

    tags_note = (
        ", ".join(f"<code>{esc(t)}</code>" for t in git_info["tags"])
        if git_info["tags"]
        else "当前本地克隆未拉取 Git Tags（完整发布历史见上游 GitHub Releases）"
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{esc(meta['project_name'])} · 项目概览看板</title>
  <style>
    :root {{
      --bg: #f6f8fa;
      --surface: #ffffff;
      --surface-alt: #f8fafc;
      --border: #e2e8f0;
      --text: #0f172a;
      --muted: #475569;
      --accent: #2563eb;
      --accent-soft: #eff6ff;
      --green-bg: #dcfce7; --green-fg: #166534;
      --blue-bg: #dbeafe; --blue-fg: #1e40af;
      --amber-bg: #fef3c7; --amber-fg: #92400e;
      --red-bg: #fee2e2; --red-fg: #991b1b;
      --purple-bg: #f3e8ff; --purple-fg: #6b21a8;
      --slate-bg: #f1f5f9; --slate-fg: #334155;
      --radius: 10px;
      --shadow: 0 1px 2px rgba(15, 23, 42, 0.05);
    }}
    * {{ box-sizing: border-box; }}
    html {{ scroll-behavior: smooth; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.6;
      font-size: 14px;
    }}
    a {{ color: var(--accent); text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    code {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-size: 0.88em;
      background: #f1f5f9;
      padding: 1px 5px;
      border-radius: 4px;
      color: #0f172a;
    }}
    pre {{
      background: #0f172a;
      color: #e2e8f0;
      padding: 12px 14px;
      border-radius: 8px;
      overflow-x: auto;
      font-size: 12.5px;
      line-height: 1.55;
      position: relative;
      margin: 8px 0 0;
    }}
    pre code {{ background: transparent; color: inherit; padding: 0; font-size: inherit; }}
    .layout {{ display: flex; min-height: 100vh; }}
    .sidebar {{
      width: 248px;
      flex-shrink: 0;
      background: var(--surface);
      border-right: 1px solid var(--border);
      padding: 20px 14px;
      position: sticky;
      top: 0;
      height: 100vh;
      overflow-y: auto;
    }}
    .brand {{ padding: 0 8px 14px; border-bottom: 1px solid var(--border); margin-bottom: 14px; }}
    .brand h1 {{ margin: 0; font-size: 17px; letter-spacing: -0.01em; }}
    .brand .sub {{ color: var(--muted); font-size: 12px; margin-top: 4px; }}
    .nav-list {{ list-style: none; padding: 0; margin: 0; display: flex; flex-direction: column; gap: 2px; }}
    .nav-list a {{
      display: block;
      padding: 7px 10px;
      border-radius: 6px;
      color: var(--muted);
      font-weight: 500;
      font-size: 13px;
    }}
    .nav-list a:hover, .nav-list a.active {{
      background: var(--accent-soft);
      color: var(--accent);
      text-decoration: none;
    }}
    .sidebar-foot {{
      margin-top: 18px;
      padding: 10px;
      background: var(--surface-alt);
      border: 1px solid var(--border);
      border-radius: 8px;
      font-size: 11.5px;
      color: var(--muted);
    }}
    .main {{
      flex: 1;
      max-width: 1180px;
      padding: 26px 32px 64px;
      margin: 0 auto;
      width: 100%;
    }}
    .hero {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 22px 24px;
      box-shadow: var(--shadow);
      margin-bottom: 20px;
    }}
    .hero-top {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; flex-wrap: wrap; }}
    .hero h2 {{ margin: 0 0 6px; font-size: 22px; }}
    .hero p {{ margin: 0; color: var(--muted); max-width: 820px; }}
    .hero-meta {{ display: flex; flex-wrap: wrap; gap: 14px; margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--border); font-size: 12.5px; color: var(--muted); }}
    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
      gap: 12px;
      margin-bottom: 26px;
    }}
    .kpi {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 14px 16px;
      box-shadow: var(--shadow);
    }}
    .kpi .label {{ font-size: 12px; color: var(--muted); }}
    .kpi .value {{ font-size: 24px; font-weight: 700; margin: 4px 0 2px; letter-spacing: -0.02em; }}
    .kpi .hint {{ font-size: 11.5px; color: var(--muted); }}
    section {{ margin-bottom: 30px; scroll-margin-top: 18px; }}
    .sec-head {{
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      flex-wrap: wrap;
      gap: 8px;
      margin-bottom: 12px;
      border-bottom: 1px solid var(--border);
      padding-bottom: 8px;
    }}
    .sec-head h2 {{ margin: 0; font-size: 17px; }}
    .sec-source {{ font-size: 12px; color: var(--muted); }}
    .grid-2 {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 14px; }}
    .grid-3 {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 12px; }}
    .card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 16px 18px;
      box-shadow: var(--shadow);
    }}
    .card + .card {{ margin-top: 12px; }}
    .grid-2 .card + .card, .grid-3 .card + .card {{ margin-top: 0; }}
    .card h3 {{ margin: 0 0 6px; font-size: 15px; }}
    .card p {{ margin: 6px 0; }}
    .card-top {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; flex-wrap: wrap; }}
    .subcard {{
      background: var(--surface-alt);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 12px 14px;
    }}
    .subcard-head {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 4px; }}
    .badge-group {{ display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }}
    .badge {{
      display: inline-flex;
      align-items: center;
      padding: 2px 8px;
      border-radius: 999px;
      font-size: 11.5px;
      font-weight: 600;
      white-space: nowrap;
    }}
    .badge-green {{ background: var(--green-bg); color: var(--green-fg); }}
    .badge-blue {{ background: var(--blue-bg); color: var(--blue-fg); }}
    .badge-amber {{ background: var(--amber-bg); color: var(--amber-fg); }}
    .badge-red {{ background: var(--red-bg); color: var(--red-fg); }}
    .badge-purple {{ background: var(--purple-bg); color: var(--purple-fg); }}
    .badge-slate {{ background: var(--slate-bg); color: var(--slate-fg); }}
    .prio-p0 {{ background: #fef2f2; color: #b91c1c; border: 1px solid #fecaca; }}
    .prio-p1 {{ background: #fffbeb; color: #b45309; border: 1px solid #fde68a; }}
    .prio-p2 {{ background: #f8fafc; color: #475569; border: 1px solid #cbd5e1; }}
    .phase-tag {{ font-size: 11.5px; color: var(--accent); font-weight: 600; display: block; margin-bottom: 2px; }}
    .progress-wrap {{ display: flex; align-items: center; gap: 10px; margin: 10px 0 8px; }}
    .progress-bar {{ flex: 1; height: 8px; background: #e2e8f0; border-radius: 999px; overflow: hidden; }}
    .progress-fill {{ height: 100%; background: var(--accent); border-radius: 999px; }}
    .progress-text {{ font-size: 12px; font-weight: 600; color: var(--muted); min-width: 34px; text-align: right; }}
    .meta-strip {{
      display: flex;
      flex-wrap: wrap;
      gap: 12px;
      margin-top: 10px;
      padding-top: 8px;
      border-top: 1px dashed var(--border);
      font-size: 12px;
      color: var(--muted);
    }}
    .muted {{ color: var(--muted); }}
    .small {{ font-size: 12.5px; }}
    .nowrap {{ white-space: nowrap; }}
    .table-wrap {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      overflow-x: auto;
      box-shadow: var(--shadow);
    }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ padding: 10px 12px; border-bottom: 1px solid var(--border); text-align: left; vertical-align: top; }}
    th {{ background: var(--surface-alt); font-weight: 600; color: var(--muted); font-size: 12px; white-space: nowrap; }}
    tr:last-child td {{ border-bottom: none; }}
    .cell-title {{ font-weight: 600; margin-bottom: 2px; }}
    .path-list {{ margin-top: 4px; display: flex; flex-wrap: wrap; gap: 4px; }}
    .toolbar {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
      margin-bottom: 10px;
    }}
    .toolbar input, .toolbar select {{
      padding: 6px 10px;
      border: 1px solid var(--border);
      border-radius: 6px;
      background: var(--surface);
      font-size: 13px;
      color: var(--text);
    }}
    .toolbar input {{ min-width: 220px; }}
    .pill-row {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 10px; }}
    .pill {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 999px;
      padding: 3px 10px;
      font-size: 12px;
      color: var(--muted);
    }}
    .arch-diagram {{
      display: grid;
      gap: 10px;
      margin-top: 12px;
    }}
    .arch-layer {{
      border: 1px solid var(--border);
      border-left: 4px solid var(--accent);
      border-radius: 8px;
      background: var(--surface-alt);
      padding: 10px 14px;
    }}
    .arch-layer-title {{ font-weight: 700; font-size: 13px; margin-bottom: 6px; display: flex; justify-content: space-between; }}
    .arch-boxes {{ display: flex; flex-wrap: wrap; gap: 6px; }}
    .arch-box {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 4px 9px;
      font-size: 12px;
    }}
    .clean-list {{ margin: 6px 0 0; padding-left: 18px; }}
    .clean-list li {{ margin-bottom: 5px; }}
    .copy-btn {{
      position: absolute;
      top: 8px;
      right: 8px;
      background: #1e293b;
      color: #cbd5e1;
      border: 1px solid #334155;
      border-radius: 5px;
      padding: 3px 8px;
      font-size: 11px;
      cursor: pointer;
    }}
    .copy-btn:hover {{ background: #334155; color: #fff; }}
    @media (max-width: 900px) {{
      .layout {{ flex-direction: column; }}
      .sidebar {{ position: static; width: 100%; height: auto; border-right: none; border-bottom: 1px solid var(--border); }}
      .nav-list {{ flex-direction: row; flex-wrap: wrap; }}
      .main {{ padding: 18px 16px 48px; }}
    }}
  </style>
</head>
<body>
  <div class="layout">
    <aside class="sidebar">
      <div class="brand">
        <h1>{esc(meta['project_name'])} 看板</h1>
        <div class="sub">{esc(meta['repo_slug'])}</div>
      </div>
      <nav>
        <ul class="nav-list">
          <li><a href="#overview">概览与核心指标</a></li>
          <li><a href="#architecture">项目说明与架构</a></li>
          <li><a href="#tech-stack">技术栈与 Crate 分布</a></li>
          <li><a href="#roadmap">迭代路线与里程碑</a></li>
          <li><a href="#todos">待办清单 ({todo_total})</a></li>
          <li><a href="#risks">风险与阻塞 ({risk_open})</a></li>
          <li><a href="#commits">最近提交摘要 ({len(git_info['commits'])})</a></li>
          <li><a href="#docs">项目文档入口 ({len(docs_index)})</a></li>
          <li><a href="#dev-env">开发环境与构建测试</a></li>
          <li><a href="#conventions">规范约定</a></li>
          <li><a href="#decisions">关键架构决策 ({len(decisions)})</a></li>
          <li><a href="#releases">版本记录与自动维护</a></li>
        </ul>
      </nav>
      <div class="sidebar-foot">
        <div><strong>分支:</strong> <code>{esc(git_info['branch'])}</code></div>
        <div><strong>HEAD:</strong> <code>{esc(git_info['head_short'])}</code></div>
        <div><strong>同步基准:</strong> {esc(generated_at)}</div>
        <div style="margin-top:6px">维护命令：<code>just update-dashboard</code></div>
      </div>
    </aside>

    <main class="main">
      <div class="hero" id="overview">
        <div class="hero-top">
          <div>
            <h2>{esc(meta['project_name'])} · 项目进度与工程状态概览</h2>
            <p>{esc(meta['tagline'])}</p>
          </div>
          <div class="badge-group">
            <span class="badge badge-green">活跃迭代中</span>
            <span class="badge badge-blue">{esc(meta['license'])}</span>
          </div>
        </div>
        <div class="hero-meta">
          <span><strong>负责人:</strong> {esc(meta['owner'])}</span>
          <span><strong>最新提交:</strong> <code>{esc(git_info['head_short'])}</code> ({esc(git_info['head_date'])})</span>
          <span><strong>看板同步基准:</strong> {esc(generated_at)}</span>
          <span><strong>数据来源:</strong> <code>git log</code> + <code>Cargo.toml</code> + <code>docs/project-dashboard-data.json</code></span>
        </div>
      </div>

      <div class="kpi-grid">
        <div class="kpi">
          <div class="label">Workspace Crates</div>
          <div class="value">{crates['total']}</div>
          <div class="hint">Rust Edition {esc(crates['edition'])} · {esc(toolchains.get('rust', '-'))}</div>
        </div>
        <div class="kpi">
          <div class="label">近 7 天 / 30 天提交</div>
          <div class="value">{git_info['commits_7d']} / {git_info['commits_30d']}</div>
          <div class="hint">近 30 天活跃贡献者 {git_info['active_authors_30d']} 人</div>
        </div>
        <div class="kpi">
          <div class="label">待办清单进度</div>
          <div class="value">{todo_done} / {todo_total}</div>
          <div class="hint">进行中 {todo_in_progress} · 受阻 {todo_blocked}</div>
        </div>
        <div class="kpi">
          <div class="label">风险与阻塞项</div>
          <div class="value">{risk_open}</div>
          <div class="hint">其中 P0 关键风险 {risk_p0} 项</div>
        </div>
        <div class="kpi">
          <div class="label">项目文档索引</div>
          <div class="value">{len(docs_index)}</div>
          <div class="hint">覆盖 docs/、根文档与 SDK</div>
        </div>
      </div>

      <section id="architecture">
        <div class="sec-head">
          <h2>项目说明与分层架构</h2>
          <span class="sec-source">来源：<code>README.md</code> · <code>codex-rs/Cargo.toml</code> · <code>codex-rs/cli/src/main.rs</code></span>
        </div>
        <div class="card">
          <p>{esc(meta['description'])}</p>
          <div class="arch-diagram">
            <div class="arch-layer">
              <div class="arch-layer-title"><span>1. 交互入口与多端分发层</span><span class="muted small">CLI / TUI / 非交互 / SDK</span></div>
              <div class="arch-boxes">
                <span class="arch-box"><code>codex-rs/cli</code> (Multitool 入口)</span>
                <span class="arch-box"><code>codex-rs/tui</code> (终端交互界面)</span>
                <span class="arch-box"><code>codex-rs/exec</code> (无头/CI 执行)</span>
                <span class="arch-box"><code>codex-cli</code> (@openai/codex npm)</span>
                <span class="arch-box"><code>sdk/typescript</code></span>
                <span class="arch-box"><code>sdk/python</code></span>
              </div>
            </div>
            <div class="arch-layer">
              <div class="arch-layer-title"><span>2. 协议与后台服务层</span><span class="muted small">JSON-RPC / 守护进程 / 远程控制</span></div>
              <div class="arch-boxes">
                <span class="arch-box"><code>app-server</code> &amp; <code>app-server-daemon</code></span>
                <span class="arch-box"><code>app-server-protocol</code> (JSON Schema 源)</span>
                <span class="arch-box"><code>exec-server</code> (独立执行服务)</span>
                <span class="arch-box"><code>tcp-tunnel</code> / <code>uds</code> / <code>websocket-client</code></span>
              </div>
            </div>
            <div class="arch-layer">
              <div class="arch-layer-title"><span>3. Agent 核心编排与扩展层</span><span class="muted small">线程 / 多 Agent / 上下文压缩 / 生态扩展</span></div>
              <div class="arch-boxes">
                <span class="arch-box"><code>codex-rs/core</code> (CodexThread / AgentControl)</span>
                <span class="arch-box"><code>ext/*</code> (MCP / Skills / Memories / Goal / Web Search)</span>
                <span class="arch-box"><code>code-mode*</code> (代码模式宿主)</span>
                <span class="arch-box"><code>hooks</code> &amp; <code>plugin-host</code></span>
                <span class="arch-box"><code>realtime-webrtc</code> / <code>voice-host</code></span>
              </div>
            </div>
            <div class="arch-layer">
              <div class="arch-layer-title"><span>4. 安全沙箱、模型适配与持久化层</span><span class="muted small">OS 隔离 / 策略审批 / 模型路由 / 状态库</span></div>
              <div class="arch-boxes">
                <span class="arch-box"><code>sandboxing</code> / <code>bwrap</code> / <code>linux-sandbox</code> / <code>windows-sandbox-*</code></span>
                <span class="arch-box"><code>execpolicy</code> &amp; <code>guardian-*</code> &amp; <code>network-proxy</code></span>
                <span class="arch-box"><code>codex-api</code> / <code>models-manager</code> / <code>ollama</code> / <code>lmstudio</code></span>
                <span class="arch-box"><code>state</code> (SQLite) / <code>thread-store</code> / <code>rollout*</code> / <code>otel*</code></span>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section id="tech-stack">
        <div class="sec-head">
          <h2>技术栈与 Rust Workspace Crate 分布</h2>
          <span class="sec-source">来源：<code>rust-toolchain.toml</code> · <code>package.json</code> · <code>.bazelversion</code> · <code>pyproject.toml</code></span>
        </div>
        <div class="table-wrap" style="margin-bottom:14px">
          <table>
            <thead>
              <tr><th>维度</th><th>技术选型与锁定版本</th><th>用途说明</th><th>数据来源</th></tr>
            </thead>
            <tbody>
              <tr>
                <td><strong>核心语言</strong></td>
                <td>Rust <code>{esc(toolchains.get('rust', '-'))}</code> (Edition {esc(crates['edition'])})</td>
                <td>全部 CLI、TUI、Agent Core、App Server 与沙箱实现（共 {crates['total']} 个 Crate）</td>
                <td><code>codex-rs/rust-toolchain.toml</code></td>
              </tr>
              <tr>
                <td><strong>前端 / CLI 包装</strong></td>
                <td>Node <code>{esc(toolchains.get('node', '-'))}</code> · pnpm <code>{esc(toolchains.get('pnpm', '-'))}</code></td>
                <td>Monorepo 维护脚本、<code>@openai/codex</code> npm 包装器与 TypeScript SDK</td>
                <td><code>package.json</code></td>
              </tr>
              <tr>
                <td><strong>TypeScript SDK</strong></td>
                <td><code>{esc(toolchains.get('ts_sdk', '@openai/codex-sdk'))}</code> + tsup + Jest</td>
                <td>面向 Node/TS 应用的编程接入 SDK 与 MCP 一致性测试</td>
                <td><code>sdk/typescript/package.json</code></td>
              </tr>
              <tr>
                <td><strong>Python SDK</strong></td>
                <td>Python <code>{esc(toolchains.get('python', '>=3.10'))}</code> · uv · Pydantic v2</td>
                <td>基于 app-server JSON Schema 生成强类型模型（CLI 基线 <code>{esc(toolchains.get('python_cli_bin', '-'))}</code>）</td>
                <td><code>sdk/python/pyproject.toml</code></td>
              </tr>
              <tr>
                <td><strong>构建与环境</strong></td>
                <td>Cargo + Nextest · Bazel <code>{esc(toolchains.get('bazel', '-'))}</code> · Nix Flake · just</td>
                <td>本地快速测试（just/nextest）、CI 远程缓存与基准测试（Bazel RBE）</td>
                <td><code>justfile</code> · <code>.bazelversion</code></td>
              </tr>
              <tr>
                <td><strong>存储与观测</strong></td>
                <td>SQLite (<code>codex-state</code> shim / sqlx) · OpenTelemetry · Rollout Trace</td>
                <td>本地线程历史索引、状态持久化、离线回放与全链路诊断</td>
                <td><code>codex-rs/clippy.toml</code> · <code>codex-rs/state</code></td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="grid-2">
          {''.join(crate_cards_html)}
        </div>
      </section>

      <section id="roadmap">
        <div class="sec-head">
          <h2>迭代路线与里程碑</h2>
          <span class="sec-source">来源：<code>docs/project-dashboard-data.json</code> + 近期合入提交</span>
        </div>
        {''.join(milestone_rows_html)}
      </section>

      <section id="todos">
        <div class="sec-head">
          <h2>待办清单</h2>
          <span class="sec-source">来源：<code>docs/project-dashboard-data.json</code>（支持按状态/优先级/关键词实时筛选）</span>
        </div>
        <div class="toolbar">
          <input type="search" id="todo-search" placeholder="搜索待办标题、编号、负责人或路径..." />
          <select id="todo-status-filter">
            <option value="">全部状态</option>
            <option value="in_progress">进行中</option>
            <option value="todo">待开始</option>
            <option value="blocked">受阻</option>
            <option value="done">已完成</option>
          </select>
          <select id="todo-priority-filter">
            <option value="">全部优先级</option>
            <option value="P0">P0 · 高优</option>
            <option value="P1">P1 · 中优</option>
            <option value="P2">P2 · 常规</option>
          </select>
          <span class="muted small" id="todo-count-label">显示 {todo_total} / {todo_total} 项</span>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>编号</th>
                <th>事项与关联路径</th>
                <th>状态</th>
                <th>优先级</th>
                <th>负责人</th>
                <th>更新时间</th>
                <th>数据来源</th>
              </tr>
            </thead>
            <tbody id="todo-tbody">
              {''.join(todo_rows_html)}
            </tbody>
          </table>
        </div>
      </section>

      <section id="risks">
        <div class="sec-head">
          <h2>风险与阻塞</h2>
          <span class="sec-source">来源：<code>docs/project-dashboard-data.json</code> · CI 配置与近期缺陷追踪</span>
        </div>
        <div class="grid-2">
          {''.join(risk_cards_html)}
        </div>
      </section>

      <section id="commits">
        <div class="sec-head">
          <h2>最近提交摘要（最新 {len(git_info['commits'])} 条）</h2>
          <span class="sec-source">来源：<code>git log -n 25</code>（自动提取，最后同步 HEAD <code>{esc(git_info['head_short'])}</code>）</span>
        </div>
        <div class="pill-row">{dist_pills}</div>
        <div class="toolbar">
          <input type="search" id="commit-search" placeholder="搜索提交摘要、SHA、作者..." />
          <select id="commit-module-filter">
            <option value="">全部模块</option>
            {commit_filter_opts}
          </select>
          <span class="muted small" id="commit-count-label">显示 {len(git_info['commits'])} / {len(git_info['commits'])} 条</span>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr><th>SHA</th><th>日期</th><th>模块归类</th><th>提交摘要</th><th>作者</th></tr>
            </thead>
            <tbody id="commit-tbody">
              {''.join(commit_rows_html)}
            </tbody>
          </table>
        </div>
      </section>

      <section id="docs">
        <div class="sec-head">
          <h2>项目文档入口</h2>
          <span class="sec-source">来源：自动扫描 <code>docs/*.md</code> 与仓库核心文档</span>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr><th>分类</th><th>文档路径</th><th>内容说明</th><th>大小</th><th>最近更新</th></tr>
            </thead>
            <tbody>
              {''.join(doc_rows_html)}
            </tbody>
          </table>
        </div>
      </section>

      <section id="dev-env">
        <div class="sec-head">
          <h2>开发环境与常用构建 / 测试方式</h2>
          <span class="sec-source">来源：<code>docs/install.md</code> · <code>justfile</code> · <code>package.json</code></span>
        </div>
        <div class="grid-2">
          <div class="card">
            <h3>1. 开发环境准备</h3>
            <ul class="clean-list">
              <li><strong>操作系统：</strong>macOS 12+、Ubuntu 20.04+/Debian 10+ 或 Windows 11 (WSL2)，建议 8GB+ 内存。</li>
              <li><strong>Rust 工具链：</strong><code>{esc(toolchains.get('rust', '1.99.1'))}</code>（含 <code>rustfmt</code> / <code>clippy</code> / <code>rust-src</code>）。</li>
              <li><strong>辅助工具：</strong><code>just</code>、<code>cargo-nextest</code>、<code>dotslash</code>；前端/SDK 需 Node <code>{esc(toolchains.get('node', '>=24'))}</code> + pnpm <code>{esc(toolchains.get('pnpm', '10.x'))}</code>；Python SDK 需 <code>uv</code>。</li>
            </ul>
            <pre><button class="copy-btn" data-copy>复制</button><code>cargo install --locked just cargo-nextest dotslash
just install</code></pre>
          </div>
          <div class="card">
            <h3>2. 构建、运行与调试</h3>
            <p class="muted small">根目录 <code>justfile</code> 默认在 <code>codex-rs</code> 下执行，避免传递 <code>--all-features</code>。</p>
            <pre><button class="copy-btn" data-copy>复制</button><code># 编译并启动交互式 CLI / 非交互 exec
just codex "explain this codebase"
just exec "run unit tests"

# 开启 TUI 明文诊断日志
codex -c log_dir=./.codex-log</code></pre>
          </div>
          <div class="card">
            <h3>3. 测试、格式化与 Lint</h3>
            <p class="muted small">推荐按改动 crate 精确运行 nextest，显著缩短反馈周期。</p>
            <pre><button class="copy-btn" data-copy>复制</button><code># 格式化与检查（Rust / Bazel / Python / justfile）
just fmt
just fmt-check
just clippy -p codex-core

# 按 crate 或全量运行 nextest
just test -p codex-tui
just test</code></pre>
          </div>
          <div class="card">
            <h3>4. SDK 与基准测试</h3>
            <p class="muted small">TS/Python SDK 分别在子目录维护，端到端基准测试走 Bazel。</p>
            <pre><button class="copy-btn" data-copy>复制</button><code># TypeScript SDK
pnpm --dir sdk/typescript test

# Python SDK
uv --directory sdk/python run pytest

# 基准冒烟检查
just bench-smoke
just bench-e2e-smoke</code></pre>
          </div>
        </div>
      </section>

      <section id="conventions">
        <div class="sec-head">
          <h2>规范约定</h2>
          <span class="sec-source">来源：<code>codex-rs/clippy.toml</code> · <code>docs/contributing.md</code> · <code>.github/workflows/</code></span>
        </div>
        <div class="grid-3">
          {''.join(conv_cards_html)}
        </div>
      </section>

      <section id="decisions">
        <div class="sec-head">
          <h2>关键架构决策（ADR 摘要）</h2>
          <span class="sec-source">来源：<code>docs/project-dashboard-data.json</code> + 代码库结构实证</span>
        </div>
        {''.join(decision_rows_html)}
      </section>

      <section id="releases">
        <div class="sec-head">
          <h2>版本记录与日常自动维护机制</h2>
          <span class="sec-source">来源：<code>CHANGELOG.md</code> · <code>git tag</code> · <code>.github/workflows/update-project-dashboard.yml</code></span>
        </div>
        <div class="grid-2">
          {''.join(release_cards_html)}
        </div>
        {unreleased_block}
        <div class="card" style="margin-top:12px">
          <div class="card-top">
            <h3>日常自动维护机制</h3>
            <span class="badge badge-green">已配置</span>
          </div>
          <p class="muted small">本看板采用「代码态自动采集 + JSON 人工状态维护」双源融合模式，重复运行幂等，无变化时不产生冗余 diff：</p>
          <ul class="clean-list">
            <li><strong>按需本地同步：</strong>修改 <code>docs/project-dashboard-data.json</code>（待办/里程碑/风险/决策）或合入新代码后，执行 <code>just update-dashboard</code> 或 <code>python3 scripts/update_project_dashboard.py</code> 立即更新页面；CI 可用 <code>--check</code> 校验同步状态。</li>
            <li><strong>每日定时与触发同步：</strong>GitHub Actions 工作流 <code>.github/workflows/update-project-dashboard.yml</code> 每日定时（UTC 01:00 / CST 09:00）、手动 <code>workflow_dispatch</code> 以及 <code>main</code> 分支涉及文档/配置变更时自动重新生成并提交 <code>docs/project-dashboard.html</code>。</li>
            <li><strong>本地 Git Tags：</strong>{tags_note}</li>
          </ul>
          <div class="meta-strip">
            <span><strong>生成器:</strong> <code>scripts/update_project_dashboard.py</code></span>
            <span><strong>人工数据源:</strong> <code>docs/project-dashboard-data.json</code></span>
            <span><strong>工作流:</strong> <code>.github/workflows/update-project-dashboard.yml</code></span>
          </div>
        </div>
      </section>
    </main>
  </div>

  <script>
    // Todo filtering
    (function () {{
      const searchEl = document.getElementById('todo-search');
      const statusEl = document.getElementById('todo-status-filter');
      const prioEl = document.getElementById('todo-priority-filter');
      const countEl = document.getElementById('todo-count-label');
      const rows = Array.from(document.querySelectorAll('.todo-row'));

      function filterTodos() {{
        const q = (searchEl.value || '').trim().toLowerCase();
        const st = statusEl.value;
        const pr = prioEl.value;
        let visible = 0;
        rows.forEach((row) => {{
          const okQ = !q || row.dataset.search.includes(q);
          const okSt = !st || row.dataset.status === st;
          const okPr = !pr || row.dataset.priority === pr;
          const show = okQ && okSt && okPr;
          row.style.display = show ? '' : 'none';
          if (show) visible++;
        }});
        countEl.textContent = `显示 ${{visible}} / ${{rows.length}} 项`;
      }}
      [searchEl, statusEl, prioEl].forEach((el) => el.addEventListener('input', filterTodos));
      [statusEl, prioEl].forEach((el) => el.addEventListener('change', filterTodos));
    }})();

    // Commit filtering
    (function () {{
      const searchEl = document.getElementById('commit-search');
      const modEl = document.getElementById('commit-module-filter');
      const countEl = document.getElementById('commit-count-label');
      const rows = Array.from(document.querySelectorAll('.commit-row'));

      function filterCommits() {{
        const q = (searchEl.value || '').trim().toLowerCase();
        const mod = modEl.value;
        let visible = 0;
        rows.forEach((row) => {{
          const okQ = !q || row.dataset.search.includes(q);
          const okMod = !mod || row.dataset.module === mod;
          const show = okQ && okMod;
          row.style.display = show ? '' : 'none';
          if (show) visible++;
        }});
        countEl.textContent = `显示 ${{visible}} / ${{rows.length}} 条`;
      }}
      searchEl.addEventListener('input', filterCommits);
      modEl.addEventListener('change', filterCommits);
    }})();

    // Copy buttons
    document.querySelectorAll('[data-copy]').forEach((btn) => {{
      btn.addEventListener('click', () => {{
        const code = btn.parentElement.querySelector('code');
        if (!code) return;
        navigator.clipboard.writeText(code.innerText).then(() => {{
          const prev = btn.textContent;
          btn.textContent = '已复制';
          setTimeout(() => (btn.textContent = prev), 1400);
        }});
      }});
    }});

    // Sidebar active section tracking
    (function () {{
      const links = Array.from(document.querySelectorAll('.nav-list a'));
      const sections = links
        .map((a) => document.querySelector(a.getAttribute('href')))
        .filter(Boolean);
      const observer = new IntersectionObserver(
        (entries) => {{
          entries.forEach((entry) => {{
            if (entry.isIntersecting) {{
              links.forEach((a) =>
                a.classList.toggle('active', a.getAttribute('href') === '#' + entry.target.id)
              );
            }}
          }});
        }},
        {{ rootMargin: '-15% 0px -70% 0px' }}
      );
      sections.forEach((s) => observer.observe(s));
    }})();
  </script>
</body>
</html>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate docs/project-dashboard.html")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check whether docs/project-dashboard.html is up to date without modifying it.",
    )
    parser.add_argument(
        "--now",
        action="store_true",
        help="Use current UTC date/time as sync timestamp instead of deterministic HEAD commit date.",
    )
    args = parser.parse_args()

    if not DATA_PATH.exists():
        print(f"Error: missing data file {DATA_PATH}", file=sys.stderr)
        return 1

    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    git_info = collect_git_info()
    crates = parse_workspace_crates()
    toolchains = collect_toolchains()
    docs_index = collect_docs_index()
    unreleased_items = parse_unreleased_changelog()

    if args.now:
        generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    else:
        # Deterministic timestamp anchored to HEAD commit date and latest manual update
        manual_dates = [
            item.get("updated_at", "")
            for group in ("milestones", "todos", "risks")
            for item in data.get(group, [])
            if item.get("updated_at")
        ]
        latest_day = max([git_info["head_day"], *manual_dates], default=git_info["head_day"])
        generated_at = f"{latest_day} (HEAD {git_info['head_short']})"

    rendered = build_html(
        data=data,
        git_info=git_info,
        crates=crates,
        toolchains=toolchains,
        docs_index=docs_index,
        unreleased_items=unreleased_items,
        generated_at=generated_at,
    )

    if args.check:
        if not OUTPUT_PATH.exists():
            print(f"Out of sync: {OUTPUT_PATH} does not exist.", file=sys.stderr)
            return 1
        current = OUTPUT_PATH.read_text(encoding="utf-8")
        if current != rendered:
            print(
                "Out of sync: docs/project-dashboard.html differs from generated output. "
                "Run `just update-dashboard` or `python3 scripts/update_project_dashboard.py`.",
                file=sys.stderr,
            )
            return 1
        print("OK: docs/project-dashboard.html is up to date.")
        return 0

    OUTPUT_PATH.write_text(rendered, encoding="utf-8")
    print(f"Generated {OUTPUT_PATH.relative_to(REPO_ROOT)} ({len(rendered):,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

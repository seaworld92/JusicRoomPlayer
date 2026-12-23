#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 The JusicRoomPlayer Authors
"""
jusic_update.py —— 版本更新检查（以 GitHub / Gitee Releases 为依据）
================================================================================
* 同时查询两个仓库的最新 Release：
      GitHub : https://api.github.com/repos/seaworld92/JusicRoomPlayer/releases/latest
      Gitee  : https://gitee.com/api/v5/repos/seaworld/JusicRoomPlayer/releases/latest
  任一来源失败不影响另一个；两边都取到版本时取较高者作为“最新版本”；
  版本号按数字逐段比较（2.0.10 > 2.0.9，2.1 > 2.0.9，v 前缀自动忽略）。
* 仅用 Python 标准库（urllib / threading），无需 pip 安装任何东西。
* 界面偏好（是否自动检查更新）与主题界面配置共用
  ``%APPDATA%\\JusicRoomPlayer\\ui.json``，键名 ``auto_check_update``，缺省为开启。

可单独在命令行验证：

    python jusic_update.py            # 用当前 VERSION 检查一次并打印结果
    python jusic_update.py 2.0.0      # 假设当前版本是 2.0.0 再检查
"""

import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

# ---- 更新来源（与 publish_release.py 中的仓库保持一致） ---- #
GITHUB_REPO = "seaworld92/JusicRoomPlayer"
GITEE_REPO = "seaworld/JusicRoomPlayer"
GITHUB_LATEST_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
GITEE_LATEST_API = f"https://gitee.com/api/v5/repos/{GITEE_REPO}/releases/latest"
GITHUB_RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases"
GITEE_RELEASES_PAGE = f"https://gitee.com/{GITEE_REPO}/releases"
USER_AGENT = "JusicRoomPlayer-update-checker"
REQUEST_TIMEOUT = 8              # 单个来源的请求超时（秒）；两个来源并行查询

AUTO_CHECK_KEY = "auto_check_update"   # ui.json 中的键：启动时是否自动检查更新


class UpdateCheckError(Exception):
    """查询某个更新来源失败（网络 / HTTP / 返回格式）。"""


# ===================================================================== #
# 版本号解析与比较
# ===================================================================== #
_VERSION_RE = re.compile(r"^\s*[vV]?\s*(\d+(?:\.\d+){0,3})(?:[-+_].*)?\s*$")
_SOURCE_ARCHIVE_RE = re.compile(
    r"^v?\d+(?:\.\d+)+(?:\.zip|\.tar\.gz|\.tgz)$", re.IGNORECASE)


def normalize_version(text) -> str:
    """把 ``v2.0.2`` / ``2.0.2`` / ``release-2.0.2`` 之类的标签规范成 ``2.0.2``。

    识别不出纯数字版本号时返回空字符串。
    """
    if text is None:
        return ""
    raw = str(text).strip()
    if not raw:
        return ""
    match = _VERSION_RE.match(raw)
    if match:
        return match.group(1)
    # 兼容 tag 里带前缀的写法（如 ``release-2.0.2``）：找出其中第一段版本号
    match = re.search(r"(?<![\d.])(\d+(?:\.\d+){1,3})(?![\d.])", raw)
    return match.group(1) if match else ""


def version_tuple(text) -> tuple:
    """转成可比较的整数元组（2.0.2 → (2, 0, 2)，2.1.0 → (2, 1)）。"""
    norm = normalize_version(text)
    if not norm:
        return ()
    parts = [int(p) for p in norm.split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def is_newer(candidate, current) -> bool:
    """candidate 是否比 current 更新（任一无法识别时返回 False）。"""
    left, right = version_tuple(candidate), version_tuple(current)
    if not left or not right:
        return False
    return left > right


# ===================================================================== #
# 网络查询
# ===================================================================== #
def _http_get_json(url, timeout=REQUEST_TIMEOUT):
    """GET 一个 JSON 接口，返回解析后的对象；失败抛 UpdateCheckError。"""
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/plain, */*",
        "Cache-Control": "no-cache",
    })
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace").strip()[:160]
        except Exception:
            pass
        message = f"HTTP {exc.code}"
        if detail:
            message += f"（{detail}）"
        raise UpdateCheckError(message) from exc
    except urllib.error.URLError as exc:
        raise UpdateCheckError(f"网络不可用（{getattr(exc, 'reason', exc)}）") from exc
    except Exception as exc:                 # 超时、连接被重置等
        raise UpdateCheckError(str(exc) or exc.__class__.__name__) from exc
    try:
        return json.loads(raw.decode("utf-8-sig", "replace"))
    except Exception as exc:
        raise UpdateCheckError("返回内容不是有效的 JSON") from exc


def _parse_release(payload, source, repo, page_url):
    """把 GitHub / Gitee 的 Release JSON 统一成同一种结构。

    两个平台字段基本一致：tag_name / name / body / assets[].name +
    browser_download_url；GitHub 多一个 html_url，Gitee 没有（用 releases/tag 拼接）。
    """
    if not isinstance(payload, dict):
        raise UpdateCheckError("返回格式异常")
    tag = str(payload.get("tag_name") or "").strip()
    title = str(payload.get("name") or "").strip()
    version = normalize_version(tag) or normalize_version(title)
    if not version:
        raise UpdateCheckError(f"无法从版本标签识别版本号（{tag or title or '空'}）")
    html_url = str(payload.get("html_url") or "").strip()
    if html_url:
        url = html_url
    elif tag:
        url = f"{page_url.rstrip('/')}/tag/{urllib.parse.quote(tag)}"
    else:
        url = page_url
    assets = []
    for item in payload.get("assets") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        download = str(item.get("browser_download_url") or "").strip()
        if name and download:
            try:
                size = int(item.get("size") or 0)
            except Exception:
                size = 0
            assets.append({"name": name, "url": download, "size": size})
    return {
        "source": source,
        "repo": repo,
        "ok": True,
        "version": version,
        "tag": tag,
        "name": title,
        "url": url,
        "page_url": page_url,
        "notes": str(payload.get("body") or ""),
        "published": str(payload.get("published_at") or payload.get("created_at") or ""),
        "prerelease": bool(payload.get("prerelease")),
        "assets": assets,
        "error": "",
    }


def fetch_github(timeout=REQUEST_TIMEOUT):
    """查询 GitHub 最新 Release。"""
    payload = _http_get_json(GITHUB_LATEST_API, timeout=timeout)
    return _parse_release(payload, "GitHub", GITHUB_REPO, GITHUB_RELEASES_PAGE)


def fetch_gitee(timeout=REQUEST_TIMEOUT):
    """查询 Gitee 最新 Release。"""
    payload = _http_get_json(GITEE_LATEST_API, timeout=timeout)
    return _parse_release(payload, "Gitee", GITEE_REPO, GITEE_RELEASES_PAGE)


def _failed_source(source, page_url, error):
    return {
        "source": source, "repo": "", "ok": False, "version": "", "tag": "",
        "name": "", "url": page_url, "page_url": page_url, "notes": "",
        "published": "", "prerelease": False, "assets": [],
        "error": str(error) or "未知错误",
    }


def check_for_update(current, timeout=REQUEST_TIMEOUT, fetchers=None):
    """并行查询 GitHub 与 Gitee 的最新 Release，与 ``current`` 比较。

    返回字典：
        current      规范化后的当前版本
        ok           是否至少有一个来源查询成功
        latest       最新版本号（没有成功来源时为空）
        has_update   latest 是否比 current 新
        best         版本最高的那个来源记录（含 url / notes / assets）
        sources      两个来源各自的结果（失败时 ok=False 并带 error）
        summary      一行摘要，如 ``GitHub v2.0.3 ｜ Gitee v2.0.3``
        error        全部来源都失败时的错误说明
        checked_at   检查时间
    """
    current_norm = normalize_version(current) or str(current or "").strip()
    if fetchers is None:
        fetchers = [
            ("GitHub", GITHUB_RELEASES_PAGE, lambda: fetch_github(timeout)),
            ("Gitee", GITEE_RELEASES_PAGE, lambda: fetch_gitee(timeout)),
        ]
    results = [None] * len(fetchers)

    def run(index, func):
        try:
            results[index] = func()
        except Exception as exc:            # 单个来源失败不影响另一个
            source, page_url, _ = fetchers[index]
            results[index] = _failed_source(source, page_url,
                                            str(exc) or exc.__class__.__name__)

    threads = []
    for i, (_, _, func) in enumerate(fetchers):
        thread = threading.Thread(target=run, args=(i, func),
                                  name=f"jusic-update-{i}", daemon=True)
        thread.start()
        threads.append(thread)
    for thread in threads:
        thread.join(timeout + 2)
    for i, item in enumerate(results):
        if item is None:                    # 极少数情况下线程没能按时收尾
            source, page_url, _ = fetchers[i]
            results[i] = _failed_source(source, page_url, "请求超时")

    ok_sources = [item for item in results if item.get("ok")]
    best = None
    for item in ok_sources:                 # 版本最高者胜出；并列时取靠前（GitHub）
        if best is None or version_tuple(item["version"]) > version_tuple(best["version"]):
            best = item
    latest = best["version"] if best else ""
    has_update = bool(best and is_newer(latest, current_norm))
    error = ""
    if ok_sources:
        parts = [f"{item['source']} v{item['version']}" for item in ok_sources]
        failed = [item for item in results if not item.get("ok")]
        if failed:
            parts.extend(f"{item['source']} 查询失败" for item in failed)
        summary = " ｜ ".join(parts)
    else:
        summary = ""
        error = "；".join(f"{item['source']}：{item.get('error') or '未知错误'}"
                          for item in results) or "网络不可用"
    return {
        "current": current_norm,
        "ok": bool(ok_sources),
        "latest": latest,
        "has_update": has_update,
        "best": best,
        "sources": results,
        "summary": summary,
        "error": error,
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


# ===================================================================== #
# 展示辅助：更新说明摘录 / 下载附件选择
# ===================================================================== #
def release_notes_excerpt(notes, limit=700) -> str:
    """把 Release 说明（Markdown）整理成适合在文本框里阅读的纯文本摘录。"""
    text = str(notes or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = []
    for line in text.split("\n"):
        item = line.strip()
        if not item or item.startswith("```"):
            continue                         # 空行与代码块围栏
        if re.fullmatch(r"\|?[\s:\-|]+\|?", item) and "-" in item:
            continue                         # Markdown 表格分隔行
        item = re.sub(r"^#{1,6}\s*", "", item)
        if item.startswith("|") and item.endswith("|"):
            cells = [cell.strip() for cell in item.strip("|").split("|")]
            item = " · ".join(cell for cell in cells if cell)
        item = re.sub(r"\*\*(.+?)\*\*", r"\1", item)
        item = re.sub(r"`([^`]*)`", r"\1", item)
        item = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", item)
        if item.upper().startswith("SHA256"):
            break                            # 校验和列表对阅读没帮助，截到这里为止
        if item:
            lines.append(item)
    out = "\n".join(lines)
    if len(out) > limit:
        out = out[:limit].rstrip() + "\n…"
    return out


def _is_source_archive(name: str) -> bool:
    """GitHub / Gitee 自动附带的源码包（如 v2.0.2.zip / v2.0.2.tar.gz），不算发行产物。"""
    return bool(_SOURCE_ARCHIVE_RE.match(str(name or "").strip()))


def pick_asset(release, theme_ui=False, prefer_portable=True):
    """从某个来源的附件里挑出最匹配当前界面的下载项。

    * ``theme_ui``：当前是主题界面版（文件名带 Theme）还是经典界面；
    * ``prefer_portable``：以源码/便携版运行时优先 .zip，以打包好的 exe 运行时优先 .exe。
    找不到合适附件时返回 None。
    """
    assets = [item for item in ((release or {}).get("assets") or [])
              if isinstance(item, dict) and item.get("url")
              and not _is_source_archive(item.get("name"))]
    if not assets:
        return None

    def score(item):
        low = str(item.get("name") or "").lower()
        value = 0
        if ("theme" in low) == bool(theme_ui):
            value += 8                      # 与当前界面一致
        is_zip = low.endswith(".zip")
        if is_zip == bool(prefer_portable):
            value += 4                      # 便携版 / 单文件版
        if is_zip:
            value += 1                      # 兜底偏向便携版
        return value

    return max(assets, key=score)


# ===================================================================== #
# 偏好设置（与主题界面共用 %APPDATA%/JusicRoomPlayer/ui.json）
# ===================================================================== #
def settings_path() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "JusicRoomPlayer", "ui.json")


def load_settings() -> dict:
    try:
        with open(settings_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_settings(data, merge=False) -> bool:
    """写入配置；``merge=True`` 时先读盘再合并，避免覆盖其它模块刚写入的键。"""
    payload = dict(data or {})
    if merge:
        merged = load_settings()
        merged.update(payload)
        payload = merged
    path = settings_path()
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def get_setting(key, default=None):
    return load_settings().get(key, default)


def set_setting(key, value) -> bool:
    return save_settings({key: value}, merge=True)


def auto_check_enabled() -> bool:
    """是否在启动时自动检查最新版本（默认开启，用户取消勾选后为关闭）。"""
    value = load_settings().get(AUTO_CHECK_KEY, True)
    if isinstance(value, str):
        return value.strip().lower() not in ("0", "false", "no", "off", "")
    return bool(value)


def set_auto_check(enabled) -> bool:
    return set_setting(AUTO_CHECK_KEY, bool(enabled))


# ===================================================================== #
# 命令行自测： python jusic_update.py [当前版本号]
# ===================================================================== #
def _cli(argv):
    if argv:
        current = argv[0]
    else:
        try:
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION")
            with open(path, encoding="utf-8") as fh:
                current = fh.read().strip()
        except Exception:
            current = "0.0.0"
    result = check_for_update(current)
    print(f"当前版本: v{result['current']}")
    for item in result["sources"]:
        if item.get("ok"):
            state = "有更新" if is_newer(item["version"], result["current"]) else "已是最新"
            print(f"  {item['source']}: v{item['version']}（{state}）  {item['url']}")
        else:
            print(f"  {item['source']}: 查询失败 — {item['error']}")
    if not result["ok"]:
        print(f"检查更新失败：{result['error']}")
        return 1
    if result["has_update"]:
        print(f"发现新版本: v{result['latest']}（当前 v{result['current']}）")
        asset = pick_asset(result["best"], theme_ui=False, prefer_portable=True)
        if asset:
            print(f"推荐下载: {asset['name']} -> {asset['url']}")
    else:
        print(f"已是最新版本（最新 v{result['latest']}）")
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    sys.exit(_cli(sys.argv[1:]))
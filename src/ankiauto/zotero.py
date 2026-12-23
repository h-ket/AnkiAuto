"""Read-only client for the local Zotero desktop API (Zotero 7+).

The local API is a read-only HTTP service on 127.0.0.1:23119 exposed by the
Zotero desktop client. Reading attachments through it needs no API key; nothing
in this module writes to the Zotero library.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import socket
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from . import __version__
from .parse import RICH_SUFFIXES, TEXT_SUFFIXES

DEFAULT_LOCAL_API = "http://127.0.0.1:23119/api"
ENV_LOCAL_API = "ANKIAUTO_ZOTERO_URL"
LOCAL_API_HOSTS = {"127.0.0.1", "localhost", "::1"}
IMPORTABLE_SUFFIXES = TEXT_SUFFIXES | RICH_SUFFIXES
READ_ITEM_TYPES = {"note", "annotation"}
FILE_LINK_MODES = {"imported_file", "imported_url", "linked_file"}
_KEY_RE = re.compile(r"^[A-Za-z0-9]{6,16}$")
_CONTENT_TYPE_SUFFIX = {
    "application/pdf": ".pdf",
    "application/epub+zip": ".epub",
    "text/html": ".html",
    "application/xhtml+xml": ".html",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "application/rtf": ".rtf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
}


class ZoteroError(RuntimeError):
    """A readable Zotero connection/import failure with a stable code."""

    def __init__(self, code: str, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def _filename(data: dict[str, Any]) -> str:
    raw = str(data.get("filename") or "").replace("\\", "/").split("/")[-1].strip()
    if raw:
        return raw
    title = str(data.get("title") or "attachment").replace("\\", "/").split("/")[-1].strip() or "attachment"
    suffix = Path(title).suffix
    if suffix:
        return title
    ctype = str(data.get("contentType") or "").split(";")[0].strip().lower()
    return title + _CONTENT_TYPE_SUFFIX.get(ctype, "")


def _attachment_info(raw: dict[str, Any]) -> dict[str, Any] | None:
    data = raw.get("data") or {}
    if data.get("itemType") != "attachment":
        return None
    link_mode = str(data.get("linkMode") or "")
    if link_mode and link_mode not in FILE_LINK_MODES:
        return None
    filename = _filename(data)
    suffix = Path(filename).suffix.lower()
    if suffix not in IMPORTABLE_SUFFIXES:
        return None
    return {
        "key": str(raw.get("key") or data.get("key") or ""),
        "title": str(data.get("title") or filename),
        "filename": filename,
        "suffix": suffix.lstrip("."),
        "contentType": str(data.get("contentType") or ""),
        "linkMode": link_mode,
    }


def _creator_summary(data: dict[str, Any], meta: dict[str, Any]) -> str:
    from_meta = str(meta.get("creatorSummary") or "").strip()
    if from_meta:
        return from_meta
    names: list[str] = []
    for creator in data.get("creators") or []:
        if not isinstance(creator, dict):
            continue
        name = str(creator.get("lastName") or creator.get("name") or "").strip()
        if name:
            names.append(name)
    if not names:
        return ""
    return names[0] + (" et al." if len(names) > 1 else "")


def _year(data: dict[str, Any], meta: dict[str, Any]) -> str:
    parsed = str(meta.get("parsedDate") or "")
    match = re.search(r"(1[5-9]\d{2}|20\d{2})", parsed)
    if match:
        return match.group(1)
    match = re.search(r"(1[5-9]\d{2}|20\d{2})", str(data.get("date") or ""))
    return match.group(1) if match else ""


def _item_info(raw: dict[str, Any], attachments: list[dict[str, Any]]) -> dict[str, Any]:
    data = raw.get("data") or {}
    meta = raw.get("meta") or {}
    return {
        "key": str(raw.get("key") or data.get("key") or ""),
        "itemType": str(data.get("itemType") or ""),
        "title": str(data.get("title") or "").strip() or "(无标题)",
        "creators": _creator_summary(data, meta),
        "year": _year(data, meta),
        "attachments": attachments,
    }


def _file_url_to_path(location: str) -> Path:
    if not location or location.lower() == "false":
        raise ZoteroError(
            "file_missing",
            "该 Zotero 附件没有可读取的本地文件（可能是链接附件，或文件尚未下载 / 已被移动）。",
        )
    parsed = urllib.parse.urlsplit(location)
    if parsed.scheme.lower() != "file":
        raise ZoteroError("unsupported_redirect", "Zotero 附件没有指向本机文件")
    if parsed.netloc and parsed.netloc.lower() not in ("", "localhost"):
        raise ZoteroError("unsupported_redirect", "Zotero 附件重定向到了网络共享路径，已拒绝读取。")
    raw = urllib.request.url2pathname(parsed.path)
    if not raw or "\x00" in raw or raw.startswith(("\\\\", "//")):
        raise ZoteroError("unsupported_redirect", "Zotero 附件重定向不是允许的本机绝对路径。")
    path = Path(raw)
    if not path.is_absolute() or ".." in path.parts:
        raise ZoteroError("unsupported_redirect", "Zotero 附件重定向不是允许的本机绝对路径。")
    return path


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirect())


def _validate_local_base_url(value: str) -> str:
    text = str(value or "").strip().rstrip("/")
    if not text or any(ord(ch) <= 32 for ch in text):
        raise ZoteroError("invalid_config", "Zotero 本地 API 地址格式无效。")
    try:
        parsed = urllib.parse.urlsplit(text)
        port = parsed.port
    except ValueError as exc:
        raise ZoteroError("invalid_config", "Zotero 本地 API 地址格式无效。") from exc
    if (
        parsed.scheme.lower() != "http"
        or (parsed.hostname or "").lower() not in LOCAL_API_HOSTS
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or not parsed.path.startswith("/")
        or (port is not None and not 1 <= port <= 65535)
    ):
        raise ZoteroError(
            "invalid_config",
            "ANKIAUTO_ZOTERO_URL 只允许本机回环 HTTP 地址（127.0.0.1、localhost 或 ::1）。",
        )
    return text


class ZoteroClient:
    """Small stdlib-only client for Zotero's local read-only API."""

    def __init__(self, base_url: str | None = None, timeout: float = 5.0) -> None:
        configured = base_url or os.environ.get(ENV_LOCAL_API) or DEFAULT_LOCAL_API
        self._config_error: ZoteroError | None = None
        try:
            self.base_url = _validate_local_base_url(configured)
        except ZoteroError as exc:
            self.base_url = str(configured).rstrip("/")
            self._config_error = exc
        self.timeout = timeout

    def _require_config(self) -> None:
        if self._config_error is not None:
            raise self._config_error

    # -- HTTP plumbing ------------------------------------------------------ #
    def _headers(self, accept: str = "application/json") -> dict[str, str]:
        return {
            "Accept": accept,
            "User-Agent": f"AnkiAuto/{__version__}",
            "Zotero-API-Version": "3",
        }

    def _request(self, path: str, params: dict[str, Any] | None = None, timeout: float | None = None):
        self._require_config()
        url = self.base_url + path
        if params:
            query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
            if query:
                url += "?" + query
        request = urllib.request.Request(url, headers=self._headers(), method="GET")
        try:
            # API JSON must never follow a redirect to another host/scheme.
            return _NO_REDIRECT_OPENER.open(request, timeout=timeout or self.timeout)
        except urllib.error.HTTPError as exc:
            try:
                exc.read()
            except Exception:  # noqa: BLE001
                pass
            if exc.code == 403:
                raise ZoteroError(
                    "api_disabled",
                    "Zotero 本地 API 未开启：请到 Zotero 设置 → 高级，勾选"
                    "「允许此计算机上的其他应用程序与 Zotero 通信」，然后再重试。",
                    status=403,
                ) from exc
            if exc.code == 404:
                raise ZoteroError("not_found", "Zotero 中没有找到这个条目或附件（可能已被删除）。", status=404) from exc
            raise ZoteroError("http_error", f"Zotero 本地 API 返回 HTTP {exc.code}。", status=exc.code) from exc
        except (urllib.error.URLError, ConnectionError, TimeoutError, socket.timeout, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, (TimeoutError, socket.timeout)):
                raise ZoteroError("timeout", "连接 Zotero 超时，请确认 Zotero 窗口能正常响应后重试。") from exc
            raise ZoteroError(
                "not_running",
                "没有检测到正在运行的 Zotero 桌面端。请先打开 Zotero，并确认已在设置 → 高级中开启本地 API。",
            ) from exc

    def _get_json(self, path: str, params: dict[str, Any] | None = None, timeout: float | None = None) -> Any:
        with self._request(path, params, timeout=timeout) as response:
            raw = response.read()
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ZoteroError(
                "invalid_response",
                "127.0.0.1:23119 有响应，但返回的不是 Zotero 本地 API 数据。"
                "请确认端口没有被其他程序占用，并检查 Zotero 设置。",
            ) from exc

    # -- status / listing --------------------------------------------------- #
    def status(self) -> dict[str, Any]:
        """Never raises: returns ``{connected: bool, ...}`` for the UI."""
        try:
            with self._request("/", timeout=min(self.timeout, 3.0)) as response:
                headers = response.headers
                response.read()
            api_version = (headers.get("Zotero-API-Version") or "").strip()
            if not api_version:
                return {
                    "connected": False,
                    "code": "invalid_response",
                    "message": "23119 端口有服务响应，但没有发现 Zotero 本地 API 的特征。请确认该端口属于 Zotero。",
                }
            return {
                "connected": True,
                "api_version": api_version,
                "schema_version": (headers.get("Zotero-Schema-Version") or "").strip() or None,
                "server_id": (headers.get("Zotero-Server-ID") or "").strip() or None,
            }
        except ZoteroError as exc:
            return {"connected": False, "code": exc.code, "message": str(exc)}
        except Exception as exc:  # noqa: BLE001 - status must stay renderable in the UI
            return {"connected": False, "code": "error", "message": f"检查 Zotero 状态失败：{exc}"}

    def list_items(self, query: str = "", start: int = 0, limit: int = 20) -> dict[str, Any]:
        params: dict[str, Any] = {"format": "json", "limit": limit, "start": start}
        if query.strip():
            params["q"] = query.strip()
            params["qmode"] = "titleCreatorYear"
        top = self._get_json("/users/0/items/top", params)
        if not isinstance(top, list):
            raise ZoteroError("invalid_response", "Zotero 返回的条目列表格式异常。")
        all_attachments = self._get_json("/users/0/items", {"format": "json", "itemType": "attachment"})
        if not isinstance(all_attachments, list):
            raise ZoteroError("invalid_response", "Zotero 返回的附件列表格式异常。")

        by_parent: dict[str, list[dict[str, Any]]] = {}
        standalone: dict[str, dict[str, Any]] = {}
        for raw in all_attachments:
            if not isinstance(raw, dict):
                continue
            info = _attachment_info(raw)
            if info is None:
                continue
            data = raw.get("data") or {}
            parent = str(data.get("parentItem") or "")
            if parent:
                by_parent.setdefault(parent, []).append(info)
            else:
                standalone[info["key"]] = info

        items: list[dict[str, Any]] = []
        for raw in top:
            if not isinstance(raw, dict):
                continue
            data = raw.get("data") or {}
            item_type = str(data.get("itemType") or "")
            if item_type in READ_ITEM_TYPES or not item_type:
                continue
            key = str(raw.get("key") or data.get("key") or "")
            if item_type == "attachment":
                info = standalone.get(key)
                if info is None:
                    continue
                attachments = [info]
            else:
                attachments = by_parent.get(key, [])
                if not attachments:
                    continue
            items.append(_item_info(raw, attachments))
        has_more = len(top) >= limit
        return {
            "items": items,
            "start": start,
            "limit": limit,
            "next_start": start + len(top) if has_more else None,
            "returned": len(top),
        }

    def attachment_info(self, key: str) -> dict[str, Any]:
        if not isinstance(key, str) or not _KEY_RE.match(key):
            raise ZoteroError("invalid_key", "附件 key 格式无效。")
        raw = self._get_json(f"/users/0/items/{urllib.parse.quote(key)}", {"format": "json"})
        if not isinstance(raw, dict):
            raise ZoteroError("invalid_response", "Zotero 返回的附件信息格式异常。")
        info = _attachment_info(raw)
        if info is None:
            raise ZoteroError("unsupported", "该条目不是可导入的文件附件（仅支持 PDF、EPUB、Office、HTML、文本等本地附件）。")
        return info

    # -- attachment download ------------------------------------------------ #
    def download_attachment(self, key: str, destination: Path, *, max_bytes: int | None = None) -> int:
        """Copy one Zotero attachment to ``destination``; returns bytes written."""
        if not isinstance(key, str) or not _KEY_RE.match(key):
            raise ZoteroError("invalid_key", "附件 key 格式无效。")
        self._require_config()
        parsed = urllib.parse.urlsplit(self.base_url)
        if parsed.scheme != "http" or not parsed.hostname:
            raise ZoteroError("invalid_config", "Zotero 本地 API 地址必须是本机 HTTP 地址。")
        prefix = parsed.path.rstrip("/")
        request_path = f"{prefix}/users/0/items/{urllib.parse.quote(key)}/file"
        connection = http.client.HTTPConnection(parsed.hostname, parsed.port or 80, timeout=max(self.timeout, 30.0))
        try:
            connection.request("GET", request_path, headers=self._headers(accept="*/*"))
            response = connection.getresponse()
            if response.status in (301, 302, 303, 307, 308):
                location = response.getheader("Location") or ""
                response.read()
                source_path = _file_url_to_path(location)
                try:
                    size = source_path.stat().st_size
                except OSError as exc:
                    raise ZoteroError(
                        "file_unreadable",
                        "无法读取 Zotero 附件文件（文件可能已被移动、删除，或位于无法访问的位置）。",
                    ) from exc
                if size <= 0:
                    raise ZoteroError("empty_file", "该 Zotero 附件是空文件。")
                if max_bytes is not None and size > max_bytes:
                    raise ZoteroError("too_large", f"附件超过 {max_bytes // (1024 * 1024)} MB 的导入上限。")
                try:
                    with source_path.open("rb") as source, destination.open("wb") as target:
                        shutil.copyfileobj(source, target, length=64 * 1024)
                except OSError as exc:
                    try:
                        destination.unlink(missing_ok=True)
                    except OSError:
                        pass
                    raise ZoteroError("file_unreadable", "读取或复制 Zotero 附件文件失败。") from exc
                return size
            if response.status == 200:
                total = 0
                try:
                    with destination.open("wb") as target:
                        while True:
                            block = response.read(64 * 1024)
                            if not block:
                                break
                            total += len(block)
                            if max_bytes is not None and total > max_bytes:
                                raise ZoteroError("too_large", f"附件超过 {max_bytes // (1024 * 1024)} MB 的导入上限。")
                            target.write(block)
                except ZoteroError:
                    destination.unlink(missing_ok=True)
                    raise
                if total <= 0:
                    destination.unlink(missing_ok=True)
                    raise ZoteroError("empty_file", "该 Zotero 附件是空文件。")
                return total
            if response.status == 403:
                raise ZoteroError(
                    "api_disabled",
                    "Zotero 本地 API 未开启：请到 Zotero 设置 → 高级，勾选"
                    "「允许此计算机上的其他应用程序与 Zotero 通信」，然后再重试。",
                    status=403,
                )
            if response.status == 404:
                raise ZoteroError("file_missing", "该 Zotero 附件没有本地文件（可能是链接附件或文件尚未下载）。", status=404)
            raise ZoteroError("http_error", f"下载 Zotero 附件失败（HTTP {response.status}）。", status=response.status)
        except (OSError, http.client.HTTPException) as exc:
            if isinstance(exc, ZoteroError):
                raise
            raise ZoteroError("not_running", "与 Zotero 的连接中断，请确认 Zotero 仍在运行。") from exc
        finally:
            connection.close()

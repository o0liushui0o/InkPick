from __future__ import annotations

import re
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Optional

import requests

_DAV = "{DAV:}"


class WebDAVError(RuntimeError):
    pass


class WebDAVClient:
    """Small, dependency-free WebDAV client used for Nutstore.

    Only the operations needed by the picture frame are implemented:
    PROPFIND listing, MKCOL, PUT, GET and DELETE.  The client deliberately
    does not log URLs containing credentials or response bodies that might
    contain private file names.
    """

    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        directory: str = "",
        *,
        timeout: float = 30.0,
        verify: bool = True,
    ) -> None:
        base = (base_url or "").strip()
        if not base:
            raise WebDAVError("坚果云 WebDAV 地址不能为空")
        if not re.match(r"^https?://", base, re.IGNORECASE):
            raise WebDAVError("坚果云 WebDAV 地址必须以 http:// 或 https:// 开头")
        parsed = urllib.parse.urlparse(base)
        if not parsed.netloc:
            raise WebDAVError("坚果云 WebDAV 地址格式不正确")
        if not str(username or "").strip():
            raise WebDAVError("坚果云账号不能为空")
        if not str(password or ""):
            raise WebDAVError("坚果云应用密码不能为空")
        self.base_url = base.rstrip("/") + "/"
        self.username = str(username).strip()
        self.password = str(password)
        self.directory = self._normalize_directory(directory)
        self.timeout = float(timeout)
        self.verify = bool(verify)
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "InkPick/photo-frame"})

    @staticmethod
    def _normalize_directory(value: str) -> str:
        raw = urllib.parse.unquote(str(value or "").strip())
        raw = raw.replace("\\", "/").strip("/")
        parts = [p for p in raw.split("/") if p and p not in (".", "..")]
        return "/".join(parts)

    def _folder_url(self) -> str:
        if not self.directory:
            return self.base_url
        quoted = "/".join(urllib.parse.quote(p, safe="") for p in self.directory.split("/"))
        return self.base_url + quoted + "/"

    def _file_url(self, name: str) -> str:
        return self._folder_url() + urllib.parse.quote(str(name), safe="")

    def _request(self, method: str, url: str, **kwargs):
        kwargs.setdefault("auth", (self.username, self.password))
        kwargs.setdefault("timeout", self.timeout)
        kwargs.setdefault("verify", self.verify)
        try:
            return self.session.request(method, url, **kwargs)
        except requests.RequestException as exc:
            # Do not include the full URL in logs: a private WebDAV path may contain names.
            raise WebDAVError(f"WebDAV {method} 请求失败：{exc.__class__.__name__}") from exc

    @staticmethod
    def _raise_for_status(method: str, resp) -> None:
        if 200 <= resp.status_code < 300:
            return
        body = (resp.text or "")[:180].replace("\n", " ")
        raise WebDAVError(f"WebDAV {method} 失败（HTTP {resp.status_code}）：{body}")

    def ensure_directory(self) -> None:
        """Create the configured directory path when it does not exist yet."""
        if not self.directory:
            return
        current = self.base_url
        for part in self.directory.split("/"):
            current += urllib.parse.quote(part, safe="") + "/"
            resp = self._request("MKCOL", current)
            # 405 = already exists (the most common WebDAV response); 301/302
            # can be returned by proxies for an existing directory.
            if resp.status_code in (405, 301, 302):
                continue
            if 200 <= resp.status_code < 300:
                continue
            raise WebDAVError(f"无法创建 WebDAV 数据目录（HTTP {resp.status_code}）")

    def list_files(self) -> dict[str, dict]:
        """Return {name: {"size": int, "is_dir": bool, "href": str}}; missing dir -> {}."""
        folder = self._folder_url()
        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<D:propfind xmlns:D="DAV:"><D:prop>'
            "<D:displayname/><D:getcontentlength/><D:getlastmodified/><D:resourcetype/>"
            "</D:prop></D:propfind>"
        )
        resp = self._request(
            "PROPFIND",
            folder,
            data=body.encode("utf-8"),
            headers={"Depth": "1", "Content-Type": "application/xml; charset=utf-8"},
        )
        if resp.status_code == 404:
            return {}
        if resp.status_code >= 400:
            self._raise_for_status("PROPFIND", resp)
        try:
            root = ET.fromstring(resp.content or b"<multistatus/>")
        except ET.ParseError as exc:
            raise WebDAVError("WebDAV 目录列表响应不是有效 XML") from exc

        folder_path = urllib.parse.urlparse(folder).path
        result: dict[str, dict] = {}
        for item in root.findall(_DAV + "response"):
            href = (item.findtext(_DAV + "href") or "").strip()
            if not href:
                continue
            prop = item.find(_DAV + "propstat/" + _DAV + "prop")
            if prop is None:
                prop = item.find(_DAV + "prop")
            if prop is None:
                continue
            is_dir = prop.find(_DAV + "resourcetype/" + _DAV + "collection") is not None
            name = urllib.parse.unquote(href.rstrip("/").rsplit("/", 1)[-1])
            if not name:
                continue
            # Some servers return the collection itself with an absolute href.
            if is_dir:
                decoded_href = urllib.parse.unquote(href)
                if decoded_href.rstrip("/").endswith(folder_path.rstrip("/")) or href.rstrip("/").endswith(folder.rstrip("/")):
                    continue
            size_text = prop.findtext(_DAV + "getcontentlength")
            try:
                size = int(size_text) if size_text else 0
            except (TypeError, ValueError):
                size = 0
            result[name] = {"size": size, "is_dir": is_dir, "href": href}
        return result

    def put_file(self, name: str, data: bytes) -> None:
        self.ensure_directory()
        resp = self._request(
            "PUT",
            self._file_url(name),
            data=data,
            headers={"Content-Type": "application/octet-stream"},
        )
        self._raise_for_status("PUT", resp)

    def get_file(self, name: str) -> bytes:
        resp = self._request("GET", self._file_url(name))
        self._raise_for_status("GET", resp)
        return resp.content

    def delete_file(self, name: str) -> None:
        resp = self._request("DELETE", self._file_url(name))
        if resp.status_code in (200, 204, 404):
            return
        self._raise_for_status("DELETE", resp)

    def ensure_file(self, name: str, data: bytes) -> bool:
        """Upload only when a file with this name is absent. Return True if uploaded."""
        files = self.list_files()
        if name in files and not files[name].get("is_dir"):
            return False
        self.put_file(name, data)
        return True

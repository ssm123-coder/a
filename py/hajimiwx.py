#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
网盘聚合.py — 22 站聚合版 · 五免登引擎（结构参照 短剧聚合.py）

JSON 线路写法（配置里只挂这一条聚合线路即可）：
{
  "key": "网盘聚合",
  "name": "网盘",
  "type": 3,
  "api": "./qyg6.js",
  "searchable": 1,
  "quickSearch": 1,
  "filterable": 1,
  "changeable": 1,
  "ext": {
    "mode": "",
    "uc_cookie": "",
    "quark_cookie": "",
    "fast": "1"
  }
}
说明：
- mode："" = 聚合模式；"uc" = UC免登专站；"quark" = 夸克免登专站；
  "uc,quark"（也认 "uc+quark" / "uc quark" / "pan"）= UC+夸克双模式专站；
  "fj"/"lz"/"yd" = 小飞机/蓝奏/移动云盘专站（可与 uc/quark 组合，如 "uc,fj"）。
  双模式验证语义为"或"：UC 或夸克任一能播即保留。
- uc_cookie / quark_cookie 是可选的自有账号 Cookie，默认留空即可。
"""

import sys
import ssl
import http.cookiejar
import os
import json
import time
import hashlib
import difflib
import re
import threading
import queue as _queue
import urllib.error
from urllib.parse import quote, unquote, urlencode, urljoin
from concurrent.futures import ThreadPoolExecutor, wait, as_completed

import requests
try:
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry
except Exception:
    HTTPAdapter = None
    Retry = None

sys.path.append('..')
try:
    from base.spider import Spider
except ImportError:
    class Spider:
        def init(self, extend=""):
            pass

try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None

MOBILE_UA = ("Mozilla/5.0 (Linux; Android 11; M2007J3SC Build/RKQ1.200826.002; wv) "
             "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/77.0.3865.120 "
             "MQQBrowser/6.2 TBS/045714 Mobile Safari/537.36")
PC_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
         "uc-cloud-drive/2.5.20 Chrome/100.0.4896.160 Electron/18.3.5.4-b478491100 "
         "Safari/537.36 Channel/pckk_other_ch")
TV_UA = ("Mozilla/5.0 (Linux; U; Android 12; zh-cn; V2238A Build/V417IR) "
         "AppleWebKit/533.1 (KHTML, like Gecko) Mobile Safari/533.1")
DART_UA = "Dart/2.19(dart:io)"

VIDEO_EXT = ('.mp4', '.mkv', '.ts', '.iso', '.rmvb', '.avi', '.mov', '.mpeg', '.mpg',
             '.wmv', '.3gp', '.asf', '.m4v', '.flv', '.vob', '.strm', '.tp', '.f4v',
             '.webm', '.m2ts', '.ogv')


def _is_video_name(name):

    return str(name or "").lower().endswith(VIDEO_EXT)

PAN_RES = [
    ("UC",   re.compile(r"https?://drive\.uc\.cn/s/[0-9a-zA-Z]+(?:\?pwd=\w+)?")),
    ("夸克",  re.compile(r"https?://pan\.quark\.cn/s/[0-9a-zA-Z]+(?:\?pwd=\w+)?")),
    ("百度",  re.compile(r"https?://pan\.baidu\.com/s/[0-9a-zA-Z_\-]+(?:\?pwd=\w+)?")),
    ("迅雷",  re.compile(r"https?://pan\.xunlei\.com/s/[\w\-]+")),
    ("天翼",  re.compile(r"https?://cloud\.189\.cn/(?:t/|web/share\?code=)[\w]+")),
    ("阿里",  re.compile(r"https?://(?:www\.)?(?:aliyundrive|alipan)\.com/s/[\w]+")),
    ("移动",  re.compile(r"https?://caiyun\.139\.com/[\w/]+")),

    ("小飞机", re.compile(r"https?://share\.feijipan\.com/s/[A-Za-z0-9]+")),
    ("蓝奏",  re.compile(r"https?://[a-z0-9.\-]*lanzou[a-z]*\.(?:com|net|org|cn)/[^\s\"'<>]+")),
    ("移动云盘", re.compile(r"https?://yun\.139\.com/shareweb/#?/?w?/i/[A-Za-z0-9]+")),
]


def make_session(ua=MOBILE_UA):
    s = requests.Session()
    s.headers.update({"User-Agent": ua})
    if HTTPAdapter is not None and Retry is not None:
        try:
            retry = Retry(total=1, backoff_factor=0.2, status_forcelist=[429, 500, 502, 503])
            adapter = HTTPAdapter(max_retries=retry, pool_connections=8, pool_maxsize=32)
            s.mount("https://", adapter)
            s.mount("http://", adapter)
        except Exception:
            pass
    return s


def _ensure_url(site):

    if site.get("_url_ok"):
        return
    ok = False
    for _att in range(2):           
        for u in site["site"]:
            try:
                site["session"].head(u, timeout=2.5, allow_redirects=True)
                site["url"] = u
                ok = True
                break
            except Exception:

                try:
                    r = site["session"].get(u, timeout=3, stream=True)
                    r.close()
                    site["url"] = u
                    ok = True
                    break
                except Exception:
                    continue
        if ok:
            break
    site["_url_ok"] = True
    if not ok:

        site["_dead_until"] = time.time() + 300


def http_get(session, url, timeout=8, headers=None, binary=False):
    r = session.get(url, timeout=timeout, headers=headers or {})
    r.encoding = 'utf-8'
    return r.content if binary else r.text


class UCDrive:
    PC_API = "https://pc-api.uc.cn/1/clouddrive"
    OPEN_API = "https://open-api-drive.uc.cn"
    SHARE_RE = re.compile(r"https?://drive\.uc\.cn/s/([0-9a-zA-Z]+)(?:\?pwd=(\w+))?")

    def __init__(self, cookie=""):
        self.cookie = cookie
        self._stoken_cache = {}
        self._machine_code = None

    # ---------- 公共 ----------
    def _headers_common(self):
        return {"Referer": "https://drive.uc.cn", "Cookie": self.cookie or "", "User-Agent": PC_UA}

    def _headers_anon(self):
        return {"User-Agent": PC_UA, "Accept-Encoding": "identity", "Referer": "https://drive.uc.cn"}

    def _post_json(self, url, body, headers=None, timeout=20):
        hdrs = {"User-Agent": PC_UA, "Content-Type": "application/json; charset=utf-8"}
        if headers:
            hdrs.update(headers)
        resp = requests.post(url, json=body, headers=hdrs, timeout=timeout)
        resp.encoding = "utf-8"
        return resp.text

    def share_token(self, pwd_id, passcode=""):
        url = f"{self.PC_API}/share/sharepage/token?__t={int(time.time() * 1000)}"
        body = {"pwd_id": pwd_id, "passcode": passcode or ""}
        text = self._post_json(url, body, self._headers_common())
        data = json.loads(text)
        stoken = (data.get("data") or {}).get("stoken", "")
        if stoken:
            self._stoken_cache[pwd_id] = stoken
        return data, stoken

    def _get_stoken(self, pwd_id, passcode=""):
        if pwd_id in self._stoken_cache:
            return self._stoken_cache[pwd_id]
        _, stoken = self.share_token(pwd_id, passcode)
        return stoken

    def list_videos(self, share_url, passcode="", limit=0):

        m = self.SHARE_RE.search(share_url or "")
        if not m:
            return []
        pwd_id, url_pwd = m.group(1), m.group(2)
        pc = passcode or url_pwd or ""
        try:
            stoken = self._get_stoken(pwd_id, pc)
        except Exception:
            return []
        if not stoken:
            return []
        out = []
        self._walk(pwd_id, stoken, "0", out, depth=0, limit=limit)
        return out

    def _walk(self, pwd_id, stoken, pdir_fid, out, depth, limit=0):
        if depth > 12 or (limit and len(out) >= limit):
            return
        page = 1
        while True:
            url = (f"{self.PC_API}/share/sharepage/detail?pr=UCBrowser&fr=pc"
                   f"&pwd_id={pwd_id}&stoken={quote(stoken)}&pdir_fid={pdir_fid}"
                   f"&force=0&_page={page}&_size=50&_sort=file_type:asc,file_name:asc")
            r = requests.get(url, headers=self._headers_common(), timeout=10)
            r.encoding = "utf-8"
            data = r.json()
            items = (data.get("data") or {}).get("list") or []
            if not items:
                break
            for it in items:
                if it.get("dir"):
                    self._walk(pwd_id, stoken, it.get("fid", "0"), out, depth + 1, limit)
                elif it.get("file") and (it.get("category") in (1, 2)
                                         or _is_video_name(it.get("file_name"))):
                    out.append({"fid": it.get("fid", ""),
                                "file_name": it.get("file_name", "未命名"),
                                "size": it.get("size", 0),
                                "share_fid_token": it.get("share_fid_token", ""),
                                "pwd_id": pwd_id, "stoken": stoken})
                if limit and len(out) >= limit:
                    return
            if len(items) < 50:
                break
            page += 1

    # ---------- 播放链 1：匿名直链（无限） ----------
    def download_url_anon(self, pwd_id, fid, fid_token):

        try:
            stoken = self._get_stoken(pwd_id) or ""
        except Exception:
            stoken = ""
        body = {"fids": [fid], "fids_token": [fid_token], "pwd_id": pwd_id,
                "stoken": stoken, "speedup_session": ""}
        url = f"{self.PC_API}/file/download?pr=UCBrowser&fr=wechat"
        text = self._post_json(url, body, self._headers_anon())
        data = json.loads(text)
        arr = data.get("data") or []
        if not arr:
            return ""
        return arr[0].get("download_url", "") or ""

    def play_anonymous(self, pwd_id, fid, fid_token):

        dl = self.download_url_anon(pwd_id, fid, fid_token)
        if not dl:
            return {"parse": 0, "url": "", "header": self._headers_anon()}
        return {"parse": 0, "url": dl,
                "header": {"User-Agent": PC_UA, "Accept-Encoding": "identity", "Referer": dl + "\\"}}

    def stream_alive(self, dl, timeout=6):

        if not dl:
            return False
        try:
            r = requests.get(dl, headers={"User-Agent": PC_UA, "Accept-Encoding": "identity",
                                          "Referer": dl + "\\", "Range": "bytes=0-0"},
                             stream=True, timeout=timeout)
            ok = r.status_code in (200, 206)
            r.close()
            return ok
        except Exception:
            return False


class QuarkDrive:
    PC_API = "https://drive-pc.quark.cn/1/clouddrive"
    SHARE_RE = re.compile(r"https?://pan\.quark\.cn/s/([0-9a-zA-Z]+)(?:\?pwd=(\w+))?")

    DL_PR = "pc"

    def __init__(self, cookie=""):
        self.cookie = cookie
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": PC_UA})
        self._stoken_cache = {}

    # ---------- 公共 ----------
    def _headers(self):
        h = {"Referer": "https://pan.quark.cn", "User-Agent": PC_UA}
        if self.cookie:
            h["Cookie"] = self.cookie
        return h

    def cookie_header(self):

        parts = []
        ck = getattr(self.session, "cookies", None)
        try:
            if isinstance(ck, dict):
                parts += ["%s=%s" % (k, v) for k, v in ck.items()]
            else:
                for c in ck:
                    parts.append("%s=%s" % (c.name, c.value))
        except Exception:
            pass
        if self.cookie:
            parts.append(self.cookie)
        return "; ".join(parts)

    def _post_json(self, url, body, headers=None, timeout=20):
        hdrs = {"User-Agent": PC_UA, "Content-Type": "application/json; charset=utf-8"}
        if headers:
            hdrs.update(headers)
        resp = self.session.post(url, json=body, headers=hdrs, timeout=timeout)
        resp.encoding = "utf-8"
        return resp.text

    # ---------- 匿名：分享 token / 列目录 ----------
    def share_token(self, pwd_id, passcode=""):
        url = f"{self.PC_API}/share/sharepage/token?__t={int(time.time() * 1000)}"
        body = {"pwd_id": pwd_id, "passcode": passcode or ""}
        try:
            text = self._post_json(url, body, self._headers())
            data = json.loads(text)
        except Exception:
            return {}, ""
        stoken = (data.get("data") or {}).get("stoken", "")
        if stoken:
            self._stoken_cache[pwd_id] = stoken
        return data, stoken

    def _get_stoken(self, pwd_id, passcode=""):
        if pwd_id in self._stoken_cache:
            return self._stoken_cache[pwd_id]
        _, stoken = self.share_token(pwd_id, passcode)
        return stoken

    def list_videos(self, share_url, passcode="", limit=0):

        m = self.SHARE_RE.search(share_url or "")
        if not m:
            return []
        pwd_id, url_pwd = m.group(1), m.group(2)
        pc = passcode or url_pwd or ""
        try:
            stoken = self._get_stoken(pwd_id, pc)
        except Exception:
            return []
        if not stoken:
            return []
        out = []
        self._walk(pwd_id, stoken, "0", out, depth=0, limit=limit)
        return out

    def _walk(self, pwd_id, stoken, pdir_fid, out, depth, limit=0):
        if depth > 12 or (limit and len(out) >= limit):
            return
        page = 1
        while True:
            url = (f"{self.PC_API}/share/sharepage/detail?pr=ucpro&fr=pc"
                   f"&pwd_id={pwd_id}&stoken={quote(stoken)}&pdir_fid={pdir_fid}"
                   f"&force=0&_page={page}&_size=50&_sort=file_type:asc,file_name:asc")
            try:
                r = self.session.get(url, headers=self._headers(), timeout=10)
                r.encoding = "utf-8"
                data = r.json()
            except Exception:
                break
            items = (data.get("data") or {}).get("list") or []
            if not items:
                break
            for it in items:
                if it.get("dir"):
                    self._walk(pwd_id, stoken, it.get("fid", "0"), out, depth + 1, limit)
                elif it.get("file") and (it.get("category") in (1, 2)
                                         or _is_video_name(it.get("file_name"))):
                    out.append({"fid": it.get("fid", ""),
                                "file_name": it.get("file_name", "未命名"),
                                "size": it.get("size", 0),
                                "share_fid_token": it.get("share_fid_token", ""),
                                "pwd_id": pwd_id, "stoken": stoken})
                if limit and len(out) >= limit:
                    return
            if len(items) < 50:
                break
            page += 1

    # ---------- 播放链：匿名直链（免登） ----------
    def _warm_session(self, pwd_id, stoken):

        names = set()
        ck = getattr(self.session, "cookies", None)
        try:
            if isinstance(ck, dict):
                names = set(ck.keys())
            else:
                names = {c.name for c in ck}
        except Exception:
            pass
        if "__pugs" in names:
            return
        try:
            self._walk(pwd_id, stoken, "0", [], depth=0, limit=1)
        except Exception:
            pass

    def download_info(self, pwd_id, fid, fid_token):

        try:
            stoken = self._get_stoken(pwd_id) or ""
        except Exception:
            stoken = ""
        anonymous = not self.cookie
        if not anonymous:
            self._warm_session(pwd_id, stoken)
        body = {"fids": [fid], "fids_token": [fid_token], "pwd_id": pwd_id,
                "stoken": stoken, "speedup_session": ""}
        fr = "wechat" if anonymous else "pc"
        url = f"{self.PC_API}/file/download?pr={self.DL_PR}&fr={fr}"
        try:
            if anonymous:
         
                hdrs = self._headers()
                hdrs["Content-Type"] = "application/json; charset=utf-8"
                resp = requests.post(url, json=body, headers=hdrs, timeout=20)
                resp.encoding = "utf-8"
                text = resp.text
            else:
                text = self._post_json(url, body, self._headers())
            data = json.loads(text)
        except Exception:
            return {}
        arr = data.get("data") or []
        if not arr:
            return {}
        it = arr[0]
        return {"url": it.get("download_url", "") or "",
                "size": int(it.get("size") or 0),
                "name": it.get("file_name", "")}

    def download_url_anon(self, pwd_id, fid, fid_token):

        return self.download_info(pwd_id, fid, fid_token).get("url", "") or ""

    def play_anonymous(self, pwd_id, fid, fid_token):
 
        dl = self.download_url_anon(pwd_id, fid, fid_token)
        if not dl:
            return {"parse": 0, "url": "", "header": self._headers()}
        h = {"User-Agent": PC_UA, "Accept-Encoding": "identity", "Referer": "https://pan.quark.cn"}
        if self.cookie:
            ck = self.cookie_header()
            if ck:
                h["Cookie"] = ck
        return {"parse": 0, "url": dl, "header": h}

    def stream_alive(self, dl, timeout=6):
       
        if not dl:
            return False
        h = {"User-Agent": PC_UA, "Accept-Encoding": "identity",
             "Referer": "https://pan.quark.cn", "Range": "bytes=0-0"}
        if self.cookie:
            ck = self.cookie_header()
            if ck:
                h["Cookie"] = ck
        try:
            try:
                getter = self.session if self.cookie else requests
                r = getter.get(dl, headers=h, stream=True, timeout=timeout)
            except TypeError:

                r = getter.get(dl, headers=h, timeout=timeout)
            ok = r.status_code in (200, 206)
            try:
                r.close()
            except Exception:
                pass
            return ok
        except Exception:
            return False


HLS_RELAY_MAX_ITEMS = 8
HLS_RELAY_PREFETCH = 6
HLS_RELAY_POLL_S = 1.0
HLS_RELAY_WAIT_S = 6.0
HLS_RELAY_PREFETCH_BYTES = 16 * 1024 * 1024
RELAY_WINDOW_BYTES = 16 * 1024 * 1024
class LocalStreamProxy:
    _inst = None

    @classmethod
    def instance(cls):
        if cls._inst is None:
            cls._inst = cls()
        return cls._inst

    def __init__(self):
        self._srv = None
        self._port = 0
        self._items = {}
        self._hls_items = {}
        self._seq = 0
        self._lock = threading.Lock()
        self.thread = 96        
        self.block = 65536      
        self.readahead = 8      
        self.hedge_after = 1.5  
        self.max_rescue = 4     

    # ---------- 服务端 ----------
    def _ensure_server(self):
        if self._srv is not None:
            return True
        try:
            import http.server as _hs
            import socketserver as _ss
            outer = self

            class _Handler(_hs.BaseHTTPRequestHandler):
                protocol_version = "HTTP/1.1"

                def log_message(self, *a):
                    pass

                def do_HEAD(self):
                    self.do_GET()

                def do_GET(self):
                    outer._handle(self)

            class _Server(_ss.ThreadingMixIn, _hs.HTTPServer):
                daemon_threads = True
                allow_reuse_address = True

            self._srv = _Server(("127.0.0.1", 0), _Handler)
            self._port = self._srv.server_address[1]
            threading.Thread(target=self._srv.serve_forever,
                             kwargs={"poll_interval": 0.3}, daemon=True).start()
            return True
        except Exception:
            self._srv = None
            return False

    def base_url(self):
        return "http://127.0.0.1:%d" % self._port

    def register(self, url, headers=None, size=0, refresh=None):

        if not url or not self._ensure_server():
            return ""
        with self._lock:
            self._seq += 1
            sid = "%08x" % ((self._seq * 2654435761) & 0xFFFFFFFF)
            self._items[sid] = {"url": url, "headers": dict(headers or {}),
                                "size": int(size or 0), "refresh": refresh}
            if len(self._items) > 96:      
                for k in list(self._items.keys())[:48]:
                    self._items.pop(k, None)
        return sid

    def _total_size(self, it):

        if it.get("size"):
            return it["size"]
        try:
            h = dict(it["headers"])
            h["Range"] = "bytes=0-0"
            r = requests.get(it["url"], headers=h, stream=True, timeout=(8, 12))
            m = re.search(r"/(\d+)\s*$", r.headers.get("Content-Range") or "")
            if m:
                it["size"] = int(m.group(1))
            ct = r.headers.get("Content-Type")
            if ct:
                it["ctype"] = ct
            try:
                r.close()
            except Exception:
                pass
        except Exception:
            pass
        return it.get("size") or 0

    @staticmethod
    def _parse_range(hdr, total):
        start, end = 0, (total - 1 if total else 0)
        if hdr:
            m = re.search(r"bytes=(\d*)-(\d*)", hdr)
            if m:
                s, e = m.group(1), m.group(2)
                if s == "" and e:
                    n = int(e)
                    start = max(0, total - n)
                    end = total - 1
                else:
                    start = int(s or 0)
                    end = int(e) if e else (total - 1 if total else start)
        if total and end >= total:
            end = total - 1
        if end < start:
            end = start
        return start, end

    # ---------- 上游拉流 ----------
    def _maybe_refresh(self, it):

        if not it.get("refresh"):
            return False
        lock = it.setdefault("_rlock", threading.Lock())
        with lock:
            if time.time() - it.get("_refreshed_at", 0) < 15:   
                return bool(it.get("url"))
            it["_refreshed_at"] = time.time()
            try:
                url, headers = it["refresh"]() or ("", {})
                if url:
                    it["url"] = url
                    it["headers"] = dict(headers or {})
                    return True
            except Exception:
                pass
            return False

    def _fetch_block(self, sess, it, start, end):

        sh = int(it.get("shift") or 0)      
        want = end - start + 1
        expected = start + sh
        for attempt in range(3):
            try:
                h = dict(it["headers"])
                h["Range"] = "bytes=%d-%d" % (expected, end + sh)
                r = sess.get(it["url"], headers=h, stream=True, timeout=(10, 30))
                status = r.status_code
                if status in (429, 503):
                    try:
                        retry_after = int(r.headers.get("Retry-After") or 0)
                    except Exception:
                        retry_after = 0
                    try:
                        r.close()
                    except Exception:
                        pass
                    if attempt < 2:
                        time.sleep(min(5.0, max(0.5 * (attempt + 1), retry_after)))
                        continue
                    return b""
                if status != 206:
                    try:
                        r.close()
                    except Exception:
                        pass
                    if status in (401, 403, 410, 412) and self._maybe_refresh(it):
                        continue
                    return b""

                cr = r.headers.get("Content-Range") or ""
                match = re.match(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", cr, re.I)
                if not match or int(match.group(1)) != expected:
                    try:
                        r.close()
                    except Exception:
                        pass
                    return b""
                buf, got = [], 0
                for c in r.iter_content(65536):
                    if not c:
                        continue
                    buf.append(c)
                    got += len(c)
                    if got >= want:
                        break
                try:
                    r.close()
                except Exception:
                    pass
                if got >= want:
                    return b"".join(buf)[:want]
            except Exception:
                pass
        return b""

    def _sniff(self, it):

        if "_sniffed" in it:
            return
        it["_sniffed"] = True
        head = b""
        try:
            head = self._fetch_range(it, 0, 511) or b""
        except Exception:
            pass
        it["shift"], it["ctype"] = self._sniff_head(head, it.get("url") or "")

    @staticmethod
    def _sniff_head(head, url):

        shift, ctype = 0, ""
        if head:
            i = head.find(b"\x1a\x45\xdf\xa3", 0, 48)          
            j = head.find(b"ftyp", 0, 48)                     
            if j >= 4 and not (8 <= int.from_bytes(head[j - 4:j], "big") <= 64):
                j = -1                                        
            if i >= 0 and (j < 4 or i <= j - 4):
                shift, ctype = i, "video/x-matroska"
            elif j >= 4:
                shift = j - 4
                ctype = "video/quicktime" if head[j + 4:j + 6] == b"qt" else "video/mp4"
            elif head[:3] == b"FLV":
                ctype = "video/x-flv"
            elif len(head) >= 377 and head[0] == 0x47 and head[188] == 0x47 and head[376] == 0x47:
                ctype = "video/mp2t"
            elif head[:3] == b"ID3" or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
                ctype = "audio/mpeg"
        if not ctype:
            ctype = LocalStreamProxy._ext_mime(url)
        return shift, ctype

    @staticmethod
    def _ext_mime(url):

        ext = os.path.splitext((url or "").split("?")[0].lower())[1]
        return {".mp4": "video/mp4", ".mkv": "video/x-matroska", ".flv": "video/x-flv",
                ".ts": "video/mp2t", ".m3u8": "application/vnd.apple.mpegurl",
                ".avi": "video/x-msvideo", ".mov": "video/quicktime"}.get(ext, "video/mp4")

    def _fetch_range(self, it, start, end):

        sess = requests.Session()
        try:
            sess.trust_env = False
        except Exception:
            pass
        try:
            return self._fetch_block(sess, it, start, end)
        finally:
            try:
                sess.close()
            except Exception:
                pass

    def _pump(self, it, wfile, start, end):

        W = max(1, min(int(self.thread or 96), 128))
        B = max(32768, int(self.block or 65536))
        readahead = max(1, min(8, int(getattr(self, "readahead", 8) or 8)))

        prefetch = max(2, min(W * readahead, RELAY_WINDOW_BYTES // B))
        hedge_after = max(0.8, float(getattr(self, "hedge_after", 1.5) or 1.5))
        max_rescue = max(1, min(8, int(getattr(self, "max_rescue", 4) or 4)))
        logical_total = max(0, self._total_size(it) - int(it.get("shift") or 0))
        first_block = start // B
        last_block = end // B
        nblocks = last_block - first_block + 1
        if nblocks <= 0 or logical_total <= 0:
            return
        cond = threading.Condition()
        done = {}                   
        ready = {}                  
        active = {}                 
        state = {"next": 0, "claim": 0, "stop": False, "client_gone": False,
                 "rescues": 0, "cond": cond}

        pump_lock = it.setdefault("_pump_lock", threading.Lock())
        with pump_lock:
            previous = it.get("_pump_state")
            it["_pump_state"] = state
        if previous is not None:
            with previous["cond"]:
                previous["stop"] = True
                previous["cond"].notify_all()

        def claim_task():

            now = time.monotonic()
            while state["claim"] < nblocks and state["claim"] < state["next"] + prefetch:
                idx = state["claim"]
                state["claim"] += 1
                active[idx] = {"running": 1, "started": now, "retried": False}
                return idx, False
            if state["rescues"] < max_rescue:
                candidates = [idx for idx, meta in active.items()
                              if idx >= state["next"] and idx not in done
                              and not meta["retried"]
                              and now - meta["started"] >= hedge_after]
                if candidates:
                    idx = min(candidates)
                    meta = active[idx]
                    meta["retried"] = True
                    meta["running"] += 1
                    state["rescues"] += 1
                    return idx, True
            return None

        def worker():
            sess = None
            try:
                sess = requests.Session()
                sess.trust_env = False
            except Exception:
                sess = None
            try:
                while True:
                    task = None
                    with cond:
                        while not state["stop"]:
                            task = claim_task()
                            if task is not None:
                                break
                            if not active and (state["claim"] >= nblocks or
                                               (state["client_gone"] and
                                                state["claim"] >= state["next"] + prefetch)):
                                return
                            cond.wait(0.2)
                        if state["stop"] or task is None:
                            return
                    idx, rescued = task
                    global_idx = first_block + idx
                    s = global_idx * B
                    e = min(logical_total - 1, s + B - 1)
                    data = self._fetch_block(sess, it, s, e) if sess is not None else b""
                    with cond:
                        if rescued:
                            state["rescues"] = max(0, state["rescues"] - 1)
                        meta = active.get(idx)
                        if meta is not None:
                            meta["running"] = max(0, meta["running"] - 1)
                        if idx not in done:
                            if data:
                                done[idx] = True        
                                ready[global_idx] = data
                                active.pop(idx, None)
                            elif meta is not None and meta["running"] <= 0:
                                done[idx] = False
                                active.pop(idx, None)
                        cond.notify_all()
            finally:
                try:
                    if sess is not None:
                        sess.close()
                except Exception:
                    pass

        for _ in range(min(W, nblocks)):
            threading.Thread(target=worker, daemon=True).start()
        try:
            while True:
                data = None
                with cond:
                    while state["next"] < nblocks and not state["stop"]:
                        data = ready.get(first_block + state["next"])
                        if data is not None or state["next"] in done:
                            break
                        cond.wait(0.3)
                    if state["stop"] or state["next"] >= nblocks:
                        break
                    idx = state["next"]
                    if data is None:
                        break               
                    state["next"] = idx + 1
                    ready.pop(first_block + idx, None)
                    cond.notify_all()
                global_idx = first_block + idx
                block_start = global_idx * B
                out_start = max(start, block_start)
                out_end = min(end, block_start + len(data) - 1)
                if out_end < out_start:
                    break
                wfile.write(data[out_start - block_start:out_end - block_start + 1])
                wfile.flush()
        except Exception:
            pass
        finally:
            with cond:
                state["stop"] = True
                cond.notify_all()
            ready.clear()       




    def register_hls(self, url, headers=None, refresh=None):

        if not url or not self._ensure_server():
            return ""
        with self._lock:
            self._seq += 1
            sid = "%08x" % ((self._seq * 2654435761) & 0xFFFFFFFF)
            self._hls_items[sid] = {
                "url": url, "headers": dict(headers or {}), "refresh": refresh,
                "segments": [], "complete": False, "target": 6,
                "buffer": {}, "inflight": set(), "cursor": 0,
                "cond": threading.Condition(), "stop": False,
                "born": time.time(), "last": time.time()}
            while len(self._hls_items) > HLS_RELAY_MAX_ITEMS:
                _old = min(self._hls_items.keys(),
                           key=lambda k: self._hls_items[k].get("last", 0))
                if _old == sid:
                    break
                self._hls_drop(_old)

        try:
            self._hls_poll(self._hls_items[sid])
        except Exception:
            pass
        threading.Thread(target=self._hls_pump, args=(sid,), daemon=True).start()
        return sid

    def _hls_drop(self, sid):
        it = self._hls_items.pop(sid, None)
        if not it:
            return
        try:
            with it["cond"]:
                it["stop"] = True
                it["buffer"].clear()
                it["cond"].notify_all()
        except Exception:
            pass

    @staticmethod
    def _hls_parse(text, base=""):

        segs = []
        tags = []
        dur = 0.0
        complete = False
        target = 0
        for raw in (text or "").splitlines():
            line = raw.strip()
            if not line:
                continue
            if line.startswith("#EXT-X-ENDLIST"):
                complete = True
                continue
            if line.startswith("#EXT-X-TARGETDURATION:"):
                try:
                    target = max(target, int(float(line.split(":", 1)[1].strip())))
                except Exception:
                    pass
                continue
            if line.startswith("#EXTINF:"):
                try:
                    dur = float(line.split(":", 1)[1].split(",", 1)[0].strip())
                except Exception:
                    dur = 0.0
                continue
            if line.startswith("#"):
                if line.startswith("#EXT-X-DISCONTINUITY"):
                    tags.append(line)
                continue
            segs.append({"url": urljoin(base, line) if base else line,
                         "dur": dur, "tags": list(tags)})
            tags = []
            dur = 0.0
        if not target and segs:
            target = int(max(s["dur"] for s in segs) + 0.999)
        return segs, complete, max(1, target)

    @staticmethod
    def _hls_get(url, headers=None, timeout=15):

        r = requests.get(url, headers=dict(headers or {}), timeout=(8, timeout))
        if r.status_code not in (200, 206):
            raise IOError("upstream %s" % r.status_code)
        return r.content

    def _hls_poll(self, it):

        text = b""
        try:
            text = self._hls_get(it["url"], it["headers"], 15)
        except Exception:
            text = b""
        if not text:
            fn = it.get("refresh")
            if fn:
                try:
                    rv = fn()
                    if isinstance(rv, dict):
                        nu = rv.get("url") or ""
                        nh = rv.get("headers") or {}
                    elif isinstance(rv, (tuple, list)):
                        nu = rv[0] if rv else ""
                        nh = rv[1] if len(rv) > 1 else {}
                    else:
                        nu, nh = rv or "", {}
                    if nu:
                        it["url"] = nu
                        it["headers"] = dict(nh or {})
                except Exception:
                    pass
                try:
                    text = self._hls_get(it["url"], it["headers"], 15)
                except Exception:
                    text = b""
        if not text:
            return False
        segs, complete, target = self._hls_parse(
            text.decode("utf-8", "replace"), it.get("url") or "")
        with it["cond"]:
            it["segments"] = segs
            it["complete"] = complete
            it["target"] = max(int(it.get("target") or 1), target)
            it["cond"].notify_all()
        self._hls_prefetch(it)
        return True

    def _hls_pump(self, sid):

        while True:
            it = self._hls_items.get(sid)
            if not it or it.get("stop"):
                break
            try:
                self._hls_poll(it)
            except Exception:
                pass
            try:
                with it["cond"]:
                    it["cond"].wait(HLS_RELAY_POLL_S)
            except Exception:
                pass

    def _hls_prefetch(self, it):

        with it["cond"]:
            segs = it["segments"]
            cursor = int(it.get("cursor") or 0)
            want = []

            _avg = int(it.get("avg_seg") or 0)
            _bytes = 0
            for i in range(len(segs)):
                if i in it["buffer"] or i in it["inflight"]:
                    continue
                if i < cursor:
                    continue

                if i >= cursor + HLS_RELAY_PREFETCH:
                    break
                if _avg and _bytes + _avg * 5 // 4 > HLS_RELAY_PREFETCH_BYTES:
                    break
                want.append(i)
                _bytes += _avg or HLS_RELAY_PREFETCH_BYTES
            for i in want:
                it["inflight"].add(i)
        for i in want:
            if it.get("stop"):
                return
            threading.Thread(target=self._hls_fetch_seg,
                             args=(it, i), daemon=True).start()

    def _hls_fetch_seg(self, it, idx):

        try:
            with it["cond"]:
                segs = it["segments"]
            if idx >= len(segs):
                return
            data = b""
            try:
                data = self._hls_get(segs[idx]["url"], it["headers"], 20)
            except Exception:
                data = b""
            with it["cond"]:
                it["inflight"].discard(idx)
                if data:
                    if idx >= int(it.get("cursor") or 0) - 1:
                        it["buffer"][idx] = data
                    _n = int(it.get("seg_n") or 0) + 1
                    _b = int(it.get("seg_b") or 0) + len(data)
                    it["seg_n"] = _n
                    it["seg_b"] = _b
                    it["avg_seg"] = int(_b / max(_n, 1))
                it["cond"].notify_all()
        except Exception:
            try:
                with it["cond"]:
                    it["inflight"].discard(idx)
            except Exception:
                pass

    def _hls_playlist(self, sid, handler):

        it = self._hls_items.get(sid)
        if not it:
            handler.send_response(404)
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return
        it["last"] = time.time()
        with it["cond"]:
            segs = list(it["segments"])
            complete = bool(it.get("complete"))
            target = int(it.get("target") or 1)
        lines = ["#EXTM3U", "#EXT-X-TARGETDURATION:%d" % max(1, target),
                 "#EXT-X-MEDIA-SEQUENCE:0"]
        for i, s in enumerate(segs):
            for t in (s.get("tags") or ()):
                lines.append(t)
            lines.append("#EXTINF:%.3f," % float(s.get("dur") or 0.0))
            lines.append("%s/hs/%s/%d" % (self.base_url(), sid, i))
        if complete:
            lines.append("#EXT-X-ENDLIST")
        body = ("\n".join(lines) + "\n").encode("utf-8")
        handler.send_response(200)
        handler.send_header("Content-Type", "application/vnd.apple.mpegurl")
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Cache-Control", "no-store")
        handler.end_headers()
        handler.wfile.write(body)

    def _hls_segment(self, sid, idx, handler):

        it = self._hls_items.get(sid)
        if not it:
            handler.send_response(404)
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return
        it["last"] = time.time()
        data = None
        _need_refill = False
        with it["cond"]:

            _reach = int(it.get("cursor") or 0) + HLS_RELAY_PREFETCH - 1

        deadline = time.time() + (HLS_RELAY_WAIT_S if idx <= _reach else 0.0)
        while True:
            with it["cond"]:
                if idx in it["buffer"]:
                    data = it["buffer"].pop(idx)
                    it["cursor"] = max(int(it.get("cursor") or 0), idx + 1)
                    _need_refill = True
                    break
                if it.get("stop") or time.time() >= deadline:
                    break
                it["cond"].wait(0.2)
        if data is None:
            try:
                with it["cond"]:
                    segs = it["segments"]
                if idx < len(segs):
                    data = self._hls_get(segs[idx]["url"], it["headers"], 20)
            except Exception:
                data = None
            if data:
                with it["cond"]:
                    it["cursor"] = max(int(it.get("cursor") or 0), idx + 1)
        if _need_refill:

            try:
                self._hls_prefetch(it)
            except Exception:
                pass
        if not data:
            handler.send_response(502)
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return
        handler.send_response(200)
        handler.send_header("Content-Type", "video/mp2t")
        handler.send_header("Content-Length", str(len(data)))
        handler.send_header("Cache-Control", "no-store")
        handler.end_headers()
        handler.wfile.write(data)

    # ---------- 请求处理 ----------
    def _handle(self, handler):
        try:
            path = handler.path.split("?")[0].strip("/")
            parts = path.split("/")
            if len(parts) == 2 and parts[0] == "h":
                self._hls_playlist(parts[1], handler)
                return
            if len(parts) == 3 and parts[0] == "hs":
                try:
                    idx = int(parts[2])
                except Exception:
                    idx = -1
                if idx < 0:
                    handler.send_response(404)
                    handler.send_header("Content-Length", "0")
                    handler.end_headers()
                    return
                self._hls_segment(parts[1], idx, handler)
                return
            if len(parts) != 2 or parts[0] not in ("s", "probe"):
                handler.send_response(404)
                handler.send_header("Content-Length", "0")
                handler.end_headers()
                return
            mode, sid = parts
            with self._lock:
                it = self._items.get(sid)
            if not it:
                handler.send_response(404)
                handler.send_header("Content-Length", "0")
                handler.end_headers()
                return
            if mode == "probe":      
                body = self._fetch_range(it, 0, 255)
                handler.send_response(200 if body else 502)
                handler.send_header("Content-Type", "application/octet-stream")
                handler.send_header("Content-Length", str(len(body)))
                handler.end_headers()
                if body:
                    handler.wfile.write(body)
                return
            self._sniff(it)      
            total = self._total_size(it) - int(it.get("shift") or 0)
            if total <= 0:
                handler.send_response(502)
                handler.send_header("Content-Length", "0")
                handler.end_headers()
                return
            start, end = self._parse_range(handler.headers.get("Range"), total)
            length = end - start + 1
            has_range = bool(handler.headers.get("Range"))
            handler.send_response(206 if has_range else 200)
            handler.send_header("Content-Type", it.get("ctype") or self._ext_mime(it.get("url") or ""))
            handler.send_header("Accept-Ranges", "bytes")
            handler.send_header("Content-Length", str(length))
            if has_range:
                handler.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, total))
            handler.end_headers()
            self._pump(it, handler.wfile, start, end)
        except Exception:
            try:
                handler.send_response(500)
                handler.send_header("Content-Length", "0")
                handler.end_headers()
            except Exception:
                pass




#<<SECTION:AES>>
# ---------------------------------------------------------------- 纯 Python AES
_SBOX = [
    0x63,0x7c,0x77,0x7b,0xf2,0x6b,0x6f,0xc5,0x30,0x01,0x67,0x2b,0xfe,0xd7,0xab,0x76,
    0xca,0x82,0xc9,0x7d,0xfa,0x59,0x47,0xf0,0xad,0xd4,0xa2,0xaf,0x9c,0xa4,0x72,0xc0,
    0xb7,0xfd,0x93,0x26,0x36,0x3f,0xf7,0xcc,0x34,0xa5,0xe5,0xf1,0x71,0xd8,0x31,0x15,
    0x04,0xc7,0x23,0xc3,0x18,0x96,0x05,0x9a,0x07,0x12,0x80,0xe2,0xeb,0x27,0xb2,0x75,
    0x09,0x83,0x2c,0x1a,0x1b,0x6e,0x5a,0xa0,0x52,0x3b,0xd6,0xb3,0x29,0xe3,0x2f,0x84,
    0x53,0xd1,0x00,0xed,0x20,0xfc,0xb1,0x5b,0x6a,0xcb,0xbe,0x39,0x4a,0x4c,0x58,0xcf,
    0xd0,0xef,0xaa,0xfb,0x43,0x4d,0x33,0x85,0x45,0xf9,0x02,0x7f,0x50,0x3c,0x9f,0xa8,
    0x51,0xa3,0x40,0x8f,0x92,0x9d,0x38,0xf5,0xbc,0xb6,0xda,0x21,0x10,0xff,0xf3,0xd2,
    0xcd,0x0c,0x13,0xec,0x5f,0x97,0x44,0x17,0xc4,0xa7,0x7e,0x3d,0x64,0x5d,0x19,0x73,
    0x60,0x81,0x4f,0xdc,0x22,0x2a,0x90,0x88,0x46,0xee,0xb8,0x14,0xde,0x5e,0x0b,0xdb,
    0xe0,0x32,0x3a,0x0a,0x49,0x06,0x24,0x5c,0xc2,0xd3,0xac,0x62,0x91,0x95,0xe4,0x79,
    0xe7,0xc8,0x37,0x6d,0x8d,0xd5,0x4e,0xa9,0x6c,0x56,0xf4,0xea,0x65,0x7a,0xae,0x08,
    0xba,0x78,0x25,0x2e,0x1c,0xa6,0xb4,0xc6,0xe8,0xdd,0x74,0x1f,0x4b,0xbd,0x8b,0x8a,
    0x70,0x3e,0xb5,0x66,0x48,0x03,0xf6,0x0e,0x61,0x35,0x57,0xb9,0x86,0xc1,0x1d,0x9e,
    0xe1,0xf8,0x98,0x11,0x69,0xd9,0x8e,0x94,0x9b,0x1e,0x87,0xe9,0xce,0x55,0x28,0xdf,
    0x8c,0xa1,0x89,0x0d,0xbf,0xe6,0x42,0x68,0x41,0x99,0x2d,0x0f,0xb0,0x54,0xbb,0x16,
]
_INV_SBOX = [0] * 256
for _i, _v in enumerate(_SBOX):
    _INV_SBOX[_v] = _i
_RCON = [0x01,0x02,0x04,0x08,0x10,0x20,0x40,0x80,0x1b,0x36,0x6c,0xd8,0xab,0x4d]


def _xtime(a):
    a <<= 1
    if a & 0x100:
        a = (a ^ 0x11b) & 0xFF
    return a


def _mul(a, b):
    r = 0
    while b:
        if b & 1:
            r ^= a
        a = _xtime(a)
        b >>= 1
    return r


def _expand_key(key):
    nk = len(key) // 4
    nr = nk + 6
    w = [list(key[4 * i:4 * i + 4]) for i in range(nk)]
    for i in range(nk, 4 * (nr + 1)):
        t = list(w[i - 1])
        if i % nk == 0:
            t = t[1:] + t[:1]
            t = [_SBOX[x] for x in t]
            t[0] ^= _RCON[i // nk - 1]
        elif nk > 6 and i % nk == 4:
            t = [_SBOX[x] for x in t]
        w.append([w[i - nk][j] ^ t[j] for j in range(4)])
    return w, nr


def _encrypt_block(block, w, nr):
    # 状态列主序: s[r][c] = block[4*c + r]
    s = [list(block[i::4]) for i in range(4)]
    # 初始 AddRoundKey
    for c in range(4):
        for r in range(4):
            s[r][c] ^= w[c][r]
    for rnd in range(1, nr + 1):
        for r in range(4):
            for c in range(4):
                s[r][c] = _SBOX[s[r][c]]
        for r in range(1, 4):
            s[r] = s[r][r:] + s[r][:r]        # 正向 ShiftRows: 左旋 r
        if rnd != nr:
            for c in range(4):
                a = [s[r][c] for r in range(4)]
                s[0][c] = _mul(a[0],2) ^ _mul(a[1],3) ^ a[2] ^ a[3]
                s[1][c] = a[0] ^ _mul(a[1],2) ^ _mul(a[2],3) ^ a[3]
                s[2][c] = a[0] ^ a[1] ^ _mul(a[2],2) ^ _mul(a[3],3)
                s[3][c] = _mul(a[0],3) ^ a[1] ^ a[2] ^ _mul(a[3],2)
        for c in range(4):
            for r in range(4):
                s[r][c] ^= w[4 * rnd + c][r]
    out = bytearray(16)
    for c in range(4):
        for r in range(4):
            out[4 * c + r] = s[r][c]
    return bytes(out)


def _decrypt_block(block, w, nr):
    s = [list(block[i::4]) for i in range(4)]
    for c in range(4):
        for r in range(4):
            s[r][c] ^= w[4 * nr + c][r]
    for rnd in range(nr - 1, -1, -1):
        for r in range(1, 4):
            s[r] = s[r][-r:] + s[r][:-r]
        for r in range(4):
            for c in range(4):
                s[r][c] = _INV_SBOX[s[r][c]]
        for c in range(4):
            for r in range(4):
                s[r][c] ^= w[4 * rnd + c][r]
        if rnd:
            for c in range(4):
                a = [s[r][c] for r in range(4)]
                s[0][c] = _mul(a[0],14) ^ _mul(a[1],11) ^ _mul(a[2],13) ^ _mul(a[3],9)
                s[1][c] = _mul(a[0],9)  ^ _mul(a[1],14) ^ _mul(a[2],11) ^ _mul(a[3],13)
                s[2][c] = _mul(a[0],13) ^ _mul(a[1],9)  ^ _mul(a[2],14) ^ _mul(a[3],11)
                s[3][c] = _mul(a[0],11) ^ _mul(a[1],13) ^ _mul(a[2],9) ^ _mul(a[3],14)
    out = bytearray(16)
    for c in range(4):
        for r in range(4):
            out[4 * c + r] = s[r][c]
    return bytes(out)


class _AESEngine(object):
    MODE_ECB = 1
    MODE_CBC = 2

    def __init__(self, key, mode, iv=None):
        if isinstance(key, str):
            key = key.encode('utf-8')
        self.mode = mode
        self.iv = iv or b'\x00' * 16
        if isinstance(self.iv, str):
            self.iv = self.iv.encode('utf-8')
        self.w, self.nr = _expand_key(key)

    def encrypt(self, data):
        if isinstance(data, str):
            data = data.encode('utf-8')
        if self.mode == _AESEngine.MODE_ECB:
            out = bytearray()
            for i in range(0, len(data), 16):
                out += _encrypt_block(data[i:i + 16], self.w, self.nr)
            return bytes(out)
        out = bytearray()
        prev = self.iv
        for i in range(0, len(data), 16):
            blk = bytes(a ^ b for a, b in zip(data[i:i + 16], prev))
            enc = _encrypt_block(blk, self.w, self.nr)
            out += enc
            prev = enc
        return bytes(out)

    def decrypt(self, data):
        if isinstance(data, str):
            data = data.encode('utf-8')
        if self.mode == _AESEngine.MODE_ECB:
            out = bytearray()
            for i in range(0, len(data), 16):
                out += _decrypt_block(data[i:i + 16], self.w, self.nr)
            return bytes(out)
        out = bytearray()
        prev = self.iv
        for i in range(0, len(data), 16):
            blk = data[i:i + 16]
            dec = _decrypt_block(blk, self.w, self.nr)
            out += bytes(a ^ b for a, b in zip(dec, prev))
            prev = blk
        return bytes(out)


class AES(object):

    MODE_ECB = _AESEngine.MODE_ECB
    MODE_CBC = _AESEngine.MODE_CBC
    block_size = 16

    def __init__(self, key, mode, iv=None):
        self._e = _AESEngine(key, mode, iv)

    @classmethod
    def new(cls, key, mode, iv=None):
        return cls(key, mode, iv)

    def encrypt(self, data):
        return self._e.encrypt(data)

    def decrypt(self, data):
        return self._e.decrypt(data)
#<</SECTION>>

try:
    from Crypto.Cipher import AES as AES  
except Exception:
    pass


def _aes_ecb_encrypt_hex(key, text):

    raw = text.encode("utf-8") if isinstance(text, str) else text
    n = 16 - len(raw) % 16
    raw = raw + bytes([n]) * n
    ct = AES.new(key, AES.MODE_ECB).encrypt(raw)
    return ct.hex().upper()


def _aes_cbc_encrypt_b64(key, iv, raw):
    n = 16 - len(raw) % 16
    raw = raw + bytes([n]) * n
    ct = AES.new(key, AES.MODE_CBC, iv).encrypt(raw)
    import base64 as _b64
    return _b64.b64encode(iv + ct).decode()


def _aes_cbc_decrypt_b64(key, text):
    import base64 as _b64
    blob = _b64.b64decode(text.strip())
    pt = AES.new(key, AES.MODE_CBC, blob[:16]).decrypt(blob[16:])
    n = pt[-1]
    if 1 <= n <= 16 and pt[-n:] == bytes([n]) * n:
        pt = pt[:-n]
    return pt.decode("utf-8", "replace")


class FeijipanDrive:

    SHARE_RE = re.compile(r"https?://share\.feijipan\.com/s/([A-Za-z0-9]+)")
    API = "https://api.feijipan.com/"
    KEY = b"dingHao-disk-app"

    _HEADERS = {
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
        "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
                   "image/avif,image/webp,image/apng,*/*;q=0.8"),
        "Accept-Encoding": "gzip, deflate, br, zstd",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "sec-ch-ua": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "same-site",
        "Sec-Fetch-User": "?1",
        "Upgrade-Insecure-Requests": "1",
    }

    def __init__(self):
        self._sess = requests.Session()
        self._sess.trust_env = False
        try:
            self._sess.headers.update(self._HEADERS)
        except Exception:
            pass

    @staticmethod
    def _uuid():
        import random as _r
        import string as _s
        alpha = _s.ascii_letters + _s.digits + "-_"
        return "".join(_r.choice(alpha) for _ in range(20))

    def _common(self, share_id, uuid_=None, code=None):
        import time as _t
        uuid_ = uuid_ or self._uuid()
        p = {"devType": 6, "devModel": "Chrome", "uuid": uuid_,
             "extra": 2, "timestamp": _aes_ecb_encrypt_hex(self.KEY, str(int(_t.time() * 1000)))}
        if share_id:
            p["shareId"] = share_id
        if code:
            p["code"] = code
        p["type"] = 0
        p["offset"] = 1
        p["limit"] = 110
        p["referer"] = ""
        return uuid_, p

    def list_videos(self, share_url, limit=0, code=None, timeout=20):

        m = self.SHARE_RE.search(share_url or "")
        if not m:
            return []
        share_id = m.group(1)
        try:
            uuid_, p = self._common(share_id, code=code)
            url = self.API + "ws/recommend/list?" + "&".join(
                "%s=%s" % (k, quote(str(v), safe="")) for k, v in p.items())
            h = dict(self._HEADERS)
            h["Referer"] = "https://share.feijipan.com/"
            h["Origin"] = "https://share.feijipan.com"
            h["appToken"] = ""
            r = self._sess.post(url, headers=h, timeout=timeout)
            data = r.json()
        except Exception:
            return []
        if not isinstance(data, dict) or str(data.get("status")) not in ("0", "None"):
            return []
        out = []
        for grp in (data.get("list") or []):
            for f in (grp.get("fileList") or []):
                out.append({"file_name": f.get("fileName") or f.get("fileId"),
                            "fid": f.get("fileId"), "size": f.get("fileSize"),
                            "link_id": share_id, "uuid": uuid_})
                if limit and len(out) >= limit:
                    return out
        return out

    def play(self, fid, link_id, uuid_=None, timeout=20):

        import time as _t
        uuid_ = uuid_ or self._uuid()
        ms = int(_t.time() * 1000)
        params = {
            "downloadId": _aes_ecb_encrypt_hex(self.KEY, "%s|" % fid),
            "enable": 1, "devType": 6, "uuid": uuid_,
            "timestamp": _aes_ecb_encrypt_hex(self.KEY, str(ms)),
            "auth": _aes_ecb_encrypt_hex(self.KEY, "%s|%s" % (fid, ms)),
            "shareId": link_id,
        }
        url = self.API + "ws/file/redirect?" + "&".join(
            "%s=%s" % (k, quote(str(v), safe="")) for k, v in params.items())
        h = dict(self._HEADERS)
        h["Referer"] = "https://share.feijipan.com/s/" + str(link_id)
        h["appToken"] = ""
        try:
            r = self._sess.get(url, headers=h, timeout=timeout, allow_redirects=False)
        except Exception:
            return {"parse": 0, "msg": "小飞机直链获取失败"}
        if r.status_code in (301, 302, 303, 307, 308):
            _h1 = getattr(r, "headers", {}) or {}
            loc = _h1.get("Location") or _h1.get("location") or ""
            if loc:
                return {"parse": 0, "url": loc, "header": {"User-Agent": self._HEADERS["User-Agent"]}}
        return {"parse": 0, "msg": "小飞机直链获取失败（分享可能已失效或需登录）"}



# ---- 蓝奏云 HTTP 层（urllib + cookiejar；实测 acw_sc__v2 挑战只有这样能过） ----
_LZ_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.39 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.39")
BROWSER_HEADERS = {
    "User-Agent": _LZ_UA,
    "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
               "image/avif,image/webp,*/*;q=0.8"),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "same-origin",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
}

_LZ_ACW_BOX = [6, 28, 34, 31, 33, 18, 30, 23, 9, 8, 19, 38, 17, 24, 0, 5, 32, 21, 10, 22,
            25, 14, 15, 3, 16, 27, 13, 35, 2, 29, 11, 26, 4, 36, 1, 39, 37, 7, 20, 12]
_LZ_ACW_MASK = "3000176000856006061501533003690027800375"


# ------------------------------------------------------------------ HTTP
class _LzNoRedirect(__import__("urllib.request", fromlist=["x"]).HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


import http.cookiejar as _hcj
_LZ_JAR = _hcj.CookieJar()


def _lz_mk_opener(follow=True):
    import urllib.request
    ctx = __import__("ssl").create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = __import__("ssl").CERT_NONE
    ops = [urllib.request.HTTPSHandler(context=ctx),
           urllib.request.HTTPCookieProcessor(_LZ_JAR)]
    if not follow:
        ops.append(_LzNoRedirect)
    return urllib.request.build_opener(*ops)


_LZ_OPENER = _lz_mk_opener(True)
_LZ_OPENER_NR = _lz_mk_opener(False)


def _lz_req(url, headers=None, data=None, follow=True, timeout=20):
    import urllib.request, urllib.parse, urllib.error
    h = dict(BROWSER_HEADERS)
    if headers:
        h.update(headers)
    body = None
    if isinstance(data, dict):
        body = urllib.parse.urlencode(data).encode()
        h["Content-Type"] = "application/x-www-form-urlencoded"
    elif isinstance(data, str):
        body = data.encode()
    req = urllib.request.Request(url, headers=h, data=body,
                                 method="POST" if body is not None else "GET")
    op = _LZ_OPENER if follow else _LZ_OPENER_NR
    try:
        r = op.open(req, timeout=timeout)
        st = r.status
        hh = {k.lower(): v for k, v in r.headers.items()}
        bb = r.read()
    except urllib.error.HTTPError as e:
        st = e.code
        hh = {k.lower(): v for k, v in e.headers.items()}
        bb = e.read()
    except Exception as e:
        return -1, {}, ("%s: %s" % (type(e).__name__, e)).encode()
    if bb[:2] == b"\x1f\x8b":
        import zlib
        try:
            bb = zlib.decompressobj(31).decompress(bb)
        except Exception:
            pass
    return st, hh, bb


# ------------------------------------------------------------------ acw_sc__v2
def _lz_acw(arg1):

    box = bytearray(len(arg1))
    for i, j in enumerate(_LZ_ACW_BOX):
        if len(box) > j:
            box[j] = ord(arg1[i])
    h1 = box.decode("latin-1")
    out = []
    for i in range(0, min(len(h1), len(_LZ_ACW_MASK)) - 1, 2):
        try:
            v1 = int(h1[i:i + 2], 16)
            v2 = int(_LZ_ACW_MASK[i:i + 2], 16)
        except ValueError:
            break
        out.append("%02x" % (v1 ^ v2))
    return "".join(out)


def _lz_get_html(url, referer=None, timeout=20):

    hdr = {}
    if referer:
        hdr["Referer"] = referer
    st, h, b = _lz_req(url, hdr, follow=True, timeout=timeout)
    t = b.decode("utf-8", "replace")
    for _ in range(8):
        m = re.search(r"arg1='([0-9A-Z]+)'", t)
        if not m:
            break
        val = _lz_acw(m.group(1))
        import http.cookiejar
        dom = url.split("/")[2]
        ck = http.cookiejar.Cookie(version=0, name="acw_sc__v2", value=val,
                                   port=None, port_specified=False,
                                   domain=dom, domain_specified=True,
                                   domain_initial_dot=False, path="/",
                                   path_specified=True, secure=False,
                                   expires=None, discard=False, comment=None,
                                   comment_url=None, rest={"HttpOnly": None},
                                   rfc2109=False)
        _LZ_JAR.set_cookie(ck)
        st, h, b = _lz_req(url, hdr, follow=True, timeout=timeout)
        t = b.decode("utf-8", "replace")
    return st, h, t


# ------------------------------------------------------------------ 工具
def _lz_split_share(url):
    """'https://www.lanzoux.com/b60586' → ('https://www.lanzoux.com', 'b60586')"""
    url = (url or "").strip()
    m = re.match(r"^(https?://[^/]+)/(.*)$", url)
    if not m:
        raise ValueError("不是蓝奏云链接: %s" % url)
    host = m.group(1)
    path = m.group(2).split("?", 1)[0].split("#", 1)[0].strip("/")
    return host, path


def _lz_first(t, pat, default=None):
    m = re.search(pat, t)
    return m.group(1) if m else default


def _lz_list_files(share_url, pwd=None, timeout=20):

    host, sid = _lz_split_share(share_url)
    root = host + "/"
    st, h, t = _lz_get_html(host + "/" + sid, referer=root, timeout=timeout)
    info = {"host": host, "share_id": sid, "http": st, "files": [], "need_pwd": False}
    if "取消分享" in t or "来晚啦" in t:
        info["err"] = "分享已失效"
        return False, info

    # --- 需要提取码的页面 ---
    if "filemoreajax.php" in t or "pwdload" in t or "passwddiv" in t:

        vardefs = dict(re.findall(r"var\s+(\w+)\s*=\s*'([^']*)'", t))
        fid = _lz_first(t, r"file=(\d+)")
        uid = _lz_first(t, r"'uid'\s*:\s*'([^']*)'")
        puid = _lz_first(t, r"'puid'\s*:\s*'([^']*)'")
        tvar = _lz_first(t, r"'t'\s*:\s*(\w+)")
        kvar = _lz_first(t, r"'k'\s*:\s*(\w+)")
        ts = vardefs.get(tvar or "", "")
        k = vardefs.get(kvar or "", "")
        name = _lz_first(t, r"var\s+in7q1h\s*=\s*'([^']*)'")
        if not fid:
            info["err"] = "解析提取码页失败（fid 未找到）"
            return False, info
        if pwd is None:
            info["need_pwd"] = True
            info["err"] = "需要提取码"
            info["fname"] = name
            return False, info
        data = {"lx": 2, "fid": fid, "uid": uid or "", "puid": puid or "",
                "pg": 1, "rep": 0, "t": ts or "", "k": k or "",
                "up": 1, "ls": 1, "pwd": pwd}
        st2, h2, b2 = _lz_req("%s/filemoreajax.php?file=%s" % (host, fid),
                           {"Referer": host + "/" + sid, "Origin": host,
                            "X-Requested-With": "XMLHttpRequest",
                            "Accept": "application/json, text/javascript, */*; q=0.01"},
                           data=data, timeout=timeout)
        try:
            j = json.loads(b2.decode("utf-8", "replace"))
        except Exception:
            info["err"] = "filemoreajax 返回非 JSON: %s" % b2[:160].decode("utf-8", "replace")
            return False, info
        info["zt"] = j.get("zt")
        if str(j.get("zt")) == "3":
            info["err"] = "提取码不正确"
            return False, info
        if str(j.get("zt")) not in ("1", "6"):
            info["err"] = "filemoreajax zt=%s info=%s" % (j.get("zt"), j.get("info"))
            return False, info
        files = []
        for it in (j.get("text") or []):
            files.append({"id": it.get("id"), "name": it.get("name_all"),
                          "size": it.get("size"), "time": it.get("time"),
                          "icon": it.get("icon")})
        if not files:
            info["err"] = "没有文件"
            return False, info
        info["files"] = files
        return True, info

    # --- 无提取码：分享页即文件页 ---
    if "<iframe" in t:
        ttl = _lz_first(t, r"<title>(.*?)</title>", "") or ""
        size = _lz_first(t, r"大小\W*([0-9.]+\s*[BKMG]+)", "")
        info["files"] = [{"id": sid, "name": ttl.replace(" - 蓝奏云", "").strip(),
                          "size": size, "time": "", "icon": ""}]
        return True, info

    # --- 文件夹分享 ---
    subs = re.findall(r'(?:folderlink|mbxfolder).+?href="/([^"]+)"', t)
    if subs:
        info["folder"] = True
        info["subs"] = subs
        return True, info

    info["err"] = "未识别的页面结构（len=%d）" % len(t)
    return False, info


def _lz_file_url(host, file_id, timeout=20):

    st, h, t = _lz_get_html("%s/%s" % (host, file_id), referer=host + "/", timeout=timeout)
    m = re.search(r'<iframe[^>]*src="([^"]+)"', t)
    if not m:
        return False, {"err": "文件页没有 iframe", "http": st}
    src = m.group(1)
    st2, h2, t2 = _lz_get_html(host + src, referer="%s/%s" % (host, file_id), timeout=timeout)
    ajaxdata = _lz_first(t2, r"var\s+ajaxdata\s*=\s*'([^']*)'")
    wp_sign = _lz_first(t2, r"var\s+wp_sign\s*=\s*'([^']*)'")
    kdns = _lz_first(t2, r"var\s+kdns\s*=\s*(\d+)", "0")
    d1 = _lz_first(t2, r"var\s+domain1\s*=\s*'([^']*)'")
    d2 = _lz_first(t2, r"var\s+domain2\s*=\s*'([^']*)'")
    if not ajaxdata or not wp_sign:
        return False, {"err": "iframe 页参数缺失", "head": t2[:200]}

    if not d1 and not d2:
        mx = re.search(r"url\s*:\s*'(/ajaxfiles\.php\?file=\d+)'", t2)
        if mx:
            d1 = host + mx.group(1)
    last_err = None
    for dom_ajax in [x for x in (d1, d2) if x]:
        data = {"action": "downprocess", "websignkey": ajaxdata, "signs": ajaxdata,
                "sign": wp_sign, "websign": "", "kd": kdns, "ves": 1}
        st3, h3, b3 = _lz_req(dom_ajax, {"Referer": "%s/%s" % (host, file_id),
                                       "Origin": host,
                                       "X-Requested-With": "XMLHttpRequest",
                                       "Accept": "application/json, text/javascript, */*; q=0.01"},
                           data=data, timeout=timeout)
        try:
            j = json.loads(b3.decode("utf-8", "replace"))
        except Exception:
            last_err = b3[:160].decode("utf-8", "replace")
            continue
        if str(j.get("zt")) != "1":
            last_err = json.dumps(j, ensure_ascii=False)[:200]
            continue
        dom = j.get("dom") or ""
        url = j.get("url") or ""
        dl = "%s/file/%s" % (dom.rstrip("/"), url.lstrip("/"))

        dl_headers = {"Referer": "%s/%s" % (host, file_id),
                      "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
        st4, h4, b4 = _lz_req(dl, dl_headers, follow=False, timeout=timeout)
        for _ in range(8):
            m = re.search(r"arg1='([0-9A-Z]+)'", b4.decode("utf-8", "replace"))
            if not m:
                break
            val = _lz_acw(m.group(1))
            import http.cookiejar
            dhost = dl.split("/")[2]
            ck = http.cookiejar.Cookie(version=0, name="acw_sc__v2", value=val,
                                       port=None, port_specified=False,
                                       domain=dhost, domain_specified=True,
                                       domain_initial_dot=False, path="/",
                                       path_specified=True, secure=False,
                                       expires=None, discard=False, comment=None,
                                       comment_url=None, rest={"HttpOnly": None},
                                       rfc2109=False)
            _LZ_JAR.set_cookie(ck)
            st4, h4, b4 = _lz_req(dl, dl_headers, follow=False, timeout=timeout)
        loc = h4.get("location", "")
        if loc:
            return True, {"url": loc, "http": st4}
        t4 = b4.decode("utf-8", "replace")

        if "down_r" in t4 and "ajax.php" in t4:
            mf = re.search(r"'file'\s*:\s*'([^']+)'", t4)
            msig = re.search(r"'sign'\s*:\s*'([^']+)'", t4)
            mel = re.search(r"down_r\((\d+)\)", t4)
            if mf and msig:
                aurl = dl.split("?")[0].rstrip("/") + "/ajax.php"
                st5, h5, b5 = _lz_req(aurl, {"Referer": dl,
                                             "X-Requested-With": "XMLHttpRequest"},
                                      data={"file": mf.group(1),
                                            "el": mel.group(1) if mel else "2",
                                            "sign": msig.group(1)}, timeout=timeout)
                try:
                    j3 = json.loads(b5.decode("utf-8", "replace"))
                except Exception:
                    j3 = {}
                if str(j3.get("zt")) == "1" and j3.get("url"):
                    return True, {"url": j3["url"], "http": st5}
                last_err = "验证页 ajax 失败: %s" % b5[:160].decode("utf-8", "replace")
                continue
        # 触发验证
        try:
            j2 = json.loads(t4)
        except Exception:
            j2 = {}
        if isinstance(j2, dict) and j2.get("url"):
            return True, {"url": j2["url"], "http": st4}
        last_err = "download page http=%s body=%s" % (st4, b4[:160].decode("utf-8", "replace"))
    return False, {"err": last_err or "全部域名失败"}


class LanzouDrive:

    SHARE_RE = re.compile(r"https?://([a-z0-9.\-]*lanzou[a-z]*\.(?:com|net|org|cn))/([^/\s\"'<>]+)")

    def __init__(self):
        self._sess = requests.Session()
        self._sess.trust_env = False

    def list_videos(self, share_url, limit=0, code=None, timeout=20):

        if not code:
            m = re.search(r"[?&]pwd=([A-Za-z0-9]+)", share_url or "")
            if m:
                code = m.group(1)
        ok, info = _lz_list_files(share_url, pwd=code, timeout=timeout)
        if not ok:
            return []
        out = []
        for f in (info.get("files") or []):
            out.append({"file_name": f.get("name"), "fid": f.get("id"),
                        "size": f.get("size"), "host": info.get("host"),
                        "share_id": info.get("share_id")})
            if limit and len(out) >= limit:
                break
        return out

    def play(self, fid, host, share_id=None, timeout=20):

        ok, u = _lz_file_url(host, fid, timeout=timeout)
        if ok and u.get("url"):
            return {"parse": 0, "url": u["url"]}
        return {"parse": 0, "msg": u.get("err") or "蓝奏直链获取失败"}


class YidongDrive:

    SHARE_RE = re.compile(r"yun\.139\.com/shareweb/#?/?w?/i/([A-Za-z0-9]+)")
    BASE = "https://share-kd-njs.yun.139.com/yun-share"
    KEY = b"PVGDwmcvfs1uV3d1"
    _HEADERS = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0",
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json;charset=UTF-8",
        "X-Deviceinfo": ("||9|12.27.0|firefox|140.0|12b780037221ab547c682223327dc9cd"
                         "||linux unknow|1920X526|zh-CN|||"),
        "hcy-cool-flag": "1", "CMS-DEVICE": "default", "x-m4c-caller": "PC",
        "X-Yun-Api-Version": "v1",
        "Origin": "https://yun.139.com", "Referer": "https://yun.139.com/",
    }

    def __init__(self):
        self._sess = requests.Session()
        self._sess.trust_env = False

    def _post(self, path, payload, timeout=25):
        import os as _os
        import json as _json
        raw = _json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        iv = _os.urandom(16)
        body = _aes_cbc_encrypt_b64(self.KEY, iv, raw).encode()
        last = None
        for _ in range(3):
            try:
                r = self._sess.post(self.BASE + path, data=body, headers=self._HEADERS, timeout=timeout)
                txt = getattr(r, "text", "") or ""
                try:
                    return True, _json.loads(_aes_cbc_decrypt_b64(self.KEY, txt))
                except Exception:
                    return False, {"raw": txt[:200]}
            except Exception as e:
                last = e
        return False, {"raw": "%s: %s" % (type(last).__name__, last)}

    def _general(self, link_id):
        return self._post("/richlifeApp/devapp/IOutLink/getOutLinkGeneral",
                           {"getOutLinkGeneralReq": {"linkID": link_id, "account": "", "pCaID": "root"}})

    def _list(self, link_id, p_ca_id="", timeout=25, passwd=""):
        req = {"account": "", "linkID": link_id, "pCaID": p_ca_id or "root"}
        if passwd:                      
            req["passwd"] = passwd
        return self._post("/richlifeApp/devapp/IOutLink/getOutLinkInfoV6",
                           {"getOutLinkInfoReq": req}, timeout=timeout)

    def _content(self, link_id, content_id, timeout=25):
        return self._post("/richlifeApp/devapp/IOutLink/getContentInfoFromOutLink",
                           {"getContentInfoFromOutLinkReq": {"account": "", "linkID": link_id,
                                                             "contentId": content_id}}, timeout=timeout)

    @staticmethod
    def _ok(d):
        return isinstance(d, dict) and str(d.get("resultCode")) == "0"

    def list_videos(self, share_url, limit=0, code=None, depth=4, timeout=25):

        m = self.SHARE_RE.search(share_url or "")
        if not m:
            return []
        if not code:
            mp = re.search(r"[?&]pwd=([A-Za-z0-9]+)", share_url or "")
            if mp:
                code = mp.group(1)
        link_id = m.group(1)
        out, files, frontier = [], [], [""]
        for _ in range(max(1, depth)):           
            nxt = []
            for pid in frontier:
                ok, d = self._list(link_id, pid, timeout=timeout, passwd=code or "")
                if not ok or not self._ok(d):
                    continue
                data = d.get("data") or {}
                for c in (data.get("caLst") or []):
                    out.append(c)
                for f in (data.get("coLst") or []):
                    files.append(f)
                if limit and len(files) >= limit:
                    break
                nxt += [c.get("caID") for c in (data.get("caLst") or [])[:3] if c.get("caID")]
            if limit and len(files) >= limit:
                break
            if not nxt:
                break
            frontier = nxt[:8]
        res = []
        for f in files:
            res.append({"file_name": f.get("coName") or f.get("coID"),
                        "fid": f.get("coID"), "size": f.get("coSize"),
                        "link_id": link_id, "suffix": f.get("coSuffix")})
            if limit and len(res) >= limit:
                break
        return res

    def _force_hq(self, url, timeout=15):

        u = str(url or "")
        if ".m3u8" not in u:
            return u
        try:
            r = self._sess.get(u, headers={"User-Agent": self._HEADERS["User-Agent"],
                                           "Referer": "https://yun.139.com/"}, timeout=timeout)
            txt = r.text or ""
        except Exception:
            return u
        if "#EXT-X-STREAM-INF" not in txt:
            return u                       
        best, best_area = None, -1
        lines = [l.strip() for l in txt.splitlines() if l.strip()]
        for i, l in enumerate(lines):
            if l.startswith("#EXT-X-STREAM-INF"):
                mres = re.search(r"RESOLUTION=(\d+)x(\d+)", l)
                if i + 1 < len(lines) and not lines[i + 1].startswith("#"):
                    w = int(mres.group(1)) if mres else 0
                    h = int(mres.group(2)) if mres else 0
                    if w * h > best_area:
                        best_area, best = w * h, lines[i + 1]
        if not best:
            return u
        from urllib.parse import urljoin
        child = urljoin(u, best)
        if "?" not in best and "?" in u:   
            child += "?" + u.split("?", 1)[1]
        return child

    def play(self, fid, link_id, code=None, timeout=25):

        ok, d = self._content(link_id, fid, timeout=timeout)
        if not ok or not self._ok(d):
            return {"parse": 0, "msg": "移动云盘直链获取失败（分享可能已失效）"}
        ci = (d.get("data") or {}).get("contentInfo") or {}
        url = ci.get("presentHURL") or ci.get("presentURL") or ci.get("presentLURL")
        if not url:
            return {"parse": 0, "msg": "移动云盘未返回播放地址（可能非视频或需登录）"}
        url = self._force_hq(url)
        return {"parse": 0, "url": url, "header": {"User-Agent": self._HEADERS["User-Agent"]}}


# ===================== 新增段结束 =====================

SITES = [

    {"id": "pomo", "name": "pomo", "type": "pomo", "site": ["https://pomo.mom"]},
{"id": "玩偶",  "name": "玩偶", "type": "wogg",
     "site": ["https://www.wogg.net", "https://wogg.xxooo.cf", "https://woggpan.xxooo.cf"]},
    {"id": "木偶",  "name": "木偶", "type": "webshare",
     "site": ["https://123.666291.xyz", "https://666.666291.xyz",
              "https://www.muou.site", "https://www.muou.asia"]},
    {"id": "多多",  "name": "多多", "type": "webshare",
     "site": ["https://tv.yydsys.top", "https://tv.yydsys.cc", "https://tv.214521.xyz"]},
    {"id": "欧歌",  "name": "欧歌", "type": "webshare",
     "site": ["https://woog.nxog.eu.org", "https://woog.nxog.fun", "https://woog.430520.xyz"]},
    {"id": "二小",  "name": "二小", "type": "webshare",
     "site": ["https://www.2xiaopan.top", "https://2xiaopan.top",
              "https://www.erxiaozhan.top", "https://www.2xiaozhan.top", "https://wexwp.cc"]},
    {"id": "虎斑",  "name": "虎斑", "type": "webshare", "site": ["http://38.76.197.172:16969"]},
    {"id": "快映",  "name": "快映", "type": "webshare", "site": ["http://38.76.197.172:12521"]},
    {"id": "花卷",  "name": "花卷", "type": "webshare", "site": ["https://www.hjzhencai.top"]},
    {"id": "卡卡",  "name": "卡卡", "type": "kkpan", "site": ["https://www.kkpans.com"]},
    {"id": "即刻",  "name": "即刻", "type": "jike", "site": ["https://api.uuuka.com"]},
    {"id": "指南",  "name": "指南", "type": "zhinan", "site": ["https://4kxc.com"]},
    {"id": "双星",  "name": "双星", "type": "shuangxing", "site": ["https://1.star2.cn"]},
    {"id": "爱盼",  "name": "爱盼", "type": "aipan", "site": ["https://www.aipan.me"]},
    {"id": "觅盘",  "name": "觅盘", "type": "mipan", "site": ["https://www.mipan.so"]},
    {"id": "趣盘",  "name": "趣盘", "type": "qupan", "site": ["https://b.funletu.com"]},
    {"id": "盘搜",  "name": "盘搜", "type": "pansou", "site": ["https://pansou.noisework.cn"]},
    {"id": "盘搜2", "name": "盘搜2", "type": "pansou", "site": ["https://so.252035.xyz"]},
    {"id": "盘搜3", "name": "盘搜3", "type": "pansou", "site": ["https://pan.ailinux.de"]},
    {"id": "大盘搜", "name": "大盘搜", "type": "dapanso", "site": ["https://dapanso.com"]},

    {"id": "皮搜",  "name": "皮搜", "type": "psou", "site": ["https://psou.cc"]},
    {"id": "小云搜", "name": "小云搜", "type": "yunso", "site": ["https://www.yunso.net"]},
    {"id": "花园", "name": "花园", "type": "gardenmix",
     "site": ["https://api.animes.garden"],
     "dmhy_site": ["https://dmhy.fanacg.com", "https://share.dmhy.org"],
     "timeout": 12, "retry": 1,
     "cats": [{"n": "全部", "v": "all"}, {"n": "动画", "v": "g:动画"},
              {"n": "剧场版", "v": "g:剧场版"}, {"n": "剧集", "v": "g:剧集"},
              {"n": "综艺", "v": "g:综艺"}, {"n": "音乐", "v": "g:音乐"},
              {"n": "漫画", "v": "g:漫画"}, {"n": "游戏", "v": "g:游戏"},
              {"n": "特摄", "v": "g:特摄"},
              {"n": "动漫·动画", "v": "d:2"}, {"n": "动漫·漫画", "v": "d:3"},
              {"n": "动漫·音乐", "v": "d:4"}, {"n": "动漫·日剧", "v": "d:6"}]},
]

FILTERS_WEBSHARE = {
    "cateId": [{"n": "电影", "v": "1"}, {"n": "剧集", "v": "2"}, {"n": "综艺", "v": "3"},
               {"n": "动漫", "v": "4"}, {"n": "纪录片", "v": "5"}, {"n": "短剧", "v": "26"}],
    "class": [{"n": "全部", "v": ""}, {"n": "Netflix", "v": "Netflix"},
              {"n": "惊悚", "v": "惊悚"}, {"n": "悬疑", "v": "悬疑"}, {"n": "剧情", "v": "剧情"},
              {"n": "灾难", "v": "灾难"}, {"n": "冒险", "v": "冒险"}, {"n": "动作", "v": "动作"},
              {"n": "科幻", "v": "科幻"}, {"n": "喜剧", "v": "喜剧"}, {"n": "爱情", "v": "爱情"},
              {"n": "奇幻", "v": "奇幻"}, {"n": "恐怖", "v": "恐怖"}, {"n": "战争", "v": "战争"},
              {"n": "犯罪", "v": "犯罪"}, {"n": "动画", "v": "动画"}, {"n": "古装", "v": "古装"},
              {"n": "武侠", "v": "武侠"}, {"n": "权谋", "v": "权谋"}, {"n": "家庭", "v": "家庭"},
              {"n": "历史", "v": "历史"}, {"n": "传记", "v": "传记"}, {"n": "警匪", "v": "警匪"},
              {"n": "江湖", "v": "江湖"}, {"n": "职场", "v": "职场"}, {"n": "音乐", "v": "音乐"},
              {"n": "歌舞", "v": "歌舞"}, {"n": "运动", "v": "运动"}, {"n": "励志", "v": "励志"},
              {"n": "同xing", "v": "同xing"}, {"n": "换身", "v": "换身"}],
    "area": [{"n": "全部", "v": ""}, {"n": "大陆", "v": "大陆"}, {"n": "香港", "v": "香港"},
             {"n": "台湾", "v": "台湾"}, {"n": "美国", "v": "美国"}, {"n": "韩国", "v": "韩国"},
             {"n": "日本", "v": "日本"}, {"n": "英国", "v": "英国"}, {"n": "泰国", "v": "泰国"},
             {"n": "法国", "v": "法国"}, {"n": "印度", "v": "印度"}, {"n": "西班牙", "v": "西班牙"},
             {"n": "俄罗斯", "v": "俄罗斯"}, {"n": "加拿大", "v": "加拿大"},
             {"n": "澳大利亚", "v": "澳大利亚"}, {"n": "意大利", "v": "意大利"},
             {"n": "德国", "v": "德国"}, {"n": "其他", "v": "其他"}],
    "year": [{"n": "全部", "v": ""}] + [{"n": str(y), "v": str(y)} for y in range(2026, 1999, -1)],
    "by": [{"n": "最新", "v": "time"}, {"n": "最热", "v": "hits"}, {"n": "高分好评", "v": "score"}],
}

FILTERS_WOGG = {
    "cateId": [{"n": "电影", "v": "1"}, {"n": "剧集", "v": "2"},
               {"n": "综艺", "v": "3"}, {"n": "动漫", "v": "4"},
               {"n": "纪录片", "v": "5"}, {"n": "短剧", "v": "26"}],
    "class": [{"n": "全部", "v": ""}, {"n": "动作", "v": "动作"}, {"n": "喜剧", "v": "喜剧"},
              {"n": "爱情", "v": "爱情"}, {"n": "科幻", "v": "科幻"}, {"n": "恐怖", "v": "恐怖"},
              {"n": "剧情", "v": "剧情"}, {"n": "战争", "v": "战争"}, {"n": "警匪", "v": "警匪"},
              {"n": "犯罪", "v": "犯罪"}, {"n": "动画", "v": "动画"}, {"n": "奇幻", "v": "奇幻"},
              {"n": "武侠", "v": "武侠"}, {"n": "冒险", "v": "冒险"}, {"n": "枪战", "v": "枪战"},
              {"n": "悬疑", "v": "悬疑"}, {"n": "惊悚", "v": "惊悚"}, {"n": "经典", "v": "经典"},
              {"n": "青春", "v": "青春"}, {"n": "文艺", "v": "文艺"}, {"n": "古装", "v": "古装"},
              {"n": "历史", "v": "历史"}, {"n": "运动", "v": "运动"}, {"n": "纪录片", "v": "纪录片"}],
    "area": [{"n": "全部", "v": ""}, {"n": "大陆", "v": "大陆"}, {"n": "香港", "v": "香港"},
             {"n": "台湾", "v": "台湾"}, {"n": "美国", "v": "美国"}, {"n": "法国", "v": "法国"},
             {"n": "英国", "v": "英国"}, {"n": "日本", "v": "日本"}, {"n": "韩国", "v": "韩国"},
             {"n": "德国", "v": "德国"}, {"n": "泰国", "v": "泰国"}, {"n": "印度", "v": "印度"},
             {"n": "意大利", "v": "意大利"}, {"n": "西班牙", "v": "西班牙"},
             {"n": "加拿大", "v": "加拿大"}, {"n": "其他", "v": "其他"}],
    "year": [{"n": "全部", "v": ""}] + [{"n": str(y), "v": str(y)} for y in range(2026, 1999, -1)],
    "by": [{"n": "最新", "v": "time"}, {"n": "最热", "v": "hits"}, {"n": "高分好评", "v": "score"}],
}



def _abs(base, href):
    if not href:
        return ""
    if href.startswith("//"):
        return "https:" + href
    if href.startswith("/"):
        return base + href
    if href.startswith("http"):
        return href
    return base + "/" + href


PLAY2DETAIL_RE = re.compile(r"/(?:index\.php/)?vod/play/id/(\d+)[^\"']*")


def _to_detail_url(url):

    m = PLAY2DETAIL_RE.search(url or "")
    if not m:
        return url
    base = url.split("/index.php")[0].split("/vod/")[0]
    return f"{base}/index.php/vod/detail/id/{m.group(1)}.html"


def _extract_pans(text):

    found = {}
    for name, rx in PAN_RES:
        for m in rx.finditer(text or ""):
            u = m.group(0).rstrip("\\\"'.,;)")
            if u not in found.setdefault(name, []):
                found[name].append(u)
    return found



_POMO_PINNED = {"3684", "4200"}   


def _pomo_parse_list(html):

    vods, seen = [], set()
    cards = re.split(r'(?=<a href="https?://pomo\.mom/\d+"[^>]*class="block)', html or "")
    for c in cards[1:]:
        m = re.search(r'href="https?://pomo\.mom/(\d+)"', c)
        if not m:
            continue
        vid = m.group(1)
        ma = re.search(r'alt="([^"]{1,100})"', c)
        mi = re.search(r'<img[^>]+src="(https?://[^"]+)"', c)
        name = (ma.group(1) if ma else "").strip()
        if not name or vid in seen or vid in _POMO_PINNED:
            continue
        seen.add(vid)
        vods.append({"vod_id": "https://pomo.mom/%s" % vid, "vod_name": name,
                     "vod_pic": mi.group(1) if mi else "", "vod_remarks": "4K原盘"})
    return vods


def pomo_category(site, tid, pg, extend):
    base = site["url"].rstrip("/")
    slug = str(tid).strip("/")
    p = int(pg or 1)
    if not slug or slug == "pomo":
        url = base + ("/page/%d" % p if p > 1 else "/")
    else:
        url = "%s/%s" % (base, slug) + ("/page/%d" % p if p > 1 else "")
    return _pomo_parse_list(http_get(site["session"], url, timeout=10))


def pomo_search(site, key, pg):
    base = site["url"].rstrip("/")
    p = int(pg or 1)
    url = "%s/?keyword=%s" % (base, quote(key)) + ("&page=%d" % p if p > 1 else "")
    return _pomo_parse_list(http_get(site["session"], url, timeout=10))


def pomo_detail(site, url):

    html = http_get(site["session"], url, timeout=10)
    title = ""
    mt = re.search(r"<title>([^<]+)</title>", html or "")
    if mt:
        title = re.sub(r"[\s\-–—]*4K原盘免费下载.*$", "", mt.group(1)).strip()
    pic = ""
    mp = (re.search(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"', html or "")
          or re.search(r'<img[^>]+src="([^"]+)"[^>]*(?:cover|poster)', html or ""))
    if mp:
        pic = mp.group(1)
    content = ""
    text = re.sub(r"<[^>]+>", "", html or "")
    mc = re.search(r"剧情简介(.{10,800}?)(?:影视剧照|资源下载)", text, re.S)
    if mc:
        content = re.sub(r"\s+", " ", mc.group(1)).strip()
    pans = {}
    for m in re.finditer(r'data-url="([^"]+)"', html or ""):
        u = m.group(1)
        for kind, rx in PAN_RES:
            if rx.search(u):
                pans.setdefault(kind, [])
                if u not in pans[kind]:
                    pans[kind].append(u)
                break

    for kind, rx in PAN_RES:
        for u in rx.findall(html or ""):
            pans.setdefault(kind, [])
            if u not in pans[kind]:
                pans[kind].append(u)
    return pans, title, pic, content


def maccms_categories(site):
    if site["type"] == "wogg":
        return FILTERS_WOGG["cateId"]
    return FILTERS_WEBSHARE["cateId"]


CAT_ALIASES = {
    "1":  ("电影", "影片"),
    "2":  ("剧集", "电视剧", "连续剧"),
    "3":  ("综艺", "娱乐"),
    "4":  ("动漫", "动画", "卡通"),
    "5":  ("纪录片", "纪录"),
    "26": ("短剧", "微短剧"),
}
_CAT_SKIP_PREFIX = ("更多", "全部", "查看", "首页")


def webshare_type_map(site):

    if "_typemap" in site:
        return site["_typemap"]
    tmap = None
    try:
        _ensure_url(site)
        pairs = []
        for path in ("/", "/index.php/vod/show/id/1.html"):
            try:
                html = http_get(site["session"], site["url"] + path, timeout=8)
            except Exception:
                continue
            if BeautifulSoup is not None:
                soup = BeautifulSoup(html, "html.parser")
                for a in soup.select("a[href*='/vod/type/id/'], a[href*='/vod/show/id/']"):
                    m = re.search(r"/id/(\d+)", a.get("href", ""))
                    name = (a.get("title") or a.get_text(strip=True) or "").strip()
                    if m and name:
                        pairs.append((m.group(1), name))
            else:
                for m in re.finditer(r'<a[^>]*href="[^"]*/vod/(?:type|show)/id/(\d+)[^"]*"[^>]*>(.*?)</a>',
                                     html, re.S):
                    name = re.sub(r"<[^>]+>", "", m.group(2)).strip()
                    if name:
                        pairs.append((m.group(1), name))
            if pairs:
                break
        clean, seen = [], set()
        for rid, name in pairs:
            name = name.replace("\xa0", "").replace("&nbsp;", "").strip()
            if not name or name.startswith(_CAT_SKIP_PREFIX) or (rid, name) in seen:
                continue
            seen.add((rid, name))
            clean.append((rid, name))
        if clean:
            tmap = {}
            for std, aliases in CAT_ALIASES.items():
                for rid, name in clean:  
                    if any(a in name for a in aliases):
                        tmap.setdefault(std, rid)
                        break
            if not tmap:

                ids = {rid for rid, _ in clean}
                if {"1", "2", "3", "4"} <= ids:
                    tmap = {"1": "1", "2": "2", "3": "3", "4": "4"}
    except Exception:
        tmap = None
    site["_typemap"] = tmap
    return tmap


def resolve_webshare_cat(site, std_id):

    tmap = webshare_type_map(site)
    if tmap is None:
        return str(std_id)  
    return tmap.get(str(std_id))



WOGG_FALLBACK_MAP = {"1": "1", "2": "2", "3": "4", "4": "3", "26": "6"}

def wogg_type_map(site):

    if "_woggmap" in site:
        return site["_woggmap"]
    tmap = None
    try:
        _ensure_url(site)
        html = http_get(site["session"], site["url"] + "/", timeout=8)
        pairs = []
        if html:
            if BeautifulSoup is not None:
                soup = BeautifulSoup(html, "html.parser")
                for a in soup.select("a[href]"):
                    href = a.get("href", "") or ""
                    m = re.search(r"vodshow/(\d+)", href) or re.search(r"/vod/show/id/(\d+)", href)
                    if not m:
                        continue
                    name = (a.get("title") or a.get_text(strip=True) or "").strip()
                    if not name:
                        img = a.select_one("img")
                        if img is not None:
                            name = (img.get("alt") or "").strip()
                    if name:
                        pairs.append((m.group(1), name))
            else:
                for m in re.finditer(
                        r'<a[^>]*href="[^"]*?(?:vodshow/(\d+)|/vod/show/id/(\d+))[^"]*"[^>]*>(.*?)</a>',
                        html, re.S):
                    g = m.group(1) or m.group(2)
                    name = re.sub(r"<[^>]+>", "", m.group(3)).strip()
                    if g and name:
                        pairs.append((g, name))
        clean, seen = [], set()
        for rid, name in pairs:
            name = name.replace("\xa0", "").replace("&nbsp;", "").strip()
            if not name or name.startswith(_CAT_SKIP_PREFIX) or (rid, name) in seen:
                continue
            seen.add((rid, name))
            clean.append((rid, name))
        if clean:
            tmap = {}
            for std, aliases in CAT_ALIASES.items():
                for rid, name in clean:
                    if any(a in name for a in aliases):
                        tmap.setdefault(std, rid)
                        break
    except Exception:
        tmap = None
    site["_woggmap"] = tmap
    return tmap


def resolve_wogg_cat(site, std_id):

    tmap = wogg_type_map(site)
    if tmap is None:
        tmap = WOGG_FALLBACK_MAP
    return tmap.get(str(std_id))



def maccms_category_url(site, cat_id, pg, extend, index_php=False):
    extend = extend or {}
    cls = quote(extend.get("class", "") or "")
    area = quote(extend.get("area", "") or "")
    year = extend.get("year", "") or ""
    by = extend.get("by", "") or ""
    if site["type"] == "wogg":

        pre = "/index.php" if index_php else ""
        return f"{site['url']}{pre}/vodshow/{cat_id}-{area}-{by}-{cls}-----{pg}---{year}.html"
    if cls or area or year or by:

        u = f"{site['url']}/index.php/vod/show"
        if area:
            u += f"/area/{area}"
        if by:
            u += f"/by/{by}"
        if cls:
            u += f"/class/{cls}"
        u += f"/id/{cat_id}/page/{pg}"
        if year:
            u += f"/year/{year}"
        return u + ".html"
    return f"{site['url']}/index.php/vod/show/id/{cat_id}/page/{pg}.html"


def maccms_parse_list(site, html):
    if BeautifulSoup is None:
        return []
    soup = BeautifulSoup(html, "html.parser")
    vods = []
    for item in soup.select(".module-item"):
        link = item.select_one(".module-item-pic a") or item.select_one("a")
        if link is None and item.name == "a" and item.get("href"):
            link = item  
        title = item.select_one(".module-item-title") or item.select_one(".module-poster-item-title")
        pic = item.select_one(".module-item-pic img") or item.select_one("img")
        remark = item.select_one(".module-item-text") or item.select_one(".module-item-note")
        if link and (title or link.get("title")):
            vods.append({
                "vod_id": _to_detail_url(_abs(site["url"], link.get("href", ""))),
                "vod_name": (title.get_text(strip=True) if title else "") or link.get("title", ""),
                "vod_pic": (pic.get("data-src") or pic.get("data-original") or pic.get("src")) if pic else "",
                "vod_remarks": remark.get_text(strip=True) if remark else "",
            })
    if not vods:  
        for item in soup.select(".module-card-item, .module-search-item, .module-items .module-item"):
            link = item.select_one("a")
            pic = item.select_one("img")
            if link and link.get("href"):
                name = link.get("title") or (pic.get("alt") if pic else "") or link.get_text(strip=True)
                vods.append({"vod_id": _to_detail_url(_abs(site["url"], link["href"])),
                             "vod_name": name,
                             "vod_pic": (pic.get("data-src") or pic.get("src")) if pic else "",
                             "vod_remarks": ""})
    return vods


def maccms_category(site, tid, pg, extend):
    cat_id = (extend or {}).get("cateId") or maccms_categories(site)[0]["v"]
    if site["type"] == "webshare":
        cat_id = resolve_webshare_cat(site, cat_id)
        if cat_id is None:
            return []  
    elif site["type"] == "wogg":
        cat_id = resolve_wogg_cat(site, cat_id)
        if cat_id is None:
            return []  
    html = http_get(site["session"], maccms_category_url(site, cat_id, pg, extend or {}))
    vods = maccms_parse_list(site, html)
    if not vods and site["type"] == "wogg":

        html = http_get(site["session"], maccms_category_url(site, cat_id, pg, extend or {}, index_php=True))
        vods = maccms_parse_list(site, html)
    return vods


def maccms_search(site, key, pg):
    if site["type"] == "wogg":
        url = f"{site['url']}/vodsearch/-------------.html?wd={quote(key)}&submit="
        html = http_get(site["session"], url)
        return maccms_parse_list(site, html)
    url = f"{site['url']}/index.php/vod/search/page/{pg}/wd/{quote(key)}.html"
    html = http_get(site["session"], url)
    if BeautifulSoup is None:
        return []
    soup = BeautifulSoup(html, "html.parser")
    vods = []
    for card in soup.select(".module-search-item"):
        link = card.select_one("a")
        title = card.select_one("h3") or card.select_one(".module-item-title")
        pic = card.select_one("img")
        remark = card.select_one(".video-info-aux") or card.select_one(".module-item-text")
        if link and title:
            vods.append({
                "vod_id": _to_detail_url(_abs(site["url"], link.get("href", ""))),
                "vod_name": title.get_text(strip=True),
                "vod_pic": (pic.get("data-src") or pic.get("src")) if pic else "",
                "vod_remarks": remark.get_text(strip=True) if remark else "",
            })
    if not vods:
        vods = maccms_parse_list(site, html)
    return vods


def maccms_detail_pans(site, detail_url):

    html = http_get(site["session"], _to_detail_url(detail_url), timeout=10)
    found = {}
    if BeautifulSoup is not None:
        soup = BeautifulSoup(html, "html.parser")
        for row in soup.select(".module-row-text"):
            link_elem = row.select_one("[data-clipboard-text]")
            if link_elem:
                url = link_elem.get("data-clipboard-text", "")
                for name, rx in PAN_RES:
                    if rx.search(url):
                        found.setdefault(name, [])
                        if url not in found[name]:
                            found[name].append(url)
    if not found:  
        found = _extract_pans(html)
    return found, html


# ----- 卡卡（kkpans API） -----
def kkpan_search(site, key, pg):
    url = f"{site['url']}/api/resources/public?page={pg}&limit=24&search={quote(key)}"
    data = json.loads(http_get(site["session"], url))
    return [{"vod_id": f"kk:{it.get('id')}",
             "vod_name": it.get("file_name", ""),
             "vod_pic": "",
             "vod_remarks": str(round((it.get("file_size") or 0) / 1073741824, 1)) + "G"}
            for it in (data.get("data") or [])]


def kkpan_category(site, tid, pg, extend):
    url = f"{site['url']}/api/resources/public?page={pg}&limit=24"
    data = json.loads(http_get(site["session"], url))
    return [{"vod_id": f"kk:{it.get('id')}",
             "vod_name": it.get("file_name", ""),
             "vod_pic": "",
             "vod_remarks": (it.get("created_at") or "")[:10]}
            for it in (data.get("data") or [])]


def kkpan_detail(site, real_id):
    rid = real_id.split(":", 1)[-1]
    data = json.loads(http_get(site["session"], f"{site['url']}/api/resources/public/{rid}"))
    d = data.get("data") or {}
    pans = {}
    link = d.get("share_link", "")
    if link:
        for name, rx in PAN_RES:
            if rx.search(link):
                pans[name] = [link]
    if not pans:
        pans = _extract_pans(json.dumps(d, ensure_ascii=False))
    return pans, d.get("description", "") or d.get("file_name", "")


# ----- 即刻（uuuka API） -----
_JK_STRIP_RE = re.compile(r"[\s\-_·:：,，.。!！?？'\"“”‘’()（）\[\]【】《》<>]+")


def _jk_norm(s):

    return _JK_STRIP_RE.sub("", str(s or "")).lower()


def jike_search(site, key, pg):

    data = json.loads(http_get(site["session"],
                               f"{site['url']}/api/search?keyword={quote(key)}&limit=50"))
    items = ((data.get("data") or {}).get("items")) or []
    vods = [{"vod_id": it.get("source_link", ""),
             "vod_name": re.sub(r"</?em>", "", it.get("title", "")),
             "vod_pic": "",
             "vod_remarks": it.get("update_time", "")[:16]}
            for it in items if it.get("source_link")]
    for v in vods:                                
        _cache_link_title(v["vod_id"], v["vod_name"])
    kw = _jk_norm(key)

    def score(v):
        t = _jk_norm(v["vod_name"])
        if kw and kw in t:
            return (0, len(t))          
        cover = difflib.SequenceMatcher(None, kw, t).find_longest_match().size if kw else 0
        return (1, -cover)              

    vods.sort(key=score)
    return vods



PANSOU_KINDS = [
    ("UC",      re.compile(r"https?://drive\.uc\.cn/s/")),
    ("夸克",    re.compile(r"https?://pan\.quark\.cn/s/")),
    ("小飞机",  re.compile(r"https?://share\.feijipan\.com/s/")),
    ("蓝奏",    re.compile(r"https?://[a-z0-9.\-]*lanzou[a-z]*\.(?:com|net|org|cn)/")),
    ("移动云盘", re.compile(r"https?://yun\.139\.com/shareweb/")),
]


_DAPANSO_LINK = re.compile(r'href="(https?://(?:pan\.quark\.cn|drive\.uc\.cn|caiyun\.139\.com)/s?/[\w?=&\-]+)"')


def dapanso_search(site, key, pg):

    pg = int(pg or 1)
    try:
        t = http_get(site["session"],
                      f"{site['url']}/search?keyword={quote(key)}&page={pg}", timeout=12)
    except Exception:
        return []
    if not t:
        return []
    vods = []
    for c in re.split(r'<div class="item(?: |")', t)[1:]:
        m2 = re.search(r'class="title"[^>]*>((?:(?!</a>).)*)</a>', c)
        if not m2:
            continue
        title = re.sub(r'<[^>]+>', '', m2.group(1)).strip()[:40]
        if not title:
            continue
        links = list(dict.fromkeys(_DAPANSO_LINK.findall(c)))
        for u in links:
            kind = "夸克" if "quark" in u else ("UC" if "uc.cn" in u else "移动云盘")
            _cache_link_title(u, title)
            vods.append({"vod_id": u, "vod_name": title, "vod_pic": "",
                         "vod_remarks": kind + "免登"})
    return vods


def pansou_search(site, key, pg):

    data = json.loads(http_get(site["session"], f"{site['url']}/api/search?kw={quote(key)}"))
    mbt = ((data.get("data") or {}).get("merged_by_type")) or {}
    vods = []
    per_kind = {}
    for kind_list in mbt.values():
        for it in (kind_list or []):
            u = (it.get("url") or "").strip()
            if not u:
                continue
            kind = None
            for name, rx in PANSOU_KINDS:
                if rx.search(u):
                    kind = name
                    break
            if not kind:
                continue
            if per_kind.get(kind, 0) >= 30:      
                continue
            pwd = (it.get("password") or "").strip()
            if pwd and "?" not in u:
                u = u + "?pwd=" + quote(pwd)
            per_kind[kind] = per_kind.get(kind, 0) + 1
            note = (it.get("note") or "").strip()
            _cache_link_title(u, note)           
            vods.append({"vod_id": u, "vod_name": note or u,
                         "vod_pic": "", "vod_remarks": kind + "免登"})
    return vods



FREE_KINDS = ("UC", "夸克", "小飞机", "蓝奏", "移动云盘")


def _free_kind(u):

    for name, rx in PAN_RES:
        if name in FREE_KINDS and rx.search(u or ""):
            return name
    return ""


_LINK_TITLES = {}


def _cache_link_title(url, name):
    name = re.sub(r"</?em>", "", str(name or "")).strip()
    if not url or not name or name.startswith("http"):
        return
    _LINK_TITLES[url] = name
    if len(_LINK_TITLES) > 600:          
        _LINK_TITLES.pop(next(iter(_LINK_TITLES)))


def _guess_show_name(fname):

    base = re.sub(r"\.[a-zA-Z0-9]{2,4}$", "", (fname or "").strip())
    base = re.split(r"[(\[【]", base)[0]                                   
    base = re.split(r"(?i)[. _\-]s\d{1,2}(?:e\d{1,3})?\b", base)[0]        
    base = re.split(r"(?i)[. _\-]e\d{1,3}\b", base)[0]                     
    base = re.split(r"第\s*\d{1,3}\s*[集期话回]", base)[0]
    base = re.split(r"(?i)\b(?:2160p|1080p|720p|[48]k|web[-. ]?dl|webrip|hdr|hevc|"
                    r"x26[45]|h\.?26[45]|aac|dts|ma\d|remux|blu[-. ]?ray)\b.*", base)[0]
    base = re.split(r"(?<!\d)(?:19|20)\d{2}(?!\d).*", base)[0]             
    base = base.strip(" ._-—、")
    base = re.sub(r"^\d{1,3}[ ._\-、]+", "", base)                         
    base = re.sub(r"[ ._\-]\d{1,3}$", "", base)                            
    base = base.strip(" ._-—、")
    return base if 2 <= len(base) <= 24 else ""


def _best_show_name(fnames):

    best = ""
    for fn in list(fnames or [])[:5]:
        g = _guess_show_name(fn)
        if not g:
            continue
        if not best:
            best = g
        elif re.search(r"[一-鿿]", g) and not re.search(r"[一-鿿]", best):
            best = g
        elif len(g) > len(best) and bool(re.search(r"[一-鿿]", g)) == bool(re.search(r"[一-鿿]", best)):
            best = g
    return best



def psou_search(site, key, pg):
    try:
        r = site["session"].post(f"{site['url']}/api/front/search_start",
                                 data={"title": key}, timeout=8)
        data = r.json()
    except Exception:
        return []
    items = ((data.get("data") or {}).get("local")) or []
    vods = []
    for it in items:
        u = (it.get("url") or "").strip()
        kind = _free_kind(u)
        if not kind:
            continue
        pwd = (it.get("code") or "").strip()
        if pwd and "?" not in u:
            u = u + "?pwd=" + quote(pwd)     
        name = re.sub(r"</?em>", "", it.get("title") or "").strip()
        _cache_link_title(u, name)               
        vods.append({"vod_id": u, "vod_name": name or u, "vod_pic": "",
                     "vod_remarks": f"{kind}免登 {(it.get('datetime') or '')[:10]}".strip()})
    return vods


def yunso_search(site, key, pg):
    data = json.loads(http_get(site["session"],
                               f"{site['url']}/api/Core/search2?wd={quote(key)}"))
    html = (data.get("data") or "").replace("\\/", "/")
    vods, seen = [], set()
    from html import unescape as _unesc
    for m in re.finditer(r'<a\b[^>]*?url="([^"]+)"([^>]*)>(.*?)</a>', html, re.S):
        u = m.group(1).strip().rstrip("?&")
        kind = _free_kind(u)
        if not kind or u in seen:
            continue
        seen.add(u)
        pm = re.search(r'\bpa="([^"]*)"', m.group(2) or "")
        pwd = (pm.group(1).strip() if pm else "")
        if pwd and "?" not in u:
            u += "?pwd=" + quote(pwd)        
        name = _unesc(re.sub(r"<[^>]+>", "", m.group(3))).strip()
        _cache_link_title(u, name)               
        vods.append({"vod_id": u, "vod_name": name or u,
                     "vod_pic": "", "vod_remarks": f"{kind}免登"})
        if len(vods) >= 40:
            break
    return vods


def jike_category(site, tid, pg, extend):
    data = json.loads(http_get(site["session"], f"{site['url']}/api/contents/?page={pg}"))
    items = ((data.get("data") or {}).get("items")) or []
    vods = [{"vod_id": it.get("source_link", ""),
             "vod_name": re.sub(r"</?em>", "", it.get("title", "")),
             "vod_pic": "",
             "vod_remarks": it.get("update_time", "")[:16]}
            for it in items if it.get("source_link")]
    for v in vods:                                
        _cache_link_title(v["vod_id"], v["vod_name"])
    return vods


# ----- 趣盘（funletu API） -----
def qupan_search(site, key, pg):
    body = {"keyword": key, "categoryid": 0, "filetypeid": 1, "courseid": 1,
            "page": pg, "pageSize": 15, "sortBy": "sort", "order": "desc", "offset": 0}
    r = site["session"].post(f"{site['url']}/search", json=body, timeout=8,
                             headers={"Origin": "https://b.funletu.com",
                                      "Referer": "https://b.funletu.com/search"})
    data = r.json()
    if data.get("code") != 200:
        return []
    vods = []
    for it in ((data.get("data") or {}).get("list") or []):
        u = it.get("url", "")
        if not u:
            continue
        title = re.sub(r"</?em>", "", it.get("title", ""))
        _cache_link_title(u, title)              
        vods.append({"vod_id": u,
                     "vod_name": title,
                     "vod_pic": "",
                     "vod_remarks": it.get("updatetime", "")})
    return vods


# ----- 爱盼（aipan API） -----
def aipan_search(site, key, pg):
    data = json.loads(http_get(site["session"], f"{site['url']}/api/movies/search?q={quote(key)}"))
    return [{"vod_id": f"ap:{m.get('id')}",
             "vod_name": m.get("title", ""),
             "vod_pic": m.get("cover", ""),
             "vod_remarks": m.get("subtitle", "") or str(m.get("rate", ""))}
            for m in (data.get("movies") or [])]


def aipan_category(site, tid, pg, extend):
    data = json.loads(http_get(site["session"],
                               f"{site['url']}/api/movies/list?page={pg}&pageSize=30"))
    items = data.get("movies") or (data.get("data") or {}).get("movies") or []
    return [{"vod_id": f"ap:{m.get('id')}",
             "vod_name": m.get("title", ""),
             "vod_pic": m.get("cover", ""),
             "vod_remarks": str(m.get("rate", ""))}
            for m in items]


def aipan_detail(site, real_id):
    rid = real_id.split(":", 1)[-1]
    data = json.loads(http_get(site["session"], f"{site['url']}/api/movies/detail/{rid}"))
    pans = {}
    for pl in (data.get("panLinks") or []):
        u = pl.get("url") or pl.get("link") or ""
        if u:
            for name, rx in PAN_RES:
                if rx.search(u):
                    pans.setdefault(name, [])
                    if u not in pans[name]:
                        pans[name].append(u)
    if not pans:
        pans = _extract_pans(json.dumps(data, ensure_ascii=False))
    return pans, data.get("synopsis", "")


# ----- 觅盘（mipan，已换 PanSou 系后端，需 token） -----
def _mipan_token(site):
    if site.get("_token"):
        return site["_token"]
    try:
        r = site["session"].get(f"{site['url']}/api/token", timeout=5)
        d = r.json()
        site["_token"] = d.get("token") or (d.get("data") or {}).get("token", "")
    except Exception:
        site["_token"] = ""
    return site["_token"]


def mipan_search(site, key, pg):
    token = _mipan_token(site)
    if not token:
        return []

    r = site["session"].post(f"{site['url']}/api/search",
                             json={"kw": key, "page": pg},
                             headers={"x-mipan-token": token}, timeout=8)
    data = r.json()
    d = data.get("data") or {}
    if isinstance(d, list):  
        pairs = [(None, it) for it in d]
    else:
        mbt = d.get("merged_by_type") or {}
        pairs = [(typ, it) for typ, arr in mbt.items() for it in (arr or [])]
    vods, seen = [], set()
    for typ, it in pairs:
        if not isinstance(it, dict):
            continue
        raw = it.get("url") or it.get("link") or ""
        pwd = it.get("password") or ""
        u, pan = "", ""
        for name, rx in PAN_RES:
            m = rx.search(raw)
            if m:
                u, pan = m.group(0), name
                break
        if pan not in ("UC", "夸克", "小飞机", "蓝奏", "移动云盘"):
            continue  
        if pwd and "?pwd=" not in u:
            u += f"?pwd={pwd}"  
        if u in seen:
            continue
        seen.add(u)
        title = re.sub(r"</?em>", "", it.get("note") or it.get("title") or it.get("name") or "")
        _cache_link_title(u, title)              
        vods.append({"vod_id": u, "vod_name": title.strip() or u, "vod_pic": "",
                     "vod_remarks": (it.get("datetime") or it.get("time") or "")[:16]})
        if len(vods) >= 30:
            break
    return vods


# ----- 指南（wordpress） -----
ZHINAN_CATS = [{"n": "最新", "v": "zuixin"}, {"n": "电影", "v": "dianying"},
               {"n": "剧集", "v": "juji"}, {"n": "TOP250", "v": "top250"}]


def zhinan_category(site, tid, pg, extend):
    cat = (extend or {}).get("cateId") or "zuixin"
    url = f"{site['url']}/books/{cat}" + (f"/page/{pg}" if pg > 1 else "")
    html = http_get(site["session"], url)
    return _wp_parse(site, html)


def zhinan_search(site, key, pg):
    html = http_get(site["session"], f"{site['url']}/?s={quote(key)}" + (f"&paged={pg}" if pg > 1 else ""))
    return _wp_parse(site, html)


def _wp_parse(site, html):
    if BeautifulSoup is None:
        return []
    soup = BeautifulSoup(html, "html.parser")
    vods = []
    for a in soup.select("a[href*='/book']"):
        href = a.get("href", "")
        if not re.search(r"/book[^/]*/\d+[^/]*\.html$|/books?/\d+", href):
            continue
        img = a.select_one("img")
        title = a.get("title") or (img.get("alt") if img else "") or a.get_text(strip=True)
        if not title or len(title) < 2:
            continue
        vods.append({"vod_id": _abs(site["url"], href), "vod_name": title,
                     "vod_pic": (img.get("src") or img.get("data-src")) if img else "",
                     "vod_remarks": ""})
    seen, out = set(), []
    for v in vods:
        if v["vod_id"] not in seen:
            seen.add(v["vod_id"])
            out.append(v)
    return out



_G_TAG = re.compile(r"^(?:\d{4}|\d{1,4}[-~]\d{1,4}|\d{1,3}|\d+[-]\d+|S\d{2}E\d{2,3}|E\d{1,3}|"
                    r"AVC|HEVC|AAC|FLAC|GB|BIG5|CHS|CHT|JPN|ENG|WEBRip|BDRip|WEBDL|"
                    r"1080P|720P|2160P|480P|4K|2K|HDR|60FPS|国语|粤语|简体|繁体|简繁|双语|内嵌|外挂|"
                    r"字幕|生肉|熟肉|CH|JP|全集|合集|完结|连载|番剧|国漫|日漫|剧场版|动画|漫画|"
                    r"特摄|日剧|美剧|剧集|综艺|音乐|游戏|其他|TV|OVA|OAD|SP|Movie|NCOP|NCED)$", re.I)
_G_GRP = re.compile(r"(?:字幕社|字幕组|制作组|压制组|Raw|Sub|Fansub|\d{4}(?:春|夏|秋|冬)(?:季|新)(?:日剧|日漫|新番|档))", re.I)
_G_EP = re.compile(r"^(?:第?\s*\d{1,4}\s*[话集期回]|E[Pp]?\d{1,3})$")


def _garden_clean_title(title):

    if not title:
        return ""
    plain = re.split(r"\[[^\]]*\]|【[^】]*】", title)
    plain = [p.strip(" -_·|/｜\t") for p in plain if p.strip(" -_·|/｜\t")]
    if plain:
        cand = plain[0]
        cand = re.sub(r"[\s\-·]*(?:19|20)\d{2}$", "", cand).strip()
        cand = re.sub(r"\s*第?\s*\d{1,4}\s*[话話集期回卷]\s*$", "", cand).strip()
        cand = re.split(r"\s*[/｜]\s*", cand)[0].strip()
        if len(cand) >= 2 and not _G_EP.match(cand):
            return cand[:36]

    segs = re.findall(r"【([^】]{1,40})】", title) + re.findall(r"\[([^\[\]]{1,40})\]", title)[1:]
    for s in segs:
        s = s.strip()
        if not s or _G_TAG.match(s) or _G_GRP.search(s) or _G_EP.match(s):
            continue
        if re.fullmatch(r"[A-Za-z0-9 \-]+", s) and plain:
            continue
        return s[:36]

    t = title.strip()
    t = re.sub(r"^(?:\[[^\]]*\]|【[^】]*】)\s*", "", t).strip()
    if t:
        t2 = re.split(r"\s*[/｜]\s*", t)[0].strip()
        if len(t2) >= 2 and not _G_EP.match(t2):
            return t2[:36]
    return re.sub(r"^[【\[]|[]】]$", "", title.strip())[:36]


# ----- 海报三源（AniList → Kitsu → Bangumi，全部 30 分钟缓存含未命中负缓存） -----
_G_POSTER_CACHE = {}


def _al_cover(name):

    try:
        r = requests.post("https://graphql.anilist.co", timeout=6,
                          json={"query": 'query($s:String){Page(perPage:1){media(search:$s,type:ANIME){coverImage{large}}}}',
                                "variables": {"s": name}},
                          headers={"User-Agent": MOBILE_UA, "Content-Type": "application/json"})
        med = r.json()["data"]["Page"]["media"]
        if med:
            u = (med[0].get("coverImage") or {}).get("large") or ""
            if u.startswith("http"):
                return u
    except Exception:
        pass
    return ""


def _kitsu_cover(name):

    try:
        r = requests.get("https://kitsu.io/api/edge/anime", timeout=6,
                         params={"filter[text]": name, "page[limit]": 1},
                         headers={"User-Agent": MOBILE_UA, "Accept": "application/vnd.api+json"})
        d = r.json().get("data") or []
        if d:
            u = ((d[0].get("attributes") or {}).get("posterImage") or {}).get("large") or ""
            if u.startswith("http"):
                return u
    except Exception:
        pass
    return ""


def _bgm_cover(name):

    try:
        r = requests.post("https://api.bgm.tv/v0/search/subject?page=1&limit=3", timeout=3,
                          json={"keyword": name, "filter": {"type": 2}},
                          headers={"User-Agent": MOBILE_UA, "Content-Type": "application/json"})
        items = r.json().get("data") or []
        if items:
            img = items[0].get("images") or {}
            u = img.get("large") or img.get("common") or ""
            if u.startswith("http"):
                return u
    except Exception:
        pass
    return ""


def _garden_poster(name):

    if not name:
        return ""
    key = str(name).strip()
    if key in _G_POSTER_CACHE:
        return _G_POSTER_CACHE[key]
    cands = [key]
    key = re.sub(r"\s*第?\s*\d{1,4}\s*[话話集期回卷]\s*$", "", key).strip() or key
    st = re.sub(r"\s*(?:第\s*\d+\s*[季部]|Season\s*\d+|S\d{1,2})\s*$", "", key).strip()
    if st and st != key:
        cands.append(st)
    pic = ""
    for cand in cands:
        for fn in (_al_cover, _kitsu_cover, _bgm_cover):
            pic = fn(cand)
            if pic:
                break
        if pic:
            break
    _G_POSTER_CACHE[key] = pic        
    return pic


def _garden_get(site, path, timeout=8):

    try:
        txt = http_get(site["session"], site["url"] + path, timeout=timeout,
                       headers={"Accept": "application/json"})
        if txt:
            return json.loads(txt)
    except Exception:
        pass
    return None


def _garden_vods(data, poster=""):

    vods = []
    if not data or not isinstance(data, dict):
        return vods
    for it in (data.get("resources") or []):
        fansub = ((it.get("fansub") or {}).get("name") or "")
        sz = (it.get("size") or 0) / 1073741824
        full = it.get("title") or ""
        clean = _garden_clean_title(full)
        remark = "%s | %s | %.1fGB" % (fansub or "压制组", it.get("type") or "动画", sz)
        pro = it.get("provider") or "dmhy"
        pid = it.get("providerId") or it.get("id")
        vods.append({"vod_id": "g:%s:%s" % (pro, pid),
                     "vod_name": clean or full[:24],
                     "vod_pic": poster, "vod_remarks": remark})
    return vods


def garden_search(site, key, pg):
    pg = int(pg or 1)
    data = _garden_get(site, f"/resources?search={quote(key)}&pageSize=30&page={pg}")

    poster = _garden_poster(key) if (data or {}).get("resources") else ""
    return _garden_vods(data or {}, poster)


def garden_category(site, tid, pg, extend):
    pg = int(pg or 1)
    cat = (extend or {}).get("cateId") or ""
    q = f"/resources?pageSize=30&page={pg}"
    if cat and cat != "all" and re.fullmatch(r"[\u4e00-\u9fff]{2,4}", str(cat)):
        q += "&type=" + quote(cat)
    data = _garden_get(site, q)
    vods = _garden_vods(data or {})

    if vods:
        names = [v["vod_name"] for v in vods]
        try:
            ex = ThreadPoolExecutor(max_workers=6)
            futs = {ex.submit(_garden_poster, n): n for n in dict.fromkeys(names)}
            try:
                done, _ = wait(list(futs), timeout=6)
            finally:
                ex.shutdown(wait=False)
            pics = {futs[f]: f.result() for f in done if f.done() and not f.cancelled()}
            for v in vods:
                v["vod_pic"] = pics.get(v["vod_name"]) or ""
        except Exception:
            pass
    return vods


def garden_detail(site, real_id):

    parts = str(real_id).split(":")
    if len(parts) < 3:
        return {}, "", ""
    data = _garden_get(site, f"/detail/{parts[1]}/{parts[2]}")
    if not data:
        return {}, "", ""
    res = data.get("resource") or {}
    title = res.get("title") or ""
    fansub = ((res.get("fansub") or {}).get("name") or "")
    sz = (res.get("size") or 0) / 1073741824
    content = "%s | %.1fGB\n%s" % (fansub or "压制组", sz, title)
    pans = _extract_pans(json.dumps(data, ensure_ascii=False))
    return pans, _garden_clean_title(title) or title, content



def _dmhy_parse(site, html, poster=""):

    vods = []
    if not html or BeautifulSoup is None:
        return vods
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.select("td.title > a[href*='/topics/view/']"):
        title = a.get_text(strip=True)
        href = a.get("href", "")
        if not title or not href:
            continue
        url = href if href.startswith("http") else site["url"] + href
        tr = a.find_parent("tr")
        tds = tr.find_all("td") if tr else []
        date = (tds[0].get_text(strip=True) or "")[:10] if tds else ""
        typ = (tds[1].get_text(strip=True) or "") if len(tds) > 1 else ""
        team = ""
        if tr:
            tg = tr.select_one("span.tag a")
            team = tg.get_text(strip=True) if tg else ""
        vods.append({"vod_id": url,
                     "vod_name": _garden_clean_title(title) or title[:24],
                     "vod_pic": poster,
                     "vod_remarks": "%s | %s | %s" % (team or "-", typ or "-", date)})
    return vods[:40]


def dmhy_search(site, key, pg):
    html = http_get(site["session"], f"{site['url']}/topics/list?keyword={quote(key)}&page={pg}", timeout=15)
    poster = _garden_poster(key) if html else ""    
    return _dmhy_parse(site, html, poster)


def dmhy_category(site, tid, pg, extend):
    cat = (extend or {}).get("cateId") or ""
    if cat and cat != "all":
        url = f"{site['url']}/topics/list/sort_id/{cat}/page/{pg}"
    else:
        url = f"{site['url']}/topics/list?page={pg}"
    html = http_get(site["session"], url, timeout=15)
    return _dmhy_parse(site, html)


def dmhy_detail(site, real_id):

    html = http_get(site["session"], real_id, timeout=15)
    if not html:
        return {}, "", ""
    title = ""
    if BeautifulSoup is not None:
        soup = BeautifulSoup(html, "html.parser")
        h = soup.select_one("h3") or soup.select_one("h1")
        title = h.get_text(strip=True) if h else ""
    pans = _extract_pans(html)
    return pans, _garden_clean_title(title) or title, title




def _mix_dmhy_site(site):

    sub = site.get("_dmhy_sub")
    if not sub:
        sub = {"id": site["id"], "type": "dmhy", "site": site.get("dmhy_site") or [],
               "session": site["session"]}
        _ensure_url(sub)
        site["_dmhy_sub"] = sub
    return sub


def gardenmix_search(site, key, pg):

    out = []
    def _dmhy():
        try:
            vs = dmhy_search(_mix_dmhy_site(site), key, pg)
            for v in vs or []:
                v["vod_id"] = "dmhy::" + str(v.get("vod_id", ""))
                v["vod_remarks"] = "动漫花园 " + (v.get("vod_remarks") or "")
            return vs or []
        except Exception:
            return []
    with ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(garden_search, site, key, pg)
        f2 = ex.submit(_dmhy)
        try:
            out += f1.result() or []
        except Exception:
            pass
        out += f2.result()
    return out


def gardenmix_category(site, tid, pg, extend):

    ext = dict(extend or {})
    cat = ext.get("cateId") or ""
    if cat.startswith("d:"):
        ext["cateId"] = cat[2:]
        vs = dmhy_category(_mix_dmhy_site(site), tid, pg, ext)
        for v in vs or []:
            v["vod_id"] = "dmhy::" + str(v.get("vod_id", ""))
            v["vod_remarks"] = "动漫花园 " + (v.get("vod_remarks") or "")
        return vs or []
    if cat.startswith("g:"):
        ext["cateId"] = cat[2:]
    return garden_category(site, tid, pg, ext)


# ----- 双星（star2.cn） -----
def shuangxing_search(site, key, pg):
    html = http_get(site["session"], f"{site['url']}/search/?keyword={quote(key)}&page={pg}")
    return _html_link_parse(site, html)


def shuangxing_category(site, tid, pg, extend):
    html = http_get(site["session"], f"{site['url']}/?page={pg}")
    return _html_link_parse(site, html)


def _html_link_parse(site, html):
    if BeautifulSoup is None:
        return []
    soup = BeautifulSoup(html, "html.parser")
    vods, seen = [], set()
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href.startswith(("javascript", "#", "mailto")):
            continue
        title = a.get_text(strip=True)
        if not title or len(title) < 4:
            img = a.find("img")
            title = (img.get("alt") or "") if img else ""
        if not title or len(title) < 4:
            continue
        full = _abs(site["url"], href)
        if full in seen or full.rstrip("/") == site["url"]:
            continue
        seen.add(full)
        img = a.find("img")
        vods.append({"vod_id": full, "vod_name": title[:80],
                     "vod_pic": (img.get("src") or img.get("data-src")) if img else "",
                     "vod_remarks": ""})
    return vods[:60]


# ----- Xiuno BBS 论坛站（通用论坛爬虫） -----
BBS_REPLY_TEXTS = ["感谢楼主分享！", "这个资源太棒了！", "已收藏，谢谢！",
                   "不错的资源，支持一下", "楼主辛苦了！", "内容很有用，感谢分享"]
ALERT_SEL = ("div.message > div > div.alert, div.message > div.alert, "
             "div.message > section > div.alert, div.message > h5 > div.alert")


def _bbs_headers(site):
    h = {"Referer": site["url"], "Accept-Language": "zh-CN,zh;q=0.9"}
    h.update(site.get("extra_headers") or {})
    return h


def bbs_category(site, tid, pg, extend):
    cat = (extend or {}).get("cateId") or site["cats"][0]["v"]
    html = http_get(site["session"], f"{site['url']}/forum-{cat}-{pg}.htm",
                    headers=_bbs_headers(site))
    return _bbs_parse(site, html)


def bbs_search(site, key, pg):
    if site.get("search_style") == "path":
        url = f"{site['url']}/search-{quote(key)}-{pg}.htm"
    else:
        url = f"{site['url']}/search.htm?keyword={quote(key)}&page={pg}"
    html = http_get(site["session"], url, headers=_bbs_headers(site))
    return _bbs_parse(site, html)


def _bbs_parse(site, html):
    if BeautifulSoup is None:
        return []
    soup = BeautifulSoup(html, "html.parser")
    vods = []
    for li in soup.select("ul.threadlist > li"):
        if (li.select_one("i") or {}).get("data-placement", "") == "top" if li.select_one("i") else False:
            continue
        a = li.select_one("div > div.subject > a, div > div.style3_subject > a")
        if not a:
            continue
        title = a.get_text(strip=True)
        if not title or "福利" in title:
            continue
        img = li.select_one("a > img")
        pic = img.get("src", "") if img else ""
        if pic and not pic.startswith("http"):
            pic = site["url"] + "/" + pic.lstrip("/")
        vods.append({"vod_id": _abs(site["url"], a.get("href", "")),
                     "vod_name": title, "vod_pic": pic, "vod_remarks": ""})
    return vods[:60]


def _bbs_unlock_and_fetch(site, page_url):

    html = http_get(site["session"], page_url, timeout=15, headers=_bbs_headers(site))
    if not site.get("extra_headers") or "<立即回复>" not in html:
        return html
    m = re.search(r"thread-(\d+)", page_url)
    if not m:
        return html
    import random
    body = {"doctype": "1", "return_html": "0", "quotepid": "",
            "message": random.choice(BBS_REPLY_TEXTS), "quick_reply_message": "4"}
    h = _bbs_headers(site)
    h["X-Requested-With"] = "XMLHttpRequest"
    try:
        site["session"].post(f"{site['url']}/post-create-{m.group(1)}-1.htm",
                             data=body, headers=h, timeout=15)
        html = http_get(site["session"], page_url, timeout=15, headers=_bbs_headers(site))
    except Exception:
        pass
    return html


def page_detail_pans(site, page_url):
    html = _bbs_unlock_and_fetch(site, page_url)
    text = html
    if BeautifulSoup is not None:
        soup = BeautifulSoup(html, "html.parser")
        alerts = soup.select(ALERT_SEL)
        if alerts:
            parts = []
            for al in alerts:
                for a in al.select("a[href]"):
                    href = a.get("href", "")
                    if "/s/" in href or "/t/" in href:
                        parts.append(href + " " + al.get_text(" ", strip=True))
                parts.append(al.get_text(" ", strip=True))
            text = "\n".join(parts) or html
    # 链接+提取码合并为 ?pwd=
    text = re.sub(r"(https?://[^\s\"'<>]+)[\s\S]{0,30}?提取码[\s:：]*([a-zA-Z0-9]{4})",
                  lambda mm: mm.group(1) + "?pwd=" + mm.group(2), text)
    return _extract_pans(text), html


# 聚合 Spider

class Spider(Spider):
    def getDependence(self):
        return []

    def init(self, extend=""):
        try:
            ext = json.loads(extend) if isinstance(extend, str) and extend else (extend or {})
        except Exception:
            ext = {}
        self.uc = UCDrive(ext.get("uc_cookie", "") or ext.get("cookie", ""))
        self.quark = QuarkDrive(ext.get("quark_cookie", "") or ext.get("cookie", ""))

        self.fj = FeijipanDrive()      
        self.lz = LanzouDrive()        
        self.yd = YidongDrive()        

        tokens = {x for x in str(ext.get("mode", "")).lower()
                  .replace("+", ",").replace("，", ",").replace(" ", ",").split(",") if x}
        self.mode_pans = set()
        if tokens & {"uc", "pan"}:
            self.mode_pans.add("UC")
        if tokens & {"quark", "pan"}:
            self.mode_pans.add("夸克")
        if tokens & {"fj", "feijipan", "小飞机"}:
            self.mode_pans.add("小飞机")
        if tokens & {"lz", "lanzou", "蓝奏"}:
            self.mode_pans.add("蓝奏")
        if tokens & {"yd", "139", "移动", "移动云盘"}:
            self.mode_pans.add("移动云盘")
        self.pan_only = bool(self.mode_pans)           
        self.fast_filter = str(ext.get("fast", "1")) == "1"  
        self.accel_on = True
        self.proxy = LocalStreamProxy.instance()
        self.proxy.thread = 96  
        self._play_cache = {}  
        self._warm = {}          
        self._slow_cache = {}  
        self._link_cache = {}  
        self.sites = {}
        for s in SITES:
            inst = dict(s)
            inst["session"] = make_session()
            ck = ext.get(f"{s['id']}cookie", "")
            if s["type"] == "bbs" and ck:
                inst["extra_headers"] = {"Cookie": ck}
            inst["url"] = s["site"][0]  
            self.sites[s["id"]] = inst

    def getName(self):
        if not self.mode_pans:
            return "网盘"
        return "+".join(sorted(self.mode_pans)) + "免登"

    # ---------- UC免登专站：有效性验证 ----------
    UC_SRC = ["木偶", "玩偶", "多多", "欧歌", "二小", "花卷", "虎斑", "快映", "卡卡"]
    SEARCH_TIMEOUT = 10  
    VERIFY_TIMEOUT = 12  

    @staticmethod
    def _site_dead(site):

        return time.time() < site.get("_dead_until", 0)

    @staticmethod
    def _mark_dead(site, secs=300):
        site["_dead_until"] = time.time() + secs

    def _uc_playable(self, url):

        ent = self._play_cache.get(url)
        if ent and time.time() - ent[1] < (ent[2] if len(ent) > 2 else 6 * 3600):
            return ent[0]
        ok = False
        try:
            items = self.uc.list_videos(url, limit=1)
            if items:
                it = items[0]
                dl = self.uc.download_url_anon(it["pwd_id"], it["fid"], it["share_fid_token"])
                if dl:
                    ok = self.uc.stream_alive(dl)
        except Exception:
            ok = False
        self._play_cache[url] = (ok, time.time(), 6 * 3600 if ok else 600)
        return ok

    def _quark_playable(self, url):

        ent = self._play_cache.get(url)
        if ent and time.time() - ent[1] < (ent[2] if len(ent) > 2 else 6 * 3600):
            return ent[0]
        ok = False
        try:
            items = self.quark.list_videos(url, limit=1)
            if items:
                it = items[0]
                dl = self.quark.download_url_anon(it["pwd_id"], it["fid"], it["share_fid_token"])

                ok = bool(dl)
        except Exception:
            ok = False
        self._play_cache[url] = (ok, time.time(), 6 * 3600 if ok else 600)
        return ok

    def _fj_playable(self, url):

        ent = self._play_cache.get(url)
        if ent and time.time() - ent[1] < (ent[2] if len(ent) > 2 else 6 * 3600):
            return ent[0]
        ok = False
        try:
            items = self.fj.list_videos(url, limit=1, timeout=8)
            if items:
                it = items[0]
                rst = self.fj.play(it["fid"], it["link_id"], timeout=8)
                ok = bool(rst.get("url"))
        except Exception:
            ok = False
        self._play_cache[url] = (ok, time.time(), 6 * 3600 if ok else 600)
        return ok

    def _lz_playable(self, url):

        ent = self._play_cache.get(url)
        if ent and time.time() - ent[1] < (ent[2] if len(ent) > 2 else 6 * 3600):
            return ent[0]
        ok = False
        try:
            items = self.lz.list_videos(url, limit=1, timeout=8)
            if items:
                it = items[0]
                rst = self.lz.play(it["fid"], it["host"], timeout=8)
                ok = bool(rst.get("url"))
        except Exception:
            ok = False
        self._play_cache[url] = (ok, time.time(), 6 * 3600 if ok else 600)
        return ok

    def _yd_playable(self, url):

        ent = self._play_cache.get(url)
        if ent and time.time() - ent[1] < (ent[2] if len(ent) > 2 else 6 * 3600):
            return ent[0]
        ok = False
        try:
            items = self.yd.list_videos(url, limit=1, timeout=8)
            if items:
                it = items[0]
                rst = self.yd.play(it["fid"], it["link_id"], timeout=8)
                ok = bool(rst.get("url"))
        except Exception:
            ok = False
        self._play_cache[url] = (ok, time.time(), 6 * 3600 if ok else 600)
        return ok

    def _playable(self, url, kind):

        if kind == "夸克":
            return self._quark_playable(url)
        if kind == "小飞机":
            return self._fj_playable(url)
        if kind == "蓝奏":
            return self._lz_playable(url)
        if kind == "移动云盘":
            return self._yd_playable(url)
        return self._uc_playable(url)

    def _vod_pan_links(self, site, real_id):

        ent = self._link_cache.get(real_id)
        if ent and time.time() - ent[1] < 1800:
            return ent[0]
        try:
            t = site["type"]
            if t in ("pansou", "dapanso", "psou", "yunso", "mipan", "qupan", "jike"):

                links = {"UC": [], "夸克": [], "小飞机": [], "蓝奏": [], "移动云盘": []}
                for kind, rx in PAN_RES:
                    if kind in ("UC", "夸克", "小飞机", "蓝奏", "移动云盘") and rx.search(real_id):
                        links[kind].append(real_id)
            elif t == "kkpan":
                pans, _ = kkpan_detail(site, real_id)
                links = {"UC": pans.get("UC") or [], "夸克": pans.get("夸克") or []}
            elif t in ("webshare", "wogg"):
                pans, _ = maccms_detail_pans(site, real_id)
                links = {"UC": pans.get("UC") or [], "夸克": pans.get("夸克") or [],
                         "小飞机": pans.get("小飞机") or [], "蓝奏": pans.get("蓝奏") or [],
                         "移动云盘": pans.get("移动云盘") or []}
            elif t == "aipan":
                pans, _ = aipan_detail(site, real_id)
                links = {"UC": pans.get("UC") or [], "夸克": pans.get("夸克") or [],
                         "小飞机": pans.get("小飞机") or [], "蓝奏": pans.get("蓝奏") or [],
                         "移动云盘": pans.get("移动云盘") or []}
            else:
                pans, _ = page_detail_pans(site, real_id)
                links = {"UC": pans.get("UC") or [], "夸克": pans.get("夸克") or [],
                         "小飞机": pans.get("小飞机") or [], "蓝奏": pans.get("蓝奏") or [],
                         "移动云盘": pans.get("移动云盘") or []}
        except Exception:
            links = {"UC": [], "夸克": [], "小飞机": [], "蓝奏": [], "移动云盘": []}
        self._link_cache[real_id] = (links, time.time())
        return links

    def _verify_pan(self, site, vods, check_play=True, kinds=("UC",)):

        def work(v):
            all_links = self._vod_pan_links(site, v["vod_id"])
            links = []
            for k in kinds:
                links += all_links.get(k) or []
            if not links:
                return False
            if not check_play:
                return True

            for k in kinds:
                for u in (all_links.get(k) or [])[:1]:
                    if self._playable(u, k):
                        return True
            return False
        with ThreadPoolExecutor(max_workers=16) as ex:
            keep = list(ex.map(work, vods))
        return [v for v, k in zip(vods, keep) if k]

    def _verify_uc(self, site, vods, check_play=True):

        return self._verify_pan(site, vods, check_play=check_play, kinds=("UC",))

    def _verify_mixed(self, vods, check_play=True, timeout=VERIFY_TIMEOUT, workers=16, enough=0):

        out = []

        kinds = tuple(sorted(self.mode_pans)) if self.mode_pans else (
            "UC", "夸克", "小飞机", "蓝奏", "移动云盘")

        timeout = timeout * max(1, len(kinds))
        def work(v):
            return self._verify_one(v, kinds, check_play)
        ex = ThreadPoolExecutor(max_workers=workers)
        try:
            futs = [ex.submit(work, v) for v in vods]
            for f in as_completed(futs, timeout=timeout):
                try:
                    r = f.result()
                    if r is not None:
                        out.append(r)
                except Exception:
                    pass
                if enough and len(out) >= enough:      
                    break
            for f in futs:                              
                f.cancel()
        except Exception:
            pass  
        finally:
            ex.shutdown(wait=False)
        return out

    def _verify_one(self, v, kinds, check_play=True):

        site = self.sites.get(v.get("_sid0", ""))
        if not site:
            return None
        try:
            all_links = self._vod_pan_links(site, v["vod_id"])
            links = []
            for k in kinds:
                links += all_links.get(k) or []
            if not links:
                return None
            if not check_play:
                return v
            for k in kinds:
                for u in (all_links.get(k) or [])[:2]:
                    if self._playable(u, k):
                        return v
            return None
        except Exception:
            return None

    def isVideoFormat(self, url):
        return url.lower().endswith(VIDEO_EXT)

    def manualVideoCheck(self):
        return False

    def localProxy(self, params):
        return []


    UC_CLASSES = [{"type_id": "UC首页", "type_name": "推荐"},
                  {"type_id": "1", "type_name": "电影"}, {"type_id": "2", "type_name": "剧集"},
                  {"type_id": "3", "type_name": "综艺"}, {"type_id": "4", "type_name": "动漫"},
                  {"type_id": "5", "type_name": "纪录片"}, {"type_id": "26", "type_name": "短剧"}]

    WOGG_CAT_MAP = {"1": "1", "2": "2", "3": "3",
                    "4": "4", "5": "5", "26": "26"}

    def _maccms_filter_rows(self, site=None):
        f = FILTERS_WOGG if (site and site["type"] == "wogg") else FILTERS_WEBSHARE
        return [{"key": "cateId", "name": "分类", "value": f["cateId"]},
                {"key": "by", "name": "排序", "value": f["by"]},
                {"key": "class", "name": "类型", "value": f["class"]},
                {"key": "area", "name": "地区", "value": f["area"]},
                {"key": "year", "name": "年份", "value": f["year"]}]

    def homeContent(self, filter):
        if self.pan_only:
            res = {"class": self.UC_CLASSES}
            if filter:
                rows = [r for r in self._maccms_filter_rows() if r["key"] != "cateId"]
                res["filters"] = {c["type_id"]: rows for c in self.UC_CLASSES if c["type_id"] != "UC首页"}
            return res
        classes = []
        for s in SITES:
            classes.append({"type_id": s["id"], "type_name": s["name"]})
        res = {"class": classes}
        if filter:
            filters = {}
            for s in SITES:
                if s["type"] in ("webshare", "wogg"):
                    rows = self._maccms_filter_rows(s)
                    rows.append({"key": "uc", "name": "资源",
                                 "value": [{"n": "全部", "v": "0"}, {"n": "仅UC免登", "v": "1"}]})
                    rows.append({"key": "quark", "name": "夸克",
                                 "value": [{"n": "不限", "v": "0"}, {"n": "仅夸克免登", "v": "1"}]})
                    filters[s["id"]] = rows
                elif s["type"] == "bbs" and s.get("cats"):
                    filters[s["id"]] = [{"key": "cateId", "name": "分类", "value": s["cats"]}]
                elif s["type"] in ("garden", "dmhy", "gardenmix") and s.get("cats"):
                    filters[s["id"]] = [{"key": "cateId", "name": "分类", "value": s["cats"]}]
                elif s["type"] == "zhinan":
                    filters[s["id"]] = [{"key": "cateId", "name": "分类", "value": ZHINAN_CATS}]
            res["filters"] = filters
        return res

    def homeVideoContent(self):
        return {"list": []}


    def _uc_fetch_site(self, site, tid, pg, extend):

        if self._site_dead(site):
            return site, []
        _ensure_url(site)
        if self._site_dead(site):
            return site, []
        try:
            t = site["type"]
            if t in ("webshare", "wogg"):
                ext = dict(extend or {})
                if str(tid) in self.WOGG_CAT_MAP:
                    ext["cateId"] = self.WOGG_CAT_MAP[str(tid)] if t == "wogg" else str(tid)
                else:
                    ext.pop("cateId", None)
                vods = maccms_category(site, tid, pg, ext)
            elif t == "kkpan":
                vods = kkpan_category(site, tid, pg, extend or {})
            else:
                return site, []
        except Exception:
            self._mark_dead(site)
            vods = []
        return site, vods[:12]

    def categoryContent(self, tid, pg, filter, extend):
        if self.pan_only:
            pool = [self.sites[i] for i in self.UC_SRC if i in self.sites]

            ex = ThreadPoolExecutor(max_workers=max(1, len(pool)))
            futs = [ex.submit(self._uc_fetch_site, s, tid, pg, {} if tid == "UC首页" else extend)
                    for s in pool]
            buckets, vods = [], []
            try:
                done, _ = wait(futs, timeout=self.SEARCH_TIMEOUT)
                for f in done:
                    try:
                        site, vs = f.result()
                        for v in vs:
                            v["_sid0"] = site["id"]
                        if vs:
                            buckets.append(vs)
                    except Exception:
                        pass
            finally:
                ex.shutdown(wait=False)
            if tid == "UC首页":
                while buckets:
                    rest = []
                    for b in buckets:
                        vods.append(b.pop(0))
                        if b:
                            rest.append(b)
                    buckets = rest
            else:
                for b in buckets:
                    vods.extend(b)
            if not vods:
                return {"list": [], "page": int(pg or 1), "pagecount": 1, "limit": 90, "total": 0}

            vt = min(20, max(self.VERIFY_TIMEOUT, len(vods) // 6))
            ok_vods = self._verify_mixed(vods, check_play=True, timeout=vt, workers=32)
            for v in ok_vods:
                sid = v.pop("_sid0", "")
                v["vod_id"] = f"{sid}@{v['vod_id']}"
                self._tag_title(v)
                v["vod_remarks"] = f"{sid} | {v.get('vod_remarks', '')}".strip(" |")
            return {"list": ok_vods, "page": int(pg or 1), "pagecount": 999, "limit": 90, "total": 999999}
        site = self.sites.get(tid)
        if not site:
            return {"list": []}
        _ensure_url(site)
        try:
            t = site["type"]
            if t in ("webshare", "wogg"):
                vods = maccms_category(site, tid, pg, extend or {})
            elif t == "kkpan":
                vods = kkpan_category(site, tid, pg, extend or {})
            elif t == "jike":
                vods = jike_category(site, tid, pg, extend or {})
            elif t == "aipan":
                vods = aipan_category(site, tid, pg, extend or {})
            elif t == "zhinan":
                vods = zhinan_category(site, tid, pg, extend or {})
            elif t == "shuangxing":
                vods = shuangxing_category(site, tid, pg, extend or {})
            elif t == "garden":
                vods = garden_category(site, tid, pg, extend or {})
            elif t == "dmhy":
                vods = dmhy_category(site, tid, pg, extend or {})
            elif t == "gardenmix":
                vods = gardenmix_category(site, tid, pg, extend or {})
            elif t == "bbs":
                vods = bbs_category(site, tid, pg, extend or {})
            elif t == "pomo":
                vods = pomo_category(site, tid, pg, extend or {})
            else:
                vods = []
        except Exception:
            vods = []

        ext = extend or {}
        if site["type"] in ("webshare", "wogg", "kkpan") and vods:
            if str(ext.get("uc")) == "1":
                vods = self._verify_pan(site, vods, check_play=not self.fast_filter, kinds=("UC",))
            if str(ext.get("quark")) == "1":
                vods = self._verify_pan(site, vods, check_play=not self.fast_filter, kinds=("夸克",))
        for v in vods:
            v["vod_id"] = f"{site['id']}@{v['vod_id']}"
            self._tag_title(v)
        return {"list": vods, "page": pg, "pagecount": 999, "limit": 90, "total": 999999}


    def _site_search(self, site, key, pg):

        t = site["type"]
        if t in ("webshare", "wogg"):
            return maccms_search(site, key, pg)
        if t == "kkpan":
            return kkpan_search(site, key, pg)
        if t == "jike":
            return jike_search(site, key, pg)
        if t == "aipan":
            return aipan_search(site, key, pg)
        if t == "qupan":
            return qupan_search(site, key, pg)
        if t == "pansou":
            return pansou_search(site, key, pg)
        if t == "dapanso":
            return dapanso_search(site, key, pg)
        if t == "psou":
            return psou_search(site, key, pg)
        if t == "yunso":
            return yunso_search(site, key, pg)
        if t == "mipan":
            return mipan_search(site, key, pg)
        if t == "zhinan":
            return zhinan_search(site, key, pg)
        if t == "shuangxing":
            return shuangxing_search(site, key, pg)
        if t == "gardenmix":
            return gardenmix_search(site, key, pg)
        if t == "garden":
            return garden_search(site, key, pg)
        if t == "dmhy":
            return dmhy_search(site, key, pg)
        if t == "bbs":
            return bbs_search(site, key, pg)
        if t == "pomo":
            return pomo_search(site, key, pg)
        return []

    @staticmethod
    def _tag_title(v):

        u = v.get("vod_id", "")
        t = (v.get("vod_name") or "").strip()
        if not t or t.startswith("http") or "_t=" in u:
            return
        if not any(rx.search(u) for _, rx in PAN_RES):
            return
        v["vod_id"] = u + ("&" if "?" in u else "?") + "_t=" + quote(t, safe="")

    def searchContent(self, key, quick, pg="1"):
        if self.pan_only:

            kinds = tuple(sorted(self.mode_pans)) if self.mode_pans else (
                "UC", "夸克", "小飞机", "蓝奏", "移动云盘")
            warm_key = (str(key), str(pg))
            pre = self._warm.pop(warm_key, [])

            deadline = time.time() + (3 if pre else 20)
            cand_q = _queue.Queue()
            stop = threading.Event()
            ok, ok_lock = [], threading.Lock()

            def fetch(site):
                if stop.is_set() or self._site_dead(site):
                    return
                _ensure_url(site)
                if stop.is_set():
                    return
                try:
                    vods = self._site_search(site, key, pg)
                except Exception:
                    self._mark_dead(site)
                    return
                for v in vods[:12]:
                    v["_sid0"] = site["id"]
                    cand_q.put(v)

            def verify():
                while not stop.is_set():
                    try:
                        v = cand_q.get(timeout=0.3)
                    except _queue.Empty:
                        continue
                    try:
                        r = self._verify_one(v, kinds, check_play=True)
                    except Exception:
                        r = None
                    if r is not None:
                        with ok_lock:
                            ok.append(r)

            def _post(v):

                sid = v.pop("_sid0", "")
                v["vod_id"] = f"{sid}@{v['vod_id']}"
                self._tag_title(v)
                v["vod_remarks"] = f"{sid} | {v.get('vod_remarks', '')}".strip(" |")
                return v

            sex = ThreadPoolExecutor(max_workers=max(1, len(self.sites)))
            vex = ThreadPoolExecutor(max_workers=32)
            futs = [sex.submit(fetch, s) for s in self.sites.values()]
            vfuts = [vex.submit(verify) for _ in range(32)]
            while time.time() < deadline:
                if all(f.done() for f in futs) and cand_q.empty():
                    break                       
                time.sleep(0.2)
            finished = all(f.done() for f in futs) and cand_q.empty()
            stop.set()
            sex.shutdown(wait=False)
            vex.shutdown(wait=False)
            res = pre + [_post(v) for v in ok]

            if not finished:
                snap = len(ok)
                def _harvest():
                    for f in futs:
                        try:
                            f.result()
                        except Exception:
                            pass
                    rest = []
                    while True:                 
                        try:
                            rest.append(cand_q.get(timeout=0.5))
                        except _queue.Empty:
                            break
                    time.sleep(0.5)             
                    extra = ok[snap:]
                    if rest:
                        with ThreadPoolExecutor(max_workers=16) as ex2:
                            f2 = [ex2.submit(self._verify_one, v, kinds, True) for v in rest]
                            for f in as_completed(f2):
                                try:
                                    r = f.result()
                                    if r is not None:
                                        extra.append(r)
                                except Exception:
                                    pass
                    extra = [_post(v) for v in extra]
                    if extra:
                        self._warm[warm_key] = extra
                threading.Thread(target=_harvest, daemon=True).start()
            return {"list": res}
        def do(site):
            if self._site_dead(site):
                return []
            _ensure_url(site)
            try:
                vods = self._site_search(site, key, pg)
                for v in vods:
                    v["vod_id"] = f"{site['id']}@{v['vod_id']}"
                    self._tag_title(v)
                    v["vod_remarks"] = f"{site['id']} | {v.get('vod_remarks', '')}".strip(" |")
                return vods
            except Exception:
                self._mark_dead(site)
                return []
        return {"list": self._run_parallel(list(self.sites.values()), do, self.SEARCH_TIMEOUT)}

    @staticmethod
    def _run_parallel(items, fn, timeout):

        merged = []
        ex = ThreadPoolExecutor(max_workers=max(1, len(items)))
        try:
            futs = [ex.submit(fn, it) for it in items]
            done, _ = wait(futs, timeout=timeout)
            for f in done:
                try:
                    merged.extend(f.result())
                except Exception:
                    pass
        finally:
            ex.shutdown(wait=False)
        return merged

    def _pushed_folder_name(self, kind, link):

        try:
            drive = self.quark if kind == "夸克" else self.uc
            match = drive.SHARE_RE.search(link or "")
            if not match:
                return ""
            pwd_id, passcode = match.group(1), match.group(2) or ""
            stoken = drive._get_stoken(pwd_id, passcode)
            if not stoken:
                return ""
            pr = "ucpro" if kind == "夸克" else "UCBrowser"
            url = (f"{drive.PC_API}/share/sharepage/detail?pr={pr}&fr=pc"
                   f"&pwd_id={pwd_id}&stoken={quote(stoken)}&pdir_fid=0"
                   "&force=0&_page=1&_size=50&_sort=file_type:asc,file_name:asc")
            if kind == "夸克":
                response = drive.session.get(url, headers=drive._headers(), timeout=10)
            else:
                response = requests.get(url, headers=drive._headers_common(), timeout=10)
            items = ((response.json().get("data") or {}).get("list") or [])
            for item in items:
                if item.get("dir") and item.get("file_name"):
                    return item["file_name"].strip()
        except Exception:
            pass
        return ""

    # ---------- 详情：通用网盘链接提取 + UC 展开 ----------
    def detailContent(self, array):
        if not array:
            return {"list": []}
        vod_id = array[0]
        if "@" not in vod_id:

            pans = {}
            for name, rx in PAN_RES:
                if rx.search(vod_id):
                    pans[name] = [vod_id]
            if not pans:

                return {"list": [{"vod_id": vod_id, "vod_name": vod_id, "vod_pic": "",
                                  "vod_play_from": "直连$$$嗅探$$$解析",
                                  "vod_play_url": f"播放${vod_id}$$$播放${vod_id}$$$播放${vod_id}"}]}
            title = ""
            for kind in ("夸克", "UC"):
                if pans.get(kind):
                    title = self._pushed_folder_name(kind, pans[kind][0])
                    if title:
                        break
            return {"list": [self._build_vod(vod_id, title or vod_id, "", "", pans)]}
        sid, real_id = vod_id.split("@", 1)

        mtag = re.search(r"[?&]_t=([^&]*)$", real_id)
        tagged = unquote(mtag.group(1)) if mtag else ""
        if mtag:
            real_id = real_id[:mtag.start()]
        site = self.sites.get(sid)
        if not site:
            return {"list": []}
        _ensure_url(site)
        try:
            t = site["type"]
            if t in ("webshare", "wogg"):
                pans, raw_html = maccms_detail_pans(site, real_id)
                soup = BeautifulSoup(raw_html, "html.parser") if BeautifulSoup else None
                title = (soup.select_one("h1") or soup.select_one("title")).get_text(strip=True) if soup else ""
                pic = ""
                content = ""
                if soup:
                    img = soup.select_one(".module-item-pic img") or soup.select_one(".video-cover img")
                    if img:
                        pic = img.get("data-src") or img.get("src", "")
                    info = soup.select_one(".module-info-introduction-content") or soup.select_one(".vod_content")
                    content = info.get_text(strip=True) if info else ""
            elif t == "kkpan":
                pans, content = kkpan_detail(site, real_id)
                title, pic = content, ""
            elif t == "aipan":
                pans, content = aipan_detail(site, real_id)
                title, pic = "", ""
            elif t == "gardenmix":
                if real_id.startswith("dmhy::"):
                    pans, title, content = dmhy_detail(_mix_dmhy_site(site), real_id[6:])
                else:
                    pans, title, content = garden_detail(site, real_id)
                pic = _garden_poster(title) if title else ""
            elif t == "dmhy":
                pans, title, content = dmhy_detail(site, real_id)
                pic = _garden_poster(title) if title else ""
            elif t in ("jike", "qupan", "mipan", "pansou", "dapanso", "psou", "yunso"):
                pans = {}
                for name, rx in PAN_RES:
                    if rx.search(real_id):
                        pans[name] = [real_id]

                title, pic, content = tagged or _LINK_TITLES.get(real_id, ""), "", ""
            elif t == "pomo":
                pans, title, pic, content = pomo_detail(site, real_id)
            else:  # bbs / zhinan / shuangxing：详情页通用正则
                pans, raw_html = page_detail_pans(site, real_id)
                title, pic, content = "", "", ""
                if BeautifulSoup is not None:
                    soup = BeautifulSoup(raw_html, "html.parser")
                    h = soup.select_one("h4") or soup.select_one("h1") or soup.select_one("title")
                    title = h.get_text(strip=True) if h else ""
                    if "权限不足" in raw_html or "立即登录" in raw_html:
                        content = f"该站点需要登录账号，请在 ext 中配置 {sid}cookie"
            if not pans:
                return {"list": [{"vod_id": vod_id, "vod_name": title or sid,
                                  "vod_play_from": "提示",
                                  "vod_play_url": "未找到网盘链接$none"}]}
            return {"list": [self._build_vod(vod_id, title, pic, content, pans)]}
        except Exception:
            return {"list": []}

    # ---------- 选集显示名：跟随剧名 + 集数 + 清晰度 + 文件大小 ----------
    @staticmethod
    def _fmt_size(sz):
        try:
            sz = int(sz or 0)
        except Exception:
            sz = 0
        if sz >= 1073741824:
            return f"{sz / 1073741824:.1f}G"
        if sz > 0:
            return f"{sz / 1048576:.0f}M"
        return ""

    _EP_NUM_RES = [
        re.compile(r"[Ss]\d{1,2}[Ee](\d{1,3})"),      
        re.compile(r"\b[Ee][Pp]?(\d{1,3})\b"),        
        re.compile(r"第\s*(\d{1,3})\s*[集期话回]"),     
        re.compile(r"^(\d{1,3})[ ._\-]"),             
        re.compile(r"\[(\d{1,3})\]"),                 
    ]

    def _ep_suffix(self, fname, size=0, name=""):

        base = re.sub(r"\.[a-zA-Z0-9]{2,4}$", "", fname or "").strip() or ""
        mq = re.search(r"4320p|2160p|1080p|720p|[48][Kk]", base)
        q = ""
        if mq:
            q = {"2160P": "4K", "4320P": "8K"}.get(mq.group(0).upper(), mq.group(0))
        parts = []
        if q and q not in (name or ""):
            parts.append(q)
        sz = self._fmt_size(size)
        if sz:
            parts.append(sz)
        me = re.search(r"\.([a-zA-Z0-9]{2,4})$", (fname or "").strip())
        if me:
            parts.append(me.group(1).upper())    
        return "·".join(parts)                   

    def _ep_display(self, title, fname, idx, size=0, num=None):

        if re.search(r"\.iso$", (fname or "").strip(), re.I):
            iso_base = re.sub(r"\.[a-zA-Z0-9]{2,4}$", "", fname or "").strip()
            iso_num = None
            if re.fullmatch(r"\d{1,3}", iso_base):
                iso_num = int(iso_base)
            else:
                for rx in self._EP_NUM_RES:
                    match = rx.search(iso_base)
                    if match:
                        iso_num = int(match.group(1))
                        break
            if iso_num is not None:
                num = iso_num
        base = re.sub(r"\.[a-zA-Z0-9]{2,4}$", "", fname or "").strip() or (fname or "")
        if (title or "").startswith("http"):
            title = ""
        if num is None:
            for rx in self._EP_NUM_RES:
                m = rx.search(base)
                if m:
                    num = int(m.group(1))
                    break
        if num is not None:
            name = f"第{num:02d}集"          
        elif re.search(r"[\u4e00-\u9fff]", base) and len(base) <= 24:
            name = base
        elif title:
            name = title if idx == 1 else f"{title} {idx:02d}"
        else:
            name = base[:20]
        name += self._ep_suffix(fname, size, name)
        return name.replace("$", " ").replace("#", " ").strip()

    def _ep_num(self, fname, idx):

        base = re.sub(r"\.[a-zA-Z0-9]{2,4}$", "", fname or "").strip() or ""
        for rx in self._EP_NUM_RES:
            m = rx.search(base)
            if m:
                return int(m.group(1))
        return idx

    def _build_vod(self, vod_id, title, pic, content, pans):
        uc_lines, quark_lines = [], []
        uc_ref = []          
        first_fnames = []    
        for link in pans.get("UC", []):
            try:
                items = self.uc.list_videos(link, limit=500)
            except Exception:
                items = []
            if items:
                if not first_fnames:
                    first_fnames = [it["file_name"] for it in items[:5]]
                eps = [f"{self._ep_display(title, it['file_name'], i + 1, it.get('size'))}$"
                       f"{it['file_name']}__{it['fid']}+{it['pwd_id']}+{it['share_fid_token']}"
                       for i, it in enumerate(items)]
                uc_lines.append((len(eps), "#".join(eps)))
                nums = [self._ep_num(it["file_name"], i + 1) for i, it in enumerate(items)]
                if len(nums) > len(uc_ref):
                    uc_ref = nums

        for link in pans.get("夸克", []):
            try:
                items = self.quark.list_videos(link, limit=500)
            except Exception:
                items = []
            if items:
                if not first_fnames:
                    first_fnames = [it["file_name"] for it in items[:5]]
                eps = []
                for i, it in enumerate(items):
                    num = uc_ref[i] if i < len(uc_ref) else self._ep_num(it["file_name"], i + 1)
                    lb = self._ep_display(title, it["file_name"], i + 1, it.get("size"), num=num)
                    eps.append(f"{lb}$Q~{it['file_name']}__{it['fid']}+{it['pwd_id']}"
                               f"+{it['share_fid_token']}")
                quark_lines.append((len(eps), "#".join(eps)))

        fj_lines, lz_lines, yd_lines = [], [], []

        def _retry(fn, n=2):

            for i in range(n + 1):
                try:
                    r = fn()
                    if r:
                        return r
                except Exception:
                    pass
                if i < n:
                    time.sleep(0.8)
            return []

        def _expand_fj(link):
            return _retry(lambda: self.fj.list_videos(link, limit=200))

        def _expand_lz(link):
            return _retry(lambda: self.lz.list_videos(link, limit=200))

        def _expand_yd(link):
            return _retry(lambda: self.yd.list_videos(link, limit=200, depth=4))

        jobs = []
        for link in pans.get("小飞机", []):
            jobs.append(("FJ", link))
        for link in pans.get("蓝奏", []):
            jobs.append(("LZ", link))
        for link in pans.get("移动云盘", []):
            jobs.append(("YD", link))
        if jobs:

            results = []
            for kind, link in jobs:
                if kind == "FJ":
                    results.append(_expand_fj(link))
                elif kind == "LZ":
                    results.append(_expand_lz(link))
                else:
                    results.append(_expand_yd(link))
            for (kind, _link), items in zip(jobs, results):
                if not items:
                    continue
                if not first_fnames:
                    first_fnames = [it["file_name"] for it in items[:5]]
                if kind == "FJ":
                    eps = [f"{self._ep_display(title, it['file_name'], i + 1, it.get('size'))}$"
                           f"F~{it['file_name']}__{it['fid']}+{it['link_id']}"
                           for i, it in enumerate(items)]
                    fj_lines.append((len(eps), "#".join(eps)))
                elif kind == "LZ":
                    eps = [f"{self._ep_display(title, it['file_name'], i + 1, it.get('size'))}$"
                           f"L~{it['file_name']}__{it['fid']}+{it['host']}"
                           for i, it in enumerate(items)]
                    lz_lines.append((len(eps), "#".join(eps)))
                else:
                    eps = [f"{self._ep_display(title, it['file_name'], i + 1, it.get('size'))}$"
                           f"Y~{it['file_name']}__{it['fid']}+{it['link_id']}"
                           for i, it in enumerate(items)]
                    yd_lines.append((len(eps), "#".join(eps)))
        play_from, play_url = [], []

        for i, (cnt, urls) in enumerate(sorted(uc_lines, key=lambda x: -x[0])):
            play_from.append(f"UC无限{cnt}集#{i + 1}")
            play_url.append(urls)
        for i, (cnt, urls) in enumerate(sorted(quark_lines, key=lambda x: -x[0])):
            play_from.append(f"夸克无限{cnt}集#{i + 1}")
            play_url.append(urls)
        for i, (cnt, urls) in enumerate(sorted(fj_lines, key=lambda x: -x[0])):
            play_from.append(f"小飞机{cnt}集#{i + 1}")
            play_url.append(urls)
        for i, (cnt, urls) in enumerate(sorted(lz_lines, key=lambda x: -x[0])):
            play_from.append(f"蓝奏云{cnt}集#{i + 1}")
            play_url.append(urls)
        for i, (cnt, urls) in enumerate(sorted(yd_lines, key=lambda x: -x[0])):
            play_from.append(f"移动云盘{cnt}集#{i + 1}")
            play_url.append(urls)

        if not play_from:
            play_from, play_url = ["提示"], ["UC/夸克分享已失效（或仅有百度等需登录网盘），请返回换一条$none"]
        if not title or title.startswith("http"):

            title = _best_show_name(first_fnames) or title or "网盘资源"
        return {"vod_id": vod_id, "vod_name": title, "vod_pic": pic, "vod_content": content,
                "vod_play_from": "$$$".join(play_from), "vod_play_url": "$$$".join(play_url)}

    # ---------- 播放：夸克（直链 + 单连接限速加速） ----------
    def _slow_link(self, url, headers, probe=98304, budget=0.35):

        ent = self._slow_cache.get(url)
        if ent and time.time() - ent[1] < 1800:
            return ent[0]
        slow = True   
        try:
            h = dict(headers)
            h["Range"] = "bytes=0-%d" % (probe - 1)
            t0 = time.time()
            r = requests.get(url, headers=h, stream=True, timeout=(6, 10))
            if r.status_code not in (200, 206):

                try:
                    r.close()
                except Exception:
                    pass
            else:
                got = 0
                for c in r.iter_content(32768):
                    if not c:
                        continue
                    got += len(c)
                    if got >= probe:
                        break
                try:
                    r.close()
                except Exception:
                    pass
                slow = got > 0 and (time.time() - t0) > budget
        except Exception:
            pass
        self._slow_cache[url] = (slow, time.time())
        return slow

    def _proxy_alive(self, sid, timeout=5):

        if time.time() - getattr(self, "_proxy_ok_at", 0) < 300:
            return True
        try:
            url = "%s/probe/%s" % (self.proxy.base_url(), sid)
            s = requests.Session()
            s.trust_env = False          
            r = s.get(url, timeout=timeout, stream=True)
            ok = r.status_code == 200
            try:
                r.close()
            except Exception:
                pass
            if ok:
                self._proxy_ok_at = time.time()
            return ok
        except Exception:
            return False

    def _quark_fresh_link(self, pwd_id, fid, fid_token=None):

        info = self.quark.download_info(pwd_id, fid, fid_token) if fid_token else {}
        if not info:
            try:
                for it in self.quark.list_videos("https://pan.quark.cn/s/%s" % pwd_id, limit=300):
                    if it.get("fid") == fid:
                        info = self.quark.download_info(pwd_id, fid, it["share_fid_token"])
                        break
            except Exception:
                pass
        dl = (info or {}).get("url") or ""
        if not dl:
            return "", {}, 0
        h = {"User-Agent": PC_UA, "Accept-Encoding": "identity",
             "Referer": "https://pan.quark.cn"}
        if self.quark.cookie:
            ck = self.quark.cookie_header()
            if ck:
                h["Cookie"] = ck
        return dl, h, int((info or {}).get("size") or 0)

    def _quark_play(self, pwd_id, fid, fid_token):

        dl, headers, size = self._quark_fresh_link(pwd_id, fid, fid_token)
        if not dl:
            return {"parse": 0, "msg": "夸克直链获取失败，请重试或换集"}
        direct = {"parse": 0, "url": dl, "header": headers}
        if not self.accel_on:
            return direct
        try:

            if self.quark.cookie and not self._slow_link(dl, headers):
                return direct              
            refresh = lambda: self._quark_fresh_link(pwd_id, fid)[:2]
            sid = self.proxy.register(dl, headers, size, refresh=refresh)
            if not sid:
                return direct
            if not self._proxy_alive(sid):
                return direct
            return {"parse": 0, "url": "%s/s/%s" % (self.proxy.base_url(), sid),
                    "header": {"User-Agent": PC_UA}}
        except Exception:
            return direct

    def _yd_relay_play(self, rst, fid, link_id):

        try:
            u = (rst or {}).get("url") or ""
            if not u or ".m3u8" not in u:
                return rst
            if not getattr(self, "accel_on", True):
                return rst
            hd = dict((rst or {}).get("header") or {})
            try:
                txt = self.proxy._hls_get(u, hd, 15)
            except Exception:
                return rst
            if txt[:7] != b"#EXTM3U":
                return rst
            segs, _c, _t = self.proxy._hls_parse(
                txt.decode("utf-8", "replace"), u)
            if not segs:
                return rst
            try:
                probe = self.proxy._hls_get(segs[0]["url"], hd, 15)
            except Exception:
                probe = b""
            if not probe:
                return rst

            def _refresh():
                try:
                    r2 = self.yd.play(fid, link_id)
                    return {"url": (r2 or {}).get("url") or "",
                            "headers": dict((r2 or {}).get("header") or {})}
                except Exception:
                    return "", {}
            sid = self.proxy.register_hls(u, hd, refresh=_refresh)
            if not sid:
                return rst
            return {"parse": 0, "url": "%s/h/%s" % (self.proxy.base_url(), sid),
                    "header": {}}
        except Exception:
            return rst

    @staticmethod
    def _with_iso_format(result, file_name=""):

        if result and result.get("url") and re.search(r"\.iso(?:$|[?#])", str(file_name or ""), re.I):
            result["format"] = "video/x-iso"
        return result

    # ---------- 播放：UC 三级回退 ----------
    def playerContent(self, flag, play_id, vipFlags):

        if flag == "直连":
            return self._with_iso_format({"parse": 0, "url": play_id}, play_id)
        if flag == "嗅探":
            return {"parse": 1, "url": play_id}
        if flag == "解析":
            return {"parse": 2, "jx": 1, "url": play_id}
        if play_id.startswith("http"):

            if re.search(r"https?://drive\.uc\.cn/s/", play_id):
                try:
                    items = self.uc.list_videos(play_id)
                except Exception:
                    items = []
                if items:
                    it = items[0]
                    rst = self.uc.play_anonymous(it["pwd_id"], it["fid"], it["share_fid_token"])
                    return self._with_iso_format(rst, it.get("file_name"))
                return {"parse": 0, "msg": "UC分享解析失败，请重试"}
            if re.search(r"https?://pan\.quark\.cn/s/", play_id):
                try:
                    items = self.quark.list_videos(play_id)
                except Exception:
                    items = []
                if items:
                    it = items[0]
                    rst = self._quark_play(it["pwd_id"], it["fid"], it["share_fid_token"])
                    return self._with_iso_format(rst, it.get("file_name"))
                return {"parse": 0, "msg": "夸克分享解析失败，请重试"}
            if FeijipanDrive.SHARE_RE.search(play_id):
                try:
                    items = self.fj.list_videos(play_id, limit=1)
                    if items:
                        it = items[0]
                        rst = self.fj.play(it["fid"], it["link_id"])
                        return self._with_iso_format(rst, it.get("file_name"))
                except Exception:
                    pass
                return {"parse": 0, "msg": "小飞机分享解析失败，请重试"}
            if LanzouDrive.SHARE_RE.search(play_id):
                try:
                    items = self.lz.list_videos(play_id, limit=1)
                    if items:
                        it = items[0]
                        rst = self.lz.play(it["fid"], it["host"])
                        return self._with_iso_format(rst, it.get("file_name"))
                except Exception:
                    pass
                return {"parse": 0, "msg": "蓝奏云分享解析失败，请重试"}
            if YidongDrive.SHARE_RE.search(play_id):
                try:
                    items = self.yd.list_videos(play_id, limit=1)
                    if items:
                        it = items[0]
                        rst = self._yd_relay_play(
                            self.yd.play(it["fid"], it["link_id"]),
                            it["fid"], it["link_id"])
                        return self._with_iso_format(rst, it.get("file_name"))
                except Exception:
                    pass
                return {"parse": 0, "msg": "移动云盘分享解析失败，请重试"}
            return {"parse": 0, "msg": "该网盘需登录，暂不支持免登播放"}
        if play_id.endswith(".htm") or "分享$" in flag + play_id or play_id == "none":
            return {"parse": 0, "msg": "该分享解析失败或为需登录网盘，请重试或换线路"}
        if play_id.startswith("Q~"):

            try:
                rest = play_id[2:]
                head, pwd_id, fid_token = rest.rsplit("+", 2)
                file_name = head.split("__", 1)[0] if "__" in head else ""
                fid = head.split("__", 1)[-1] if "__" in head else head
                rst = self._quark_play(pwd_id, fid, fid_token)
                if rst.get("url"):
                    return self._with_iso_format(rst, file_name)
                return {"parse": 0, "msg": "夸克无限线路获取失败，请重试或换集"}
            except Exception as e:
                return {"parse": 0, "msg": f"夸克解析失败: {e}"}
        if play_id.startswith("F~"):

            try:
                head, link_id = play_id[2:].rsplit("+", 1)
                file_name = head.split("__", 1)[0] if "__" in head else ""
                fid = head.split("__", 1)[-1] if "__" in head else head
                rst = self.fj.play(fid, link_id)
                if rst.get("url"):
                    return self._with_iso_format(rst, file_name)
                return {"parse": 0, "msg": "小飞机线路获取失败，请重试或换集"}
            except Exception as e:
                return {"parse": 0, "msg": f"小飞机解析失败: {e}"}
        if play_id.startswith("L~"):

            try:
                head, host = play_id[2:].rsplit("+", 1)
                file_name = head.split("__", 1)[0] if "__" in head else ""
                fid = head.split("__", 1)[-1] if "__" in head else head
                rst = self.lz.play(fid, host)
                if rst.get("url"):
                    return self._with_iso_format(rst, file_name)
                return {"parse": 0, "msg": "蓝奏云线路获取失败，请重试或换集"}
            except Exception as e:
                return {"parse": 0, "msg": f"蓝奏云解析失败: {e}"}
        if play_id.startswith("Y~"):

            try:
                head, link_id = play_id[2:].rsplit("+", 1)
                file_name = head.split("__", 1)[0] if "__" in head else ""
                fid = head.split("__", 1)[-1] if "__" in head else head
                rst = self._yd_relay_play(self.yd.play(fid, link_id),
                                           fid, link_id)
                if rst.get("url"):
                    return self._with_iso_format(rst, file_name)
                return {"parse": 0, "msg": "移动云盘线路获取失败，请重试或换集"}
            except Exception as e:
                return {"parse": 0, "msg": f"移动云盘解析失败: {e}"}
        parts = play_id.rsplit("+", 4)
        try:
            if len(parts) >= 3:  
                head, pwd_id, fid_token = parts[0], parts[1], parts[2]
                file_name = head.split("__", 1)[0] if "__" in head else ""
                fid = head.split("__", 1)[-1] if "__" in head else head
                rst = self.uc.play_anonymous(pwd_id, fid, fid_token)
                if rst.get("url"):
                    return self._with_iso_format(rst, file_name)
                return {"parse": 0, "msg": "UC无限线路获取失败，请重试或换集"}
        except Exception as e:
            return {"parse": 0, "msg": f"解析失败: {e}"}
        return {"parse": 0, "msg": "无法识别的播放地址"}


if __name__ == "__main__":
    sp = Spider()
    sp.init("{}")
    home = sp.homeContent(True)
    print("胶囊站点数:", len(home["class"]))
    for c in home["class"]:
        print(" ", c["type_id"], c["type_name"])

    print("\n--- 并发搜索：凡人修仙传 ---")
    rst = sp.searchContent("凡人修仙传", True, "1")
    by_site = {}
    for v in rst["list"]:
        by_site.setdefault(v["vod_id"].split("@")[0], 0)
        by_site[v["vod_id"].split("@")[0]] += 1
    print("结果数:", len(rst["list"]), "按站:", by_site)
    if rst["list"]:
        first = rst["list"][0]
        print("第一条:", first["vod_name"], "|", first["vod_remarks"], "|", first["vod_id"][:80])

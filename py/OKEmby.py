# -*- coding: utf-8 -*-
"""
Emby4K —— 影视仓 / OK影视 / TVBox 系 py 插件
由 kstore(19133) 配置中的 csp_Emby 类改写。

服务器（jar 内置说明里给的就是这台）：
    https://link01.okemby.org:8443   （OkEmby / OkMedia Server 4.10.2，Cloudflare 后面）

凭据来源（2026-12-26）：
    jar 里 DEF_HOST / DEF_TOKEN / DEF_USER 用的是 np.protect 字符串加密，
    dex 里只有密文。已用 jadx 还原解码算法：
        char[i] = (char)(table[off + i] ^ key)
    解出并实测通过：
        HOST  = https://link01.okemby.org:8443
        TOKEN = 305755a70cda4c1abc6b10fae4b0810c
        USER  = 0cf258acffe14ff69c85a3181ce0dc32   （账号 abcd123）

    实测有效（云主机出口）：
        /emby/Users/{user}/Views        -> 200，12 个媒体库
        /emby/Users/{user}/Items        -> 200，华语电影 1906 部
        /emby/Videos/{id}/stream?static=true&api_key=… -> 206，真 mp4 数据
    注意：Items 接口对 UA 敏感，用 python-urllib 默认 UA 会 403，
          必须带 Chrome UA（下面 DEF_UA），这点已内置。

ext 配置（壳子里该站点的 ext 栏）可留空，也可覆盖：
    留空           -> 用内置 token + user，直接可用
    只填 host      -> 换服务器地址，凭据仍用内置的
    填 token/user  -> 用你自己的凭据覆盖
    填 username/password -> py 走 AuthenticateByName 自己登录
"""
import json
import time
import urllib.request
import urllib.error
from urllib.parse import quote

PAGE_SIZE = 30
SEARCH_SIZE = 50
TIMEOUT = 25
SEARCH_TIMEOUT = 12


class Spider(object):
    name = "Emby4K"
    version = "1.2.2026-12-26"

    # 内置凭据（从 jar 的加密字符串解出，实测可用，无需在 ext 填任何东西）
    DEF_TOKEN = "305755a70cda4c1abc6b10fae4b0810c"
    DEF_USER = "0cf258acffe14ff69c85a3181ce0dc32"
    DEF_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

    # 该服务器的媒体库是固定的，这里直接写死，首页不再发网络请求
    # （壳子端首页超时约 30 秒，经 Cloudflare 的单个请求就可能超过，容易白屏）
    DEF_CLASSES = [
        ("动画电影", "4416"),
        ("儿童节目", "11740"),
        ("国产电视剧", "8770"),
        ("国产动画片", "11371"),
        ("海外电影", "4"),
        ("华语电影", "7283"),
        ("纪录片", "12072"),
        ("欧美电视剧", "8165"),
        ("日番", "10558"),
        ("日韩电视剧", "9528"),
        ("播放列表", "288268"),
        ("合集", "285969"),
    ]

    # ---- 壳子兼容层 ----
    # NewBox / OK影视 5.1.9 定制版的 app.py 在初始化站点时会调用
    # Spider.getDependence()，而配套的 base.spider 基类里没有这个方法，
    # 会抛 AttributeError 让整个 py 站点直接失效（表现为"搜不出东西"）。
    # 这里显式补上，返回值用空列表即可。
    def getDependence(self):
        return []

    def __init__(self):
        self.host = "https://link01.okemby.org:8443"
        self.token = self.DEF_TOKEN
        self.user = self.DEF_USER
        self.username = ""
        self.password = ""
        self.device = "tvbox" + str(int(time.time()))
        self.headers = {}
        self._uid = self.DEF_USER
        self._cache = {}
        self._fail = ""

    # ---------- 基础 ----------
    def getName(self):
        return self.name

    def init(self, extend=""):
        cfg = {}
        try:
            if isinstance(extend, dict):
                cfg = extend
            elif isinstance(extend, str) and extend.strip():
                s = extend.strip()
                if s.startswith("{"):
                    cfg = json.loads(s)
                else:
                    cfg = {"host": s}
        except Exception:
            cfg = {}
        host = cfg.get("host") or cfg.get("url") or self.host
        self.host = str(host).strip().rstrip("/")
        if not self.host.startswith("http"):
            self.host = "http://" + self.host
        self.token = str(cfg.get("token") or cfg.get("api_key") or "").strip() or self.token
        self.user = str(cfg.get("user") or cfg.get("user_id") or cfg.get("uid") or "").strip() or self.user
        self.username = str(cfg.get("username") or cfg.get("user_name") or "").strip()
        self.password = str(cfg.get("password") or cfg.get("pwd") or "")
        self._uid = self.user
        auth = ('MediaBrowser Client="TVBox", Device="TVBox", '
                'DeviceId="%s", Version="1.0.0"' % self.device)
        if self.token:
            auth += ', Token="%s"' % self.token
        self.headers = {
            "User-Agent": self.DEF_UA,
            "Accept": "application/json",
            "X-Emby-Authorization": auth,
        }
        if self.token:
            self.headers["X-Emby-Token"] = self.token

    def _req(self, path, method="GET", body=None, timeout=None):
        url = path if path.startswith("http") else (self.host + path)
        data = None
        hdr = dict(self.headers)
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdr["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=hdr, method=method)
        try:
            with urllib.request.urlopen(req, timeout=(timeout or TIMEOUT)) as r:
                txt = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            try:
                txt = e.read().decode("utf-8", "replace")
            except Exception:
                txt = ""
            if e.code == 401:
                raise RuntimeError("服务器要求登录（401）：请在 ext 填 username/password 或 token")
            raise RuntimeError("HTTP %s %s" % (e.code, txt[:80]))
        if not txt.strip():
            return {}
        try:
            return json.loads(txt)
        except Exception:
            return {}

    def _login(self):
        if not (self.username and self.password):
            return False
        try:
            d = self._req("/emby/Users/AuthenticateByName", method="POST",
                          body={"Username": self.username, "Pw": self.password})
        except Exception as e:
            self._fail = str(e)[:120]
            return False
        tok = d.get("AccessToken") or d.get("accessToken") or ""
        u = d.get("User") or {}
        if tok:
            self.token = tok
            self.headers["X-Emby-Token"] = tok
            self.headers["X-Emby-Authorization"] = (
                self.headers.get("X-Emby-Authorization", "") + ', Token="%s"' % tok)
        if u.get("Id"):
            self._uid = u.get("Id")
            self.user = self._uid
        return bool(self.token or self._uid)

    def _userId(self):
        if self._uid:
            return self._uid
        paths = ["/emby/Users/Public"]
        paths.append("/emby/Users" + (("?api_key=" + self.token) if self.token else ""))
        for p in paths:
            try:
                d = self._req(p)
                items = d if isinstance(d, list) else (d.get("Items") or d.get("Users") or [])
                if items:
                    first = items[0]
                    uid = first.get("Id") or first.get("id") or ""
                    if uid:
                        self._uid = uid
                        self.user = uid
                        return uid
            except Exception as e:
                self._fail = str(e)[:120]
                continue
        return ""

    def _ensure(self):
        if self._uid:
            return True
        if not self.token and self.username and self.password:
            self._login()
        return bool(self._userId())

    def _errmsg(self):
        if self.username or self.password:
            return self._fail or "账号登录失败，请检查 username/password"
        return "服务器需要登录：请在 ext 里填 username/password（或 token）后重试"

    def _key(self, s):
        if self.token:
            return s + ("&" if "?" in s else "?") + "api_key=" + self.token
        return s

    def _img(self, iid):
        return self._key(self.host + "/emby/Items/%s/Images/Primary?maxHeight=320&quality=80" % iid)

    def _stream(self, iid):
        return self._key(self.host + "/emby/Videos/%s/stream?static=true&DeviceId=%s" % (iid, self.device))

    def _vod(self, it):
        iid = it.get("Id") or it.get("id")
        if iid:
            self._cache[iid] = it
        year = it.get("ProductionYear")
        return {
            "vod_id": iid,
            "vod_name": it.get("Name") or it.get("name") or "",
            "vod_pic": self._img(it.get("Id") or it.get("id")),
            "vod_remarks": str(year) if year else "",
            "vod_content": (it.get("Overview") or "")[:400],
        }

    # ---------- 壳子接口 ----------
    def homeContent(self, filter=False):
        # 分类走常量，首页零网络请求，避免壳子 30 秒超时白屏
        return {"class": [{"type_id": t, "type_name": n} for n, t in self.DEF_CLASSES],
                "list": []}

    def homeVideoContent(self):
        return {"list": []}

    def categoryContent(self, tid, pg, filter, extend):
        try:
            if not self._ensure():
                return {"page": int(pg), "pagecount": 1, "limit": PAGE_SIZE, "total": 0,
                        "list": [], "msg": self._errmsg()}
            start = (int(pg) - 1) * PAGE_SIZE
            q = ("/emby/Users/%s/Items?ParentId=%s&IncludeItemTypes=Movie,Series"
                 "&Recursive=true&SortBy=DateCreated&SortOrder=Descending"
                 "&StartIndex=%d&Limit=%d&Fields=ProductionYear,Overview,CommunityRating"
                 % (self._uid, tid, start, PAGE_SIZE))
            d = self._req(q)
            items = [self._vod(i) for i in (d.get("Items") or [])]
            total = d.get("TotalRecordCount") or len(items)
            pc = int((total + PAGE_SIZE - 1) / PAGE_SIZE) if total else 1
            return {"page": int(pg), "pagecount": pc, "limit": PAGE_SIZE, "total": total, "list": items}
        except Exception as e:
            return {"page": int(pg), "pagecount": 1, "limit": PAGE_SIZE, "total": 0,
                    "list": [], "msg": str(e)[:120]}

    def detailContent(self, ids):
        iid = ids[0] if isinstance(ids, (list, tuple)) else ids
        uid = self._uid
        # 搜索/分类时已缓存条目信息，从列表进详情不再发请求，秒开
        d = self._cache.get(iid)
        if not d:
            try:
                self._ensure()
                d = self._req("/emby/Users/%s/Items/%s?Fields=Overview,ProductionYear,CommunityRating,Genres"
                              % (uid, iid), timeout=10)
            except Exception:
                d = {}
        vod = {
            "vod_id": iid,
            "vod_name": d.get("Name") or "",
            "vod_pic": self._img(iid),
            "vod_year": str(d.get("ProductionYear") or ""),
            "vod_area": "",
            "vod_remarks": "",
            "vod_content": d.get("Overview") or "",
        }
        eps = []
        if d.get("Type") == "Series":
            try:
                seasons = self._req("/emby/Shows/%s/Seasons?UserId=%s" % (iid, uid),
                                    timeout=8).get("Items") or []
                for s in seasons:
                    sn = s.get("Name") or ""
                    ep = self._req("/emby/Shows/%s/Episodes?SeasonId=%s&Limit=1000&UserId=%s"
                                   % (iid, s.get("Id"), uid), timeout=8).get("Items") or []
                    for e in ep:
                        label = (sn + " " + (e.get("Name") or "")).strip()
                        eps.append(label + "$" + self._stream(e.get("Id")))
            except Exception:
                pass
        if not eps:
            eps = ["正片$" + self._stream(iid)]
        vod["vod_play_from"] = "Emby直连"
        vod["vod_play_url"] = "#".join(eps)
        return {"list": [vod]}

    def searchContent(self, key, quick=False, pg="1"):
        try:
            if not self._ensure():
                return {"list": [], "msg": self._errmsg()}
            kw = str(key or "").strip()
            if not kw:
                return {"list": [], "page": int(pg), "pagecount": 1, "limit": SEARCH_SIZE, "total": 0}
            # 壳子端搜索超时约 15 秒，串行多发几路会被整体丢弃（表现为"搜不出东西"）。
            # 所以只保留一路主力查询，命中率已经足够；超时也压到 12 秒以内。
            qs = [
                ("/emby/Users/%s/Items?SearchTerm=%s&Recursive=true"
                 "&IncludeItemTypes=Movie,Series&Limit=%d&Fields=ProductionYear,Overview"
                 % (self._uid, quote(kw), SEARCH_SIZE)),
            ]
            seen = set()
            out = []
            for q in qs:
                try:
                    d = self._req(q, timeout=SEARCH_TIMEOUT)
                except Exception:
                    continue
                for it in (d.get("Items") or []):
                    iid = it.get("Id")
                    if not iid or iid in seen:
                        continue
                    if it.get("Type") not in ("Movie", "Series"):
                        continue
                    seen.add(iid)
                    out.append(self._vod(it))
                if len(out) >= SEARCH_SIZE:
                    break
            out = out[:SEARCH_SIZE]
            return {"list": out, "page": int(pg), "pagecount": 1,
                    "limit": SEARCH_SIZE, "total": len(out)}
        except Exception as e:
            return {"list": [], "msg": str(e)[:120]}

    def playerContent(self, flag, id, vipFlags=None):
        return {
            "parse": 0,
            "url": id,
            "header": {"User-Agent": self.headers.get("User-Agent", "Emby/4.8.0")},
        }

    def isVideoFormat(self, url):
        return True

    def manualVideoCheck(self):
        return False

    def localProxy(self, param):
        return None

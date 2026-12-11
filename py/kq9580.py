import re, json, sys, time
try:
    import requests as _requests
except Exception:
    _requests = None

# ★★★ 双壳兼容基类（OK影视 / 影视仓 严格按 base.spider 反射检查，纯独立类会被判「加载不出来」）
try:
    sys.path.append("..")
    from base.spider import Spider as _BaseSpider
except Exception:
    class _BaseSpider(object):
        def getProxyUrl(self):
            return ""

        def localProxy(self, param=None, *args, **kwargs):
            return [404, "text/plain", b"", None]

        def init(self, extend=""):
            return self

        def destroy(self):
            return None


SITE = "https://www.9580.cc"
API = SITE + "/api/matches.php"
UA = "Mozilla/5.0 (Linux; Android 13; SM-S9080) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
PIC = SITE + "/img/icon-512.png"
LIMIT = 30

CATS = [
    {"type_id": "live", "type_name": "正在直播"},
    {"type_id": "zuqiu", "type_name": "足球"},
    {"type_id": "lanqiu", "type_name": "篮球"},
    {"type_id": "all", "type_name": "今日全部"},
]


def _now_str():
    # 站点数据全为北京时间；不依赖本机时区，用 UTC+8 硬算
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.gmtime(time.time() + 8 * 3600))
    except Exception:
        return ""


class Spider(_BaseSpider):
    def __init__(self, *args, **kwargs):
        try:
            _BaseSpider.__init__(self)
        except Exception:
            pass
        self.site = SITE
        self.name = "9580看球"
        # ★ Accept-Language 是本站 m3u8 的放行条件（缺它 CDN 直接 404，实测 en-US 也 404）
        self.header = {
            "User-Agent": UA,
            "Referer": SITE + "/",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
        self.headers = self.header
        try:
            _sess = _requests.Session() if _requests is not None else None
        except Exception:
            _sess = None
        self.s = self.session = self.sess = _sess
        self._extend = {}
        self.use_proxy = False
        self._cache = []
        self._cache_at = 0.0

    # ------------------------------------------------------------------ 契约
    def getDependence(self):
        return []

    def manualVideoCheck(self):
        return False

    def isVideoFormat(self, url):
        if not url:
            return False
        u = str(url).lower()
        return u.endswith((".m3u8", ".mp4", ".flv", ".mkv", ".ts", ".avi")) or "m3u8" in u

    def destroy(self):
        pass

    def action(self, action):
        return ""

    def init(self, extend=""):
        self._extend = {}
        if isinstance(extend, dict):
            self._extend = extend
        elif isinstance(extend, str) and extend.strip():
            try:
                e = json.loads(extend)
                if isinstance(e, dict):
                    self._extend = e
            except Exception:
                pass
        try:
            if str(self._extend.get("m3u8") or "").lower() in ("proxy", "local", "1", "true"):
                self.use_proxy = True
        except Exception:
            pass
        return self

    # ------------------------------------------------------------------ 网络
    def _raw(self, url, timeout=10, hdr=None):
        h = dict(hdr) if hdr else dict(self.header)
        if self.s is not None:
            try:
                r = self.s.get(url, headers=h, timeout=timeout, allow_redirects=True)
                if r.status_code < 400:
                    return r.content
            except Exception:
                pass
        try:
            import urllib.request
            ctx = None
            try:
                import ssl
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
            except Exception:
                ctx = None
            req = urllib.request.Request(url, headers=h)
            if ctx is not None:
                with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                    return resp.read()
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except Exception:
            return b""

    def _get(self, url, timeout=10):
        b = self._raw(url, timeout=timeout)
        if not b:
            return ""
        try:
            return b.decode("utf-8", "ignore")
        except Exception:
            return ""

    def _u(self, u):
        if not u:
            return u
        u = str(u).strip()
        if u.startswith("//"):
            return "https:" + u
        if u.startswith("http"):
            return u
        if u.startswith("/"):
            return SITE + u
        return SITE + "/" + u.lstrip("/")

    # ------------------------------------------------------------------ 数据
    def _matches(self, force=False):
        now = time.time()
        if not force and self._cache and (now - self._cache_at) < 60:
            return self._cache
        b = self._raw(API, timeout=10)
        if b:
            try:
                j = json.loads(b.decode("utf-8", "ignore"))
                ms = j.get("matches") or []
                if isinstance(ms, list) and ms:
                    self._cache = ms
                    self._cache_at = now
                    return ms
            except Exception:
                pass
        return self._cache or []

    def _state(self, m, now):
        st = str(m.get("start") or "").strip()
        en = str(m.get("end") or "").strip()
        if st and now and now < st:
            return "未开赛"
        if en and now and now >= en:
            return "已结束"
        return "直播中"

    def _sort(self, ms, now):
        def key(m):
            live = 0 if self._state(m, now) == "直播中" else 1
            return (live, str(m.get("start") or ""))
        try:
            return sorted(ms, key=key)
        except Exception:
            return ms

    def _item(self, m, now):
        st = str(m.get("start") or "").strip()
        lg = str(m.get("league") or "").strip()
        sc = str(m.get("score") or "").strip()
        state = self._state(m, now)
        rem = state if not sc or state == "未开赛" else "%s %s" % (state, sc)
        return {
            "vod_id": str(m.get("id") or ""),
            "vod_name": "%s vs %s" % (str(m.get("home") or "").strip(), str(m.get("away") or "").strip()),
            "vod_pic": PIC,
            "vod_remarks": ("%s %s" % (lg, rem)).strip(),
        }

    def _filter_map(self, ms):
        f, b = [], []
        for m in ms:
            lg = str(m.get("league") or "").strip()
            if not lg:
                continue
            sp = m.get("sport")
            if sp == "football":
                if lg not in f:
                    f.append(lg)
            elif sp == "basketball":
                if lg not in b:
                    b.append(lg)
        f.sort()
        b.sort()

        def grp(lst):
            vals = [{"n": "全部", "v": ""}]
            vals += [{"n": x, "v": x} for x in lst]
            return [{"key": "league", "name": "联赛", "value": vals}]

        allv = [{"n": "全部", "v": ""}]
        seen = set()
        for x in f + b:
            if x not in seen:
                seen.add(x)
                allv.append({"n": x, "v": x})
        allg = [{"key": "league", "name": "联赛", "value": allv}]
        out = {}
        for c in CATS:
            tid = c["type_id"]
            if tid == "zuqiu":
                out[tid] = grp(f)
            elif tid == "lanqiu":
                out[tid] = grp(b)
            else:
                out[tid] = allg
        return out

    # ------------------------------------------------------------------ 首页
    def homeContent(self, filter=None):
        now = _now_str()
        ms = self._matches()
        ms2 = self._sort(ms, now)
        lst = [self._item(x, now) for x in ms2[:20]]
        cats = [dict(c) for c in CATS]
        out = {"class": cats, "list": lst}
        fg = self._filter_map(ms)
        if fg:
            out["filters"] = fg
        return out

    def homeVideoContent(self):
        now = _now_str()
        ms = self._sort(self._matches(), now)
        return {"list": [self._item(x, now) for x in ms[:20]]}

    # ------------------------------------------------------------------ 分类
    def _lg_of(self, extend):
        if isinstance(extend, dict):
            return str(extend.get("league") or "").strip()
        return ""

    def categoryContent(self, tid, pg=1, filter=None, extend=None):
        try:
            pg = int(pg)
        except Exception:
            pg = 1
        if pg < 1:
            pg = 1
        now = _now_str()
        ms = self._matches()
        t = str(tid or "").strip()
        if t == "zuqiu":
            ms = [x for x in ms if x.get("sport") == "football"]
        elif t == "lanqiu":
            ms = [x for x in ms if x.get("sport") == "basketball"]
        elif t == "live":
            ms = [x for x in ms if self._state(x, now) == "直播中"]
        lg = self._lg_of(extend)
        if lg:
            ms = [x for x in ms if str(x.get("league") or "").strip() == lg]
        ms = self._sort(ms, now)
        total = len(ms)
        pagecount = (total + LIMIT - 1) // LIMIT if total else 1
        if pg > pagecount:
            return {"list": [], "page": pg, "pagecount": pagecount, "limit": LIMIT, "total": total}
        seg = ms[(pg - 1) * LIMIT: pg * LIMIT]
        return {"list": [self._item(x, now) for x in seg], "page": pg,
                "pagecount": pagecount, "limit": LIMIT, "total": total}

    # ------------------------------------------------------------------ 详情
    def detailContent(self, ids, *args, **kwargs):
        vid = ids[0] if isinstance(ids, (list, tuple)) else ids
        vid = str(vid or "").strip()
        if not vid:
            return {"list": []}
        now = _now_str()
        m = None
        for x in self._matches():
            if str(x.get("id") or "") == vid:
                m = x
                break
        if m is None:
            for x in self._matches(force=True):
                if str(x.get("id") or "") == vid:
                    m = x
                    break
        if m is None:
            return {"list": []}
        home = str(m.get("home") or "").strip()
        away = str(m.get("away") or "").strip()
        lg = str(m.get("league") or "").strip()
        st = str(m.get("start") or "").strip()
        en = str(m.get("end") or "").strip()
        sc = str(m.get("score") or "").strip()
        state = self._state(m, now)
        sp = "足球" if m.get("sport") == "football" else ("篮球" if m.get("sport") == "basketball" else "")
        eps = []
        for i, l in enumerate(m.get("lines") or []):
            if not isinstance(l, dict):
                continue
            u = str(l.get("url") or "").strip()
            if not u:
                continue
            nm = str(l.get("name") or "").strip() or ("线路%d" % (i + 1))
            eps.append("%s$%s" % (nm, u))
        content = "联赛：%s\n项目：%s\n开赛：%s\n结束：%s\n状态：%s\n比分：%s\n\n" \
                  "提示：优先用线路1（H.264，兼容性最好）；线路2 为高清源，" \
                  "个别盒子可能出现「有声音无画面」，属盒子不支持该视频编码，换线路1 即可。" % (
                      lg, sp, st, en or "-", state, sc or "-")
        return {"list": [{
            "vod_id": vid,
            "vod_name": "%s vs %s" % (home, away),
            "vod_pic": PIC,
            "vod_year": st[:4],
            "vod_area": lg,
            "vod_remarks": ("%s %s" % (state, sc)).strip(),
            "vod_content": content,
            "vod_play_from": "9580直播",
            "vod_play_url": "#".join(eps),
        }]}

    # ------------------------------------------------------------------ 搜索
    def searchContent(self, key, quick=False, pg="1"):
        kw = str(key or "").strip()
        if not kw:
            return {"list": [], "page": 1, "pagecount": 1, "limit": LIMIT, "total": 0}
        if " " in kw:
            kw = kw.split()[0]
        try:
            p = max(1, int(pg or 1))
        except Exception:
            p = 1
        now = _now_str()
        low = kw.lower()
        hit = []
        for x in self._matches():
            h = str(x.get("home") or "").lower()
            a = str(x.get("away") or "").lower()
            l = str(x.get("league") or "").lower()
            if low in h or low in a or low in l:
                hit.append(x)
        hit = self._sort(hit, now)
        total = len(hit)
        pagecount = (total + LIMIT - 1) // LIMIT if total else 1
        if p > pagecount:
            return {"list": [], "page": p, "pagecount": pagecount, "limit": LIMIT, "total": total}
        seg = hit[(p - 1) * LIMIT: p * LIMIT]
        return {"list": [self._item(x, now) for x in seg], "page": p,
                "pagecount": pagecount, "limit": LIMIT, "total": total}

    # ------------------------------------------------------------------ 播放
    def _play_hdr(self):
        # 本站 CDN 只认 Accept-Language: zh-CN；带 Referer / Accept 反而会被拒
        return {"User-Agent": self.header.get("User-Agent", ""),
                "Accept-Language": "zh-CN,zh;q=0.9"}

    def _probe(self, url, plain=False):
        """plain=True 只用 UA 探测（模拟壳播放器）；False 用源自带完整头。"""
        try:
            if plain:
                hdr = {"User-Agent": self.header.get("User-Agent", "")}
            else:
                hdr = self._play_hdr()
            b = self._raw(url, timeout=8, hdr=hdr)
            return bool(b) and b"#EXTM3U" in b[:300]
        except Exception:
            return False

    def _proxy_url(self, url, force=False):
        if not (self.use_proxy or force):
            return ""
        try:
            from urllib.parse import quote
            return "proxy://do=m3u8&url=" + quote(url, safe="")
        except Exception:
            return ""

    def _sub_of(self, url):
        """拉 master（带 zh-CN），取出它指向的子清单直连地址。
        子清单与分片都不校验 Accept-Language，壳可裸连，故优先返回子清单而不是走 proxy://。"""
        b = self._raw(url, timeout=8, hdr=self._play_hdr())
        if not b:
            return ""
        try:
            txt = b.decode("utf-8", "ignore")
        except Exception:
            return ""
        if "#EXTM3U" not in txt:
            return ""
        if "#EXT-X-STREAM-INF" in txt:
            for ln in txt.splitlines():
                s = ln.strip()
                if s and not s.startswith("#"):
                    try:
                        from urllib.parse import urljoin
                        return urljoin(url, s)
                    except Exception:
                        return s
            return ""
        if "#EXTINF" in txt:
            return url
        return ""

    def playerContent(self, flag, ids, vipFlags=None, *args, **kwargs):
        url = ids[0] if isinstance(ids, (list, tuple)) else ids
        url = str(url or "").strip()
        if "$" in url:
            url = url.split("$")[-1].strip()
        if not url:
            return {"parse": 0, "url": "", "header": self._play_hdr()}
        if not url.startswith("http"):
            url = self._u(url)
        ua_hdr = {"User-Agent": self.header.get("User-Agent", "")}
        if self.use_proxy:
            pu = self._proxy_url(url, force=True)
            if pu:
                return {"parse": 0, "url": pu, "header": self._play_hdr()}
        # 1) 壳裸连（仅 UA）就能拿到 → 直连，最省事
        if self._probe(url, plain=True):
            return {"parse": 0, "url": url, "header": ua_hdr}
        # 2) 必须带 Accept-Language 才放行 → 源内把 master 解成子清单，返回子清单直连地址
        #    （子清单与 .ts 分片都不校验语言，壳裸连即可播，绕开 proxy:// 的兼容性差异）
        sub = self._sub_of(url)
        if sub:
            return {"parse": 0, "url": sub, "header": ua_hdr}
        # 3) 都拿不到（未开赛/已撤流）→ 直连兜底，不编造
        return {"parse": 0, "url": url, "header": self._play_hdr()}

    # ------------------------------------------------------------------ 代理
    def _rewrite(self, base, txt):
        try:
            from urllib.parse import urljoin
        except Exception:
            return txt
        out = []
        for ln in txt.splitlines():
            s = ln.strip()
            if not s:
                out.append(ln)
                continue
            if s.startswith("#"):
                def _rep(mo):
                    v = mo.group(2)
                    if v.startswith("http") or v.startswith("data:"):
                        return mo.group(0)
                    return mo.group(1) + urljoin(base, v) + mo.group(3)
                try:
                    out.append(re.sub(r'(URI=")([^"]+)(")', _rep, s))
                except Exception:
                    out.append(s)
            else:
                out.append(s if s.startswith("http") else urljoin(base, s))
        return "\n".join(out)

    def _expand_m3u8(self, url, depth=0):
        if depth > 2:
            return ""
        b = self._raw(url, timeout=8, hdr=self._play_hdr())
        if not b:
            return ""
        try:
            txt = b.decode("utf-8", "ignore")
        except Exception:
            return ""
        if "#EXTM3U" not in txt:
            return ""
        if "#EXT-X-STREAM-INF" in txt:
            sub = ""
            for ln in txt.splitlines():
                s = ln.strip()
                if s and not s.startswith("#"):
                    sub = s
                    break
            if sub:
                try:
                    from urllib.parse import urljoin
                    sub = urljoin(url, sub)
                except Exception:
                    pass
                inner = self._expand_m3u8(sub, depth + 1)
                if inner:
                    return inner
        return self._rewrite(url, txt)

    def _mime(self, u):
        lu = str(u).lower().split("?")[0]
        if lu.endswith(".m3u8"):
            return "application/vnd.apple.mpegurl"
        if lu.endswith(".ts"):
            return "video/mp2t"
        if lu.endswith(".mp4"):
            return "video/mp4"
        if lu.endswith(".jpg") or lu.endswith(".jpeg"):
            return "image/jpeg"
        if lu.endswith(".png"):
            return "image/png"
        return "application/octet-stream"

    def localProxy(self, param=None, *args, **kwargs):
        p = param if isinstance(param, dict) else {}
        do = str(p.get("do") or p.get("type") or "").strip().lower()
        u = str(p.get("url") or "").strip()
        if not u:
            return [403, "text/plain", b"", None]
        if not u.startswith("http"):
            u = self._u(u)
        is_m3u8 = do in ("m3u8", "hls") or u.lower().split("?")[0].endswith(".m3u8")
        if is_m3u8:
            txt = self._expand_m3u8(u)
            if txt:
                return [200, "application/vnd.apple.mpegurl", txt, None]
            return [403, "text/plain", b"", None]
        b = self._raw(u, timeout=10, hdr=self._play_hdr())
        if b:
            return [200, self._mime(u), b, None]
        return [403, "text/plain", b"", None]

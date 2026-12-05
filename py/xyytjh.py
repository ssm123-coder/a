#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""XY"""

import base64
import hashlib
import hmac
import json
import os
import re
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import requests

try:
    from base.spider import Spider as BaseSpider       
except Exception:
    class BaseSpider(object):
        def init(self, extend=""):
            pass



def _fix_url(u):

    if not u:
        return u
    try:
        return re.sub(r'[^\x00-\x7f]',
                      lambda m: ''.join('%%%02X' % b for b in m.group(0).encode('utf-8')), u)
    except Exception:
        return u


def _probe_once(url, headers, timeout):
    try:
        req = urllib.request.Request(url, headers=headers)
        r = urllib.request.urlopen(req, timeout=timeout)
        try:
            r.read(64)
        except Exception:
            pass
        return 'ok' if r.getcode() in (200, 206) else 'bad'
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            return 'gone'      
        if e.code in (400, 403):
            return 'bad'       
        return 'unknown'
    except Exception:
        return 'unknown'


def _probe_url(url, headers=None, timeout=8):

    if not url:
        return 'bad'
    h = dict(headers or {})
    h['Range'] = 'bytes=0-1023'
    st = _probe_once(url, h, timeout)
    if st == 'ok':
        return 'ok'
    if st == 'bad':
        st2 = _probe_once(url, dict(headers or {}), timeout)
        if st2 == 'ok':
            return 'ok'
    return st



_PAN_KEYS = ('联通云', '移动云', '天翼云', '阿里云', '阿里', '百度', '夸克', '115',
             '迅雷', '蓝奏', 'uc盘', '秒传', '本地', '直连', '网盘', '磁力')
_STREAM_KEYS = ('腾讯', 'qq', '优酷', '爱奇艺', '芒果', '搜狐', '快看', 'bilibili',
                'b站', '播客')


_SHARED_CACHE = {'detail': {}, 'pan': {}, 'home': {}, 'lines': {}, 'bad_lines': {},
                  'bad_urls': {}, 'url_ok': {}, 'yt_home': {}}


def _cap_cache(d, cap=600):

    try:
        while len(d) > cap:
            for k in list(d)[:max(1, cap // 3)]:
                d.pop(k, None)
    except Exception:
        pass


_GATE = threading.Semaphore(4)
_GATE_LOCK = threading.Lock()
_LAST_REQ = [0.0]
_MIN_GAP = 0.15          


def _throttle():
    import time as _t
    with _GATE:
        with _GATE_LOCK:
            gap = _t.time() - _LAST_REQ[0]
            if gap < _MIN_GAP:
                _t.sleep(_MIN_GAP - gap)
            _LAST_REQ[0] = _t.time()


def _line_kind(code, name=''):

    s = ('%s %s' % (code or '', name or '')).lower()
    for k in _PAN_KEYS:
        if k in s:
            return 'pan'
    for k in _STREAM_KEYS:
        if k in s:
            return 'stream'
    return 'unknown'


def _line_prio(code, name=''):

    s = ('%s %s' % (code or '', name or '')).lower()
    for k in _PAN_KEYS:
        if k in s:
            return 0
    for k in _STREAM_KEYS:
        if k in s:
            return 20
    return 10


def _enc_ep(media_id, line, episode):

    q = lambda x: urllib.parse.quote(str(x or ''), safe='')
    return '%s|%s|%s' % (q(media_id), q(line), q(episode))


def _enc_play(*parts):

    q = lambda x: urllib.parse.quote(str(x if x is not None else ''), safe='')
    return '|'.join(q(p) for p in parts)


def _dec_play(raw):
    raw = str(raw or '')
    if '$' in raw:
        raw = raw.split('$', 1)[1]
    parts = [urllib.parse.unquote(p) for p in raw.split('|')]
    if parts and parts[0] == 'nx' and len(parts) >= 2:
        return parts
    if len(parts) >= 3 and parts[0] in ('xy', 'yt'):
        return parts
    return []


def _dec_ep(raw):

    raw = str(raw or '')
    if '$' in raw:
        raw = raw.split('$', 1)[1]
    parts = raw.split('|')
    if len(parts) < 3:
        parts = urllib.parse.unquote(raw).split('|')
    if len(parts) < 3:
        parts = raw.split('#')
    if len(parts) < 3:
        return None
    return urllib.parse.unquote(parts[0]), urllib.parse.unquote(parts[1]), urllib.parse.unquote(parts[2])




#  yingtan：只取「非网盘网页线路」 
YT_CMS_HOST = 'http://cms.lyyytv.cn' 
YT_PARSE_APIS = (
    'http://fys.lyyytv.cn/api/index?appid=10001&videoUrl=',
    'http://yjy.lyyytv.cn/api/index?appid=10001&videoUrl=',
)
YT_PARSE_COMBOS = ((0, 13), (1, 9), (0, 7), (1, 7), (0, 5), (1, 5), (0, 8), (1, 8))
YT_PARSE_HEADERS = {'User-Agent': 'okhttp/4.12.0', 'Accept-Encoding': 'identity'}
YT_PLAYER_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Linux; Android 13; SM-S918B) AppleWebKit/537.36 '
                  '(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36',
    'Accept': '*/*',
}
YT_DESKTOP_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                 '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
_YT_dead_pids = {}
_YT_dead_ttl = 300
_YT_fail_cache = {}


def _gmul(a, b):
    r = 0
    for _ in range(8):
        if b & 1:
            r ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return r


def _make_sbox():
    inv = [0] * 256
    for i in range(1, 256):
        for j in range(1, 256):
            if _gmul(i, j) == 1:
                inv[i] = j
                break
    sbox = [0] * 256
    for i in range(256):
        s = inv[i]
        x = s
        for _ in range(4):
            x = ((x << 1) | (x >> 7)) & 0xFF
            s ^= x
        sbox[i] = s ^ 0x63
    return sbox


_SBOX = _make_sbox()
_ISBOX = [0] * 256
for _i, _v in enumerate(_SBOX):
    _ISBOX[_v] = _i
_RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36]


def _xtime(a):
    a <<= 1
    if a & 0x100:
        a = (a ^ 0x1B) & 0xFF
    return a


def _amul(a, b):
    r = 0
    for _ in range(8):
        if b & 1:
            r ^= a
        b >>= 1
        a = _xtime(a)
    return r & 0xFF


def _aes_expand(key):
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


def _aes_dec_block(block, w, nr):
    st = [[block[r + 4 * c] for c in range(4)] for r in range(4)]

    def ark(rnd):
        for c in range(4):
            for r in range(4):
                st[r][c] ^= w[rnd * 4 + c][r]

    def isrow():
        for r in range(1, 4):
            st[r] = st[r][-r:] + st[r][:-r]

    def isbytes():
        for r in range(4):
            for c in range(4):
                st[r][c] = _ISBOX[st[r][c]]

    def imix():
        for c in range(4):
            a = [st[r][c] for r in range(4)]
            st[0][c] = _amul(a[0], 14) ^ _amul(a[1], 11) ^ _amul(a[2], 13) ^ _amul(a[3], 9)
            st[1][c] = _amul(a[0], 9) ^ _amul(a[1], 14) ^ _amul(a[2], 11) ^ _amul(a[3], 13)
            st[2][c] = _amul(a[0], 13) ^ _amul(a[1], 9) ^ _amul(a[2], 14) ^ _amul(a[3], 11)
            st[3][c] = _amul(a[0], 11) ^ _amul(a[1], 13) ^ _amul(a[2], 9) ^ _amul(a[3], 14)

    ark(nr)
    for rnd in range(nr - 1, 0, -1):
        isrow()
        isbytes()
        ark(rnd)
        imix()
    isrow()
    isbytes()
    ark(0)
    return bytes(st[r][c] for c in range(4) for r in range(4))


def _pure_aes_cbc_decrypt(key, iv, data):
    if len(key) not in (16, 24, 32) or len(iv) != 16 or not data:
        return b''
    w, nr = _aes_expand(key)
    out = bytearray()
    prev = list(iv)
    for off in range(0, len(data) - 15, 16):
        blk = list(data[off:off + 16])
        dec = _aes_dec_block(bytes(blk), w, nr)
        out += bytes(dec[i] ^ prev[i] for i in range(16))
        prev = blk
    return bytes(out)


def _pkcs7_unpad(data):
    if not data:
        return data
    n = data[-1]
    if 1 <= n <= 16 and len(data) >= n:
        return data[:-n]
    return data


try:
    from Crypto.Cipher import AES as _AES
    from Crypto.Util.Padding import unpad as _unpad

    def _aes_cbc_decrypt(key, iv, data):
        try:
            return _unpad(_AES.new(key, _AES.MODE_CBC, iv).decrypt(data), 16)
        except Exception:
            return b''
except Exception:
    def _aes_cbc_decrypt(key, iv, data):
        return _pkcs7_unpad(_pure_aes_cbc_decrypt(key, iv, data))


def _yt_http(url, timeout=12):
    try:
        req = urllib.request.Request(url, headers=YT_PARSE_HEADERS)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode('utf-8', 'ignore')
    except Exception:
        return 0, ''


def _yt_find_url(v):
    if not isinstance(v, dict):
        return ''
    for k in ('url', 'playUrl', 'link'):
        x = v.get(k)
        if x:
            return str(x).strip()
    return _yt_find_url(v.get('data'))


def _yt_resolve(body):

    body = (body or '').strip()
    if not body:
        return ''
    cand = body
    if body.startswith('{'):
        try:
            parsed = json.loads(body)
            found = _yt_find_url(parsed)
            if found:
                cand = found
        except Exception:
            pass
    if cand.startswith('https://baidu.con/'):
        rest = cand[len('https://baidu.con/'):]
        if len(rest) <= 16:
            return ''
        key = rest[:16].encode('utf-8')
        try:
            enc = base64.b64decode(rest[16:])
            plain = _aes_cbc_decrypt(key, key, enc)
            if plain:
                r = plain.decode('utf-8', errors='replace').strip()
                if r.startswith('http'):
                    return r
        except Exception:
            pass
        return ''
    if cand.startswith('http'):
        return cand
    return ''


# 免账号网盘（CMS  路由 + 解析口 pid=16 换链） 

_NX_PARSE_APIS = ("http://fys.lyyytv.cn/api/index?appid=10001&videoUrl=",)
_NX_PIDS = (16,)
_NX_CLOUD_OK = ("pan.wo.cn", "cmecloud.cn", "myqcloud.com", "aliyuncs.com",
                "telecomjs.com", "qnlycc.cn")


def _nx_src(url):

    m = re.search(r'^(https?://[^/]+)/d/file/([0-9a-f]{32,34})/', url or '', re.I)
    if not m:
        return ''
    host = m.group(1).replace('lyyytw.cn', 'lyyytv.cn')
    return '%s/d/file/%s/v.mp4' % (host, m.group(2)[-32:])


def _nx_link_alive(u, timeout=6):

    try:
        req = urllib.request.Request(u, headers={"User-Agent": "okhttp/4.12.0",
                                                 "Range": "bytes=0-63"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            head = r.read(48)
            ct = (r.headers.get("Content-Type") or "").lower()
            if r.status not in (200, 206):
                return False
            if "text" in ct and b'"' not in head[:20]:
                return False          
            return True
    except urllib.error.HTTPError:
        return False                  
    except Exception:
        return True                   


_NX_PROXY_POOL = []
_NX_PROXY_AT = 0.0


def _nx_proxies(refresh=False):

    global _NX_PROXY_POOL, _NX_PROXY_AT
    if not refresh and _NX_PROXY_POOL and time.time() - _NX_PROXY_AT < 600:
        return _NX_PROXY_POOL
    pool = []
    try:
        req = urllib.request.Request(
            "https://proxylist.geonode.com/api/proxy-list?country=CN&protocols=http%2Chttps"
            "&limit=40&page=1&sort_by=lastChecked&sort_type=desc",
            headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            for it in (json.loads(r.read().decode("utf-8", "replace")).get("data") or []):
                if it.get("ip") and it.get("port"):
                    pool.append("%s:%s" % (it["ip"], it["port"]))
    except Exception:
        pass
    _NX_PROXY_POOL = pool
    _NX_PROXY_AT = time.time()
    return pool


_NX_LAST_ERR = ['']


_NX_FAIL_UNTIL = {}


def _nx_resolve(src_url, budget=12):

    traces = []
    if not src_url:
        _NX_LAST_ERR[0] = '空URL'
        return ''
    cool = _NX_FAIL_UNTIL.get(src_url, 0)
    if cool > time.time():
        _NX_LAST_ERR[0] = '冷却中(fys限流防护)，%d秒后可重试' % int(cool - time.time())
        return ''
    if len(_NX_FAIL_UNTIL) > 100:
        for k in list(_NX_FAIL_UNTIL)[:50]:
            _NX_FAIL_UNTIL.pop(k, None)
    deadline = time.time() + budget
    for api in _NX_PARSE_APIS:
        for pid in _NX_PIDS:
            if time.time() >= deadline:
                _NX_LAST_ERR[0] = ' | '.join(traces)[:180]
                return ''
            target = api + urllib.parse.quote(src_url, safe="!'()*") + "&parsesId=%d" % pid
            verdict = ''
            for attempt in (0, 1):
                try:
                    req = urllib.request.Request(target, headers={"User-Agent": "okhttp/4.12.0",
                                                                  "Accept-Encoding": "identity"})
                    with urllib.request.urlopen(req, timeout=8) as r:
                        body = r.read().decode("utf-8", "ignore")
                    body = body.strip()
                    if not body or body.startswith("<"):
                        verdict = 'WAF/空'
                    else:
                        got = _yt_resolve(body)
                        if got and got.startswith("http") and not any(
                                k in got for k in ("ym4kjx", "lyyytv.cn", "lyyytw.cn")):
                            return got
                        verdict = '回显' if got else body[:30]
                except urllib.error.HTTPError as e:
                    verdict = 'HTTP%d' % e.code
                    if e.code in (403, 429, 501, 502, 503):
                        traces.append('%s%d=%s(被限流,停手)' % (api.split('/')[2][:3], pid, verdict))
                        _NX_LAST_ERR[0] = ' | '.join(traces)[:180]
                        return ''
                except Exception as e:
                    verdict = '%s' % type(e).__name__
                if verdict != 'WAF/空' and not verdict.startswith('HTTP') and attempt == 0 and pid == _NX_PIDS[0]:
                    time.sleep(1.2)      
                    continue
                break
            traces.append('%s%d=%s' % (api.split('/')[2][:3], pid, verdict))
 
    prox_at = time.time()
    for px in _nx_proxies()[:6]:
        if time.time() - prox_at > 20:        
            traces.append('proxy=超时收尾')
            break
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler(
                {"http": "http://" + px, "https": "http://" + px}))
            req = urllib.request.Request(target, headers={"User-Agent": "okhttp/4.12.0",
                                                          "Accept-Encoding": "identity"})
            with opener.open(req, timeout=6) as r:
                body = r.read().decode("utf-8", "ignore").strip()
            if not body or body.startswith("<"):
                traces.append("proxy%s=空" % px.split(":")[1][-2:])
                continue
            got = _yt_resolve(body)
            if got and got.startswith("http") and not any(
                    k in got for k in ("ym4kjx", "lyyytv.cn", "lyyytw.cn")):
                return got
            traces.append("proxy%s=拒" % px.split(":")[1][-2:])
        except Exception:
            traces.append("proxy%s=死" % px.split(":")[1][-2:])
            continue
    _NX_FAIL_UNTIL[src_url] = time.time() + 90
    _NX_LAST_ERR[0] = ' | '.join(traces)[:180]
    return ''


def _yt_bust(raw):

    sep = '&' if '?' in raw else '?'
    return '%s%sv=%d' % (raw, sep, int(time.time() * 1000))


def _yt_parse(url, budget=12):

    if not url:
        return ''
    deadline = time.time() + budget
    now = time.time()
    for idx, (bi, pid) in enumerate(YT_PARSE_COMBOS):
        if bi >= len(YT_PARSE_APIS) or time.time() >= deadline:
            continue
        base = YT_PARSE_APIS[bi]
        host = base.split('/')[2]
        if _YT_dead_pids.get((host, pid), 0) > now:
            continue
        src = _yt_bust(url) if idx == len(YT_PARSE_COMBOS) - 1 else url
        target = '%s%s&parsesId=%d' % (base, urllib.parse.quote(src, safe="!'()*"), pid)
        left = deadline - time.time()
        if left <= 0:
            break
        st, body = _yt_http(target, timeout=max(3, min(12, left)))
        if st != 200 or not body:
            continue
        s = body.lstrip()
        if s[:1] == '<':          
            _YT_dead_pids[(host, pid)] = time.time() + _YT_dead_ttl
            continue
        if s[:1] == '{':
            try:
                data = json.loads(s)
            except Exception:
                continue
            got = _yt_resolve(body)
            if got:
                return got
            try:
                code = int(data.get('code'))
            except Exception:
                code = -1
            if code not in (1, 200):
                continue          
            continue
        got = _yt_resolve(body)
        if got:
            return got
    return ''


def _yt_play_headers(url):
    hdrs = dict(YT_PLAYER_HEADERS)
    try:
        host = (urllib.parse.urlparse(url or '').hostname or '').lower()
    except Exception:
        host = ''
    if 'bilivideo.com' in host or 'bilivideo.cn' in host or 'hdslb.com' in host:
        hdrs['User-Agent'] = YT_DESKTOP_UA
        hdrs['Referer'] = 'https://www.bilibili.com/'
    elif 'youku.com' in host:
        hdrs['Referer'] = 'https://v.youku.com/'
    return hdrs


class Spider(BaseSpider):
    """TVBox / 影视仓 爬虫接口实现"""

    # 首页手写分类：tid = 影探 CMS 分类 id（"home" = 推荐位）
    HOME_CATS = [
        ("home", "推荐"),
        ("1", "最新电影"),
        ("21", "热播国剧"),
        ("3", "新外语片"),
        ("25", "欧美剧"),
        ("56", "韩剧"),
        ("28", "港台剧"),
        ("30", "好莱坞"),
        ("23", "国漫"),
        ("24", "国综"),
        ("29", "少儿动画"),
        ("22", "短剧"),
        ("46", "恐怖片"),
        ("55", "纪录片"),
    ]
    HOSTS = ["https://stobox.netlify.app", "https://stobox.qzz.io", "https://stobox.dpdns.org"]
    # 首页推荐用词（混合剧集/电影/综艺，别都挤在剧集里）
    HOME_KEYS = ['庆余年', '哪吒', '唐诡', '奔跑吧']
    # 兜底首页片单（实测有网盘线路）
    FALLBACK_HOME = [
        ('1608', '庆余年第二季', '4K 全剧集'),
        ('4044', '庆余年第一季', '4K 全剧集'),
        ('4347', '哪吒之魔童降世', '4K'),
        ('64915', '哪吒传奇', '4K 全剧集'),
        ('8875', '青少年哪吒', '4K修复'),
        ('47102', '哪吒之魔童闹海', '4K HDR'),
        ('78294', '我的哪吒与变形金刚', '4K 更新03集'),
        ('2448', '我是哪吒2之英雄归来', '4K'),
    ]
    # 首页分类 = 热门剧名关键词（小影是按片名检索的源，用「电影/电视剧」这类词会搜到一堆颁奖典礼）
    CLASSES = [
        ("庆余年", "庆余年"),
        ("漫长的季节", "漫长的季节"),
        ("甄嬛传", "甄嬛传"),
        ("山海情", "山海情"),
        ("唐诡", "唐诡"),
        ("哪吒", "哪吒"),
        ("斗罗大陆", "斗罗大陆"),
        ("奔跑吧", "奔跑吧"),
    ]

    def init(self, extend=""):
        cfg = {}
        try:
            for kv in (extend or "").split('&'):
                if '=' in kv:
                    k, v = kv.split('=', 1)
                    cfg[k.strip().lower()] = urllib.parse.unquote(v.strip())
        except Exception:
            cfg = {}
        self.hosts = list(self.HOSTS)
        # 影探（只取非网盘网页线路）
        self.yt_host = (cfg.get('ythost') or YT_CMS_HOST).rstrip('/')
        self.yt_budget = int(cfg.get('ytbudget') or 12)
        # 是否把「小影自己的」流媒体线（腾讯/爱奇艺…，上游 69mini 502）也放出来
        self.showstream = str(cfg.get('showstream') or '').lower() in ('1', 'true', 'yes')

        self._bad_lines = _SHARED_CACHE['bad_lines']   # 线路 -> 最近失败时间戳
        self._bad_urls = _SHARED_CACHE['bad_urls']     # 播放地址 -> 最近失败时间戳
        self._url_ok = _SHARED_CACHE['url_ok']         # 播放地址 -> 最近探测成功时间戳
        self._detail_cache = _SHARED_CACHE['detail']   # mediaId -> (时间戳, 详情)
        self._pan_cache = _SHARED_CACHE['pan']         # mediaId -> (时间戳, 是否有网盘线)
        self._home_cache = _SHARED_CACHE['home']       # 首页推荐 -> (时间戳, 列表)
        self._url_cache = {}        # (mediaId, 线路, 集) -> (时间戳, 取源结果)
        self._yt_cache = {}         # 源地址 -> (时间戳, 解析出的直链)
        self._yt_line_cache = {}    # mediaId -> (时间戳, 影探网页线路)
        self._home_lock = threading.Lock()

    def user(self):
        """登录后的账号信息（uid/昵称/有效期），便于排查账号问题"""
        p = getattr(self.client, 'profile', None) or {}
        if not p:
            return None
        return {'uid': p.get('id'), 'username': p.get('username'),
                'activeDays': p.get('activeDays'),
                'activityEndDate': p.get('activityEndDate'),
                'balance': p.get('passportBalance')}

    def _mk(self, host):
        return SparkleClient(host=host, account=self.account, password=self.password,
                             device_id=self.device)

    def homeVideoContent(self):
        # T3 首页推荐：影探 CMS 推荐位 → 小影关键词片单
        try:
            vods = self._yt_home_vods()
            if vods:
                return {'list': vods}
        except Exception:
            pass
        try:
            return {'list': self._home_list()}
        except Exception:
            return {'list': []}

    def homeContent(self, filter):
        """首页：分类 + 筛选（推荐位见 homeVideoContent）"""
        # 手写主分类（精选影探 CMS 分类，海报 65% 有效率，远好于豆瓣图床全灭）
        vlist = [{'type_id': tid, 'type_name': name} for tid, name in self.HOME_CATS]
        # 筛选器：从影探 nav 的 type_extend 还原（类型/地区/年份/排序），对齐影探4K.py
        filters = {}
        try:
            hit = _SHARED_CACHE['yt_home'].get('nav_raw')
            raw = hit[1] if (hit and hit[0] > time.time()) else None
            if raw is None:
                self._yt_nav()
                hit = _SHARED_CACHE['yt_home'].get('nav_raw')
                raw = hit[1] if hit else []
            FNAMES = {'class': '类型', 'area': '地区', 'lang': '语言', 'year': '年份',
                      'letter': '字母', 'by': '排序'}
            my_tids = [c['type_id'] for c in vlist]
            for item in raw:
                try:
                    tid = str(item.get('type_id'))
                except Exception:
                    continue
                if tid not in my_tids:
                    continue
                ext = item.get('type_extend') or {}
                if isinstance(ext, str):
                    try:
                        ext = json.loads(ext)
                    except Exception:
                        ext = {}
                groups = []
                for k, disp in FNAMES.items():
                    vals = []
                    for x in str(ext.get(k) or '').split(','):
                        x = x.strip()
                        if x and x not in vals:
                            vals.append(x)
                    if vals:
                        groups.append({'key': k, 'name': disp, 'init': '',
                                       'value': [{'n': '全部', 'v': ''}] +
                                               [{'n': v, 'v': v} for v in vals]})
                if groups:
                    filters[tid] = groups
        except Exception:
            filters = {}
        return {'class': vlist, 'filters': filters}

    def getHomeContent(self):
        # 兼容旧版影视仓（部分 fork 调 getHomeContent）：结构同上，附带推荐位
        res = self.homeContent(True)
        try:
            res['list'] = self._yt_home_vods() or self._home_list()
        except Exception:
            res['list'] = []
        return res

    def categoryContent(self, tid, pg, filter, extend):
        pg = int(pg or 1)
        # 推荐位：影探 CMS index_video（首页第一屏同款）
        if str(tid) == 'home':
            try:
                vods = self._yt_home_vods()
                if vods:
                    return {'list': vods, 'page': 1, 'pagecount': 1,
                            'limit': len(vods), 'total': len(vods)}
            except Exception:
                pass
        # 影探 CMS 分类（首页导航进来的数字 id ）：真分类列表
        if str(tid).isdigit():
            try:
                data = self._yt_cms('video', {'tid': str(tid), 'pg': str(pg), 'limit': '18'})
                lst = data.get('list') or []
                if lst:
                    out = []
                    for it in lst:
                        out.append({'vod_id': str(it.get('vod_id') or ''),
                                    'vod_name': it.get('vod_name') or '',
                                    'vod_pic': it.get('vod_pic') or '',
                                    'vod_remarks': it.get('vod_remarks') or '',
                                    'vod_score': it.get('vod_score') or '',
                                    'vod_year': it.get('vod_year') or '',
                                    'vod_content': it.get('vod_content') or ''})
                    pc = data.get('pagecount') or 999
                    try:
                        pc = int(pc)
                    except Exception:
                        pc = 999
                    return {'list': out, 'page': pg, 'pagecount': pc,
                            'limit': len(out), 'total': 999999}
            except Exception:
                pass
        # 非 CMS 分类 id：走 CMS 搜索兜底
        try:
            data = self._yt_cms('search', {'text': str(tid), 'pg': str(pg)})
            out = [{'vod_id': str(it.get('vod_id') or ''),
                    'vod_name': it.get('vod_name') or '',
                    'vod_pic': it.get('vod_pic') or '',
                    'vod_remarks': it.get('vod_remarks') or ''}
                   for it in (data.get('list') or [])]
            more = len(out) >= 18
            return {'list': out, 'page': pg,
                    'pagecount': (pg + 1) if more else pg,
                    'limit': len(out), 'total': 999999}
        except Exception:
            return {'list': [], 'page': pg, 'pagecount': pg, 'limit': 0, 'total': 0}

    def searchContent(self, key, quick, pg="1"):
        """纯 CMS 搜索"""
        pg = int(pg or 1)
        try:
            data = self._yt_cms('search', {'text': str(key), 'pg': str(pg)})
            out = [{'vod_id': str(it.get('vod_id') or ''),
                    'vod_name': it.get('vod_name') or '',
                    'vod_pic': it.get('vod_pic') or '',
                    'vod_remarks': it.get('vod_remarks') or ''}
                   for it in (data.get('list') or [])]
            more = len(out) >= 18
            return {'list': out, 'page': pg,
                    'pagecount': (pg + 1) if more else pg,
                    'limit': len(out), 'total': 999999}
        except Exception:
            return {'list': []}

    @staticmethod
    def _vod(item):
        title = item.get('title') or ''
        remark = item.get('remarks') or item.get('subtitle') or ''
        if item.get('_pan') == '0':
            remark = (remark + ' ·暂无网盘线').strip()
        pic = item.get('coverUrl') or item.get('imageUrl') or ''
        year = item.get('yearLabel') or ''
        m = re.search(r'(19|20)\d{2}', year)
        year = m.group(0) if m else ''
        return {
            'vod_id': str(item.get('mediaId') or ''),
            'vod_name': title,
            'vod_pic': pic,
            'vod_remarks': remark,
            'vod_score': item.get('score') or '',
            'vod_year': year,
            'vod_area': item.get('regionLabel') or item.get('typeName') or '',
            'vod_actor': '',
            'vod_director': '',
            'vod_content': item.get('description') or '',
            'vod_play_from': '',
            'vod_play_url': '',
        }

    def detailContent(self, ids):
        """纯 CMS 详情：网盘云盘直链线 + 网页解析线（无账号、无本地代理、直链直通）"""
        if not ids:
            return {'list': []}
        media_id = str(ids[0]).split('#')[0].split('|')[0]
        title, pic, content = '', '', ''
        try:
            d = (self._yt_cms('video_detail', {'id': media_id}).get('data') or {})
            title = d.get('vod_name') or ''
            pic = d.get('vod_pic') or ''
            content = d.get('vod_content') or ''
        except Exception:
            pass
        rows = []
        try:
            for name, code, eps in self._yt_web_lines(media_id, title):
                nx_parts, web_parts = [], []
                for etitle, src_url in eps:
                    safe = re.sub(r'[#\$|]', ' ', etitle or '').strip() or '正片'
                    nx_src = _nx_src(src_url)
                    if nx_src:
                        nx_parts.append('%s$%s' % (safe, _enc_play('nx', nx_src)))
                    else:
                        web_parts.append('%s$%s' % (safe, _enc_play('yt', code, src_url)))
                if nx_parts:
                    rows.append((1, name, '#'.join(nx_parts), '直链'))
                if web_parts:
                    rows.append((20, name, '#'.join(web_parts), '影探'))
        except Exception:
            pass
        if not rows:
            return {'list': []}
        rows.sort(key=lambda x: x[0])
        names = [r[1] for r in rows]
        play_from, play_url = [], []
        for _prio, name, eps, tag in rows:
            if names.count(name) > 1:
                name = '%s·%s' % (name, tag)
            play_from.append(name)
            play_url.append(eps)
        return {'list': [{'vod_id': media_id, 'vod_name': title or '未知影片',
                          'vod_pic': pic, 'vod_content': content,
                          'vod_play_from': '$$$'.join(play_from),
                          'vod_play_url': '$$$'.join(play_url)}]}

    # ---------------- 影探：只取非网盘网页线路 ----------------
    def _yt_cms(self, path, params=None, timeout=12):
        """影探 CMS 通用 GET（nav/index_video/video/search/video_detail 共用）"""
        url = '%s/api.php/app/%s?token=' % (self.yt_host, path)
        if params:
            url += '&' + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={'User-Agent': 'okhttp/4.12.0'})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode('utf-8', 'ignore'))
        if str(data.get('code')) not in ('1', '200'):
            raise ValueError('yt cms code=%s' % data.get('code'))
        return data

    def _yt_nav(self):
        """影探分类导航（缓存 6h）；失败返回 [] 由调用方兜底"""
        hit = _SHARED_CACHE['yt_home'].get('nav')
        if hit and hit[0] > time.time():
            return hit[1]
        data = self._yt_cms('nav')
        classes = []
        for c in (data.get('list') or []):
            try:
                tid = str(c.get('type_id'))
                name = str(c.get('type_name') or '').strip()
            except Exception:
                continue
            # 碎片分组（"②""③""①"这种纯符号名）是站方把大类拆成的并行分组，内容同类，隐藏
            if tid and name and not re.fullmatch(r'[①②③④⑤⑥⑦⑧⑨⑩]+', name):
                classes.append({'type_id': tid, 'type_name': name})
        if classes:
            _SHARED_CACHE['yt_home']['nav'] = (time.time() + 21600, classes)
            _SHARED_CACHE['yt_home']['nav_raw'] = (time.time() + 21600, data.get('list') or [])
        return classes

    def _yt_home_vods(self, limit=40):
        """影探推荐位（index_video 各组混排，缓存 30 分钟）"""
        hit = _SHARED_CACHE['yt_home'].get('index')
        if hit and hit[0] > time.time():
            return hit[1]
        data = self._yt_cms('index_video')
        vods, seen = [], set()
        for g in (data.get('list') or []):
            for it in ((g or {}).get('vlist') or []):
                vid = str(it.get('vod_id') or '')
                if not vid or vid in seen:
                    continue
                seen.add(vid)
                vods.append({'vod_id': vid,
                             'vod_name': it.get('vod_name') or '',
                             'vod_pic': it.get('vod_pic') or '',
                             'vod_remarks': it.get('vod_remarks') or ''})
                if len(vods) >= limit:
                    break
            if len(vods) >= limit:
                break
        if vods:
            _SHARED_CACHE['yt_home']['index'] = (time.time() + 1800, vods)
        return vods

    def _yt_cms_detail(self, vid):
        # 影探 CMS 详情 -> [(线路名, code, [(集名, 地址), ...]), ...]
        # 只保留网页线路；网盘路由（/d/file/、/d/ty/…）的线一律丢弃（站方后端已死）
        if not vid:
            return []
        url = '%s/api.php/app/video_detail?id=%s&token=' % (self.yt_host, vid)
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'okhttp/4.12.0'})
            with urllib.request.urlopen(req, timeout=12) as r:
                data = json.loads(r.read().decode('utf-8', 'ignore'))
        except Exception:
            return []
        d = data.get('data')
        if not isinstance(d, dict):
            return []
        players = d.get('vod_url_with_player')
        names = str(d.get('vod_play_from') or '').split('$$$')
        if isinstance(players, list):
            sources = players
        else:
            sources = [{'name': names[i] if i < len(names) else '', 'url': u}
                       for i, u in enumerate(str(d.get('vod_play_url') or '').split('$$$'))]
        out = []
        for idx, s in enumerate(sources):
            if not isinstance(s, dict):
                continue
            code = str(s.get('code') or '')
            name = str(s.get('name') or '') or (names[idx] if idx < len(names) else '') or code
            eps = []
            for entry in str(s.get('url') or '').split('#'):
                sep = entry.find('$')
                if sep <= 0:
                    continue
                t = entry[:sep].strip()
                u = entry[sep + 1:].strip()
                if not u:
                    continue
                low = u.lower()
                if '/d/ty/' in low or re.search(r'/d/\d+/file/', low):
                    continue          # ty 路由解析口不认，丢；/d/file/ 网盘线保留走免登
                eps.append((t, u))
            if not eps:
                continue
            out.append((name, code, eps))
        return out

    def _yt_web_lines(self, media_id, title=''):
        # 取同片的非网盘网页线路，带 10 分钟缓存
        key = str(media_id)
        hit = self._yt_line_cache.get(key)
        if hit and time.time() - hit[0] < 600:
            return hit[1]
        lines = self._yt_cms_detail(key)
        if not lines and title:
            try:
                q = urllib.parse.quote(title, safe='')
                req = urllib.request.Request(
                    '%s/api.php/app/search?text=%s&pg=1&token=' % (self.yt_host, q),
                    headers={'User-Agent': 'okhttp/4.12.0'})
                with urllib.request.urlopen(req, timeout=12) as r:
                    sd = json.loads(r.read().decode('utf-8', 'ignore'))
                for it in (sd.get('list') or [])[:3]:
                    lines = self._yt_cms_detail(str(it.get('vod_id') or ''))
                    if lines:
                        break
            except Exception:
                pass
        self._yt_line_cache[key] = (time.time(), lines); _cap_cache(self._yt_line_cache)
        return lines

    def _yt_play(self, code, src):
        # 影探网页线路：解析口解出完整正片直链
        original = _fix_url(src)
        now = time.time()
        cached = self._yt_cache.get(original)
        if cached and cached[0] > now:
            return {'parse': 0, 'playUrl': '', 'url': cached[1],
                    'header': _yt_play_headers(cached[1])}
        if _YT_fail_cache.get(original, 0) > now:
            return {'parse': 0, 'url': '', 'header': dict(YT_PLAYER_HEADERS)}
        resolved = _yt_parse(original, self.yt_budget)
        if not resolved:
            _YT_fail_cache[original] = time.time() + 120
            if len(_YT_fail_cache) > 64:
                for k in list(_YT_fail_cache)[:32]:
                    _YT_fail_cache.pop(k, None)
            return {'parse': 0, 'url': '', 'header': dict(YT_PLAYER_HEADERS)}
        resolved = _fix_url(resolved)
        self._yt_cache[original] = (now + 180, resolved); _cap_cache(self._yt_cache)
        return {'parse': 0, 'playUrl': '', 'url': resolved,
                'header': _yt_play_headers(resolved)}

    def playerContent(self, flag, id, vipFlags):
        parts = _dec_play(id)
        if parts and parts[0] == 'nx' and len(parts) >= 2:
            # 直链：现取现播（缓存 10 分钟；签名链过期后重点自动重换）
            src_url = parts[1]
            now = time.time()
            hit = self._nx_cache.get(src_url) if hasattr(self, '_nx_cache') else None
            if not (hit and hit[0] > now):
                got = ''
                for att in range(2):                 # 坏链自动重换一次（解析口偶发坏 fid）
                    got = _nx_resolve(src_url)
                    if got and _nx_link_alive(got):
                        break
                    got = ''
                    if att == 0:
                        time.sleep(1.0)
                if not got:
                    return {'parse': 0, 'url': '', 'msg': '换链失败：%s' % (_NX_LAST_ERR[0] or '解析口无响应')}
                if not hasattr(self, '_nx_cache'):
                    self._nx_cache = {}
                self._nx_cache[src_url] = (now + 600, got)
                if len(self._nx_cache) > 200:
                    for k in list(self._nx_cache)[:100]:
                        self._nx_cache.pop(k, None)
                hit = self._nx_cache[src_url]
            return {'parse': 0, 'url': hit[1],
                    'header': {'User-Agent': 'okhttp/4.12.0', 'Accept': '*/*'}}
        if parts and parts[0] == 'yt' and len(parts) >= 3:
            return self._yt_play(parts[1], parts[2])
        return {'parse': 0, 'url': '', 'msg': '未知播放地址'}

    def isVideoFormat(self, url):
        return True

    def isChinese(self, html):
        return True


if __name__ == '__main__':
    import sys
    sp = Spider()
    sp.init('')
    key = sys.argv[1] if len(sys.argv) > 1 else '庆余年'
    r = sp.searchContent(key, False, '1')
    for v in r['list'][:8]:
        print(v['vod_id'], v['vod_name'])

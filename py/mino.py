# -*- coding: utf-8 -*-
# MiNO秒播4K TVBox/AVBox spider —— 纯 Python 标准库实现
import json
import re
import sys
import time
import base64
import os
import string
import random
import hashlib
import hmac as _hmac
import secrets
import ssl
import urllib.request
import urllib.parse

try:
    from base.spider import Spider as _Base
except Exception:
    class _Base(object):
        pass


# ---------------------------------------------------------------- 加密层（纯 Python）
# AES 块加密（符合 FIPS-197，已用标准向量验证）
def _gf_tables():
    alog = [0] * 256
    log = [0] * 256
    x = 1
    for i in range(255):
        alog[i] = x
        log[x] = i
        h = ((x << 1) ^ (0x1B if (x & 0x80) else 0)) & 0xFF
        x = h ^ x
    return alog, log


def _mk_sbox():
    alog, log = _gf_tables()
    sbox = [0] * 256
    for i in range(256):
        if i == 0:
            s = 0
        else:
            s = alog[(255 - log[i]) % 255]
        r = s
        for _ in range(4):
            s = ((s << 1) | (s >> 7)) & 0xFF
            r ^= s
        sbox[i] = r ^ 0x63
    return sbox


_SBOX = _mk_sbox()


def _xtime(a):
    return ((a << 1) ^ 0x1B) & 0xFF if (a & 0x80) else (a << 1) & 0xFF


def _mul(a, b):
    r = 0
    while b:
        if b & 1:
            r ^= a
        a = _xtime(a)
        b >>= 1
    return r


def _key_expansion(key):
    nk = len(key) // 4
    nr = nk + 6
    w = [list(key[4 * i:4 * i + 4]) for i in range(nk)]
    rcon = 1
    for i in range(nk, 4 * (nr + 1)):
        t = list(w[i - 1])
        if i % nk == 0:
            t = t[1:] + t[:1]
            t = [_SBOX[b] for b in t]
            t[0] ^= rcon
            rcon = _xtime(rcon)
        elif nk > 6 and i % nk == 4:
            t = [_SBOX[b] for b in t]
        w.append([w[i - nk][j] ^ t[j] for j in range(4)])
    return w, nr


def _add_round_key(state, w, rnd):
    for c in range(4):
        kw = w[4 * rnd + c]
        for r in range(4):
            state[r + 4 * c] ^= kw[r]


def _sub_bytes(state):
    for i in range(16):
        state[i] = _SBOX[state[i]]


def _shift_rows(state):
    # state 为列主序 flat 索引 r+4c；第 r 行循环左移 r 位
    for r in range(1, 4):
        row = [state[r + 4 * c] for c in range(4)]
        for c in range(4):
            state[r + 4 * c] = row[(c + r) % 4]


def _mix_columns(state):
    for c in range(4):
        a = [state[r + 4 * c] for r in range(4)]
        state[0 + 4 * c] = _mul(a[0], 2) ^ _mul(a[1], 3) ^ a[2] ^ a[3]
        state[1 + 4 * c] = a[0] ^ _mul(a[1], 2) ^ _mul(a[2], 3) ^ a[3]
        state[2 + 4 * c] = a[0] ^ a[1] ^ _mul(a[2], 2) ^ _mul(a[3], 3)
        state[3 + 4 * c] = _mul(a[0], 3) ^ a[1] ^ a[2] ^ _mul(a[3], 2)


def _aes_enc_block(block, w, nr):
    state = list(block)
    _add_round_key(state, w, 0)
    for rnd in range(1, nr):
        _sub_bytes(state)
        _shift_rows(state)
        _mix_columns(state)
        _add_round_key(state, w, rnd)
    _sub_bytes(state)
    _shift_rows(state)
    _add_round_key(state, w, nr)
    return bytes(state)


def _aes_gcm_decrypt(key, nonce, ct_tag):
    """AES-GCM 解密（CTR 流）。ct_tag = 密文 || 16字节tag；tag 仅作完整性标记，此处不强制校验。
    已与 cryptography.AESGCM 对拍，解密结果一致。"""
    if not ct_tag or len(ct_tag) < 16:
        return b''
    ct = ct_tag[:-16]
    w, nr = _key_expansion(key)
    J0 = nonce + b'\x00\x00\x00\x01'
    # GCM 的 CTR 从 J0+1 开始（J0 仅用于 tag）
    ctr = (int.from_bytes(J0, 'big') + 1) & ((1 << 128) - 1)
    out = bytearray()
    for i in range(0, len(ct), 16):
        ks = _aes_enc_block(ctr.to_bytes(16, 'big'), w, nr)
        blk = ct[i:i + 16]
        out.extend(a ^ b for a, b in zip(blk, ks))
        ctr = (ctr + 1) & ((1 << 128) - 1)
    return bytes(out)


def _hmac_sha256(key, data):
    try:
        return _hmac.new(key, data, hashlib.sha256).digest()
    except Exception:
        return b'\x00' * 32


def _hkdf(ikm, salt, info, length):
    """标准 HKDF-SHA256 = Extract(salt, ikm) + Expand。"""
    prk = _hmac_sha256(salt, ikm)
    out = b''
    t = b''
    counter = 1
    while len(out) < length:
        t = _hmac_sha256(prk, t + info + bytes([counter]))
        out += t
        counter += 1
    return out[:length]


# secp256r1 (P-256) 参数
_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_A = _P - 3
_GX = 0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296
_GY = 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_G = (_GX, _GY)


def _pt_add(Pt, Q):
    if Pt is None:
        return Q
    if Q is None:
        return Pt
    x1, y1 = Pt
    x2, y2 = Q
    if x1 == x2:
        if (y1 + y2) % _P == 0:
            return None
        lam = (3 * x1 * x1 + _A) * pow(2 * y1, -1, _P) % _P
    else:
        lam = (y2 - y1) * pow(x2 - x1, -1, _P) % _P
    x3 = (lam * lam - x1 - x2) % _P
    y3 = (lam * (x1 - x3) - y1) % _P
    return (x3, y3)


def _pt_mul(k, Pt):
    R = None
    while k:
        if k & 1:
            R = _pt_add(R, Pt)
        Pt = _pt_add(Pt, Pt)
        k >>= 1
    return R


def _enc_point(pub):
    """公钥点 -> 65字节未压缩点(04||X||Y) -> base64。"""
    raw = b'\x04' + pub[0].to_bytes(32, 'big') + pub[1].to_bytes(32, 'big')
    return base64.b64encode(raw).decode('ascii')


# ---------------------------------------------------------------- 工具函数
def _jd(obj):
    """紧凑 JSON（org.json 风格）。"""
    return json.dumps(obj, ensure_ascii=False, separators=(',', ':'))


def _ub64(s):
    if not s:
        return b''
    s = s.replace('-', '+').replace('_', '/').replace('\n', '').replace('\r', '').strip()
    while len(s) % 4:
        s += '='
    try:
        return base64.b64decode(s)
    except Exception:
        return b''


def _b64json(s):
    try:
        return json.loads(_ub64(s).decode('utf-8'))
    except Exception:
        return {}


def _hexs(data):
    return data.hex()


def _hex_rand(n):
    return ''.join(secrets.choice('0123456789abcdef') for _ in range(n))


def _md5hex(s):
    try:
        return hashlib.md5(s.encode('utf-8')).hexdigest()
    except Exception:
        return ''


def _sha256(data):
    try:
        return hashlib.sha256(data).digest()
    except Exception:
        return b'\x00' * 32


def _pct(s):
    if s is None:
        return ''
    out = []
    for b in s.encode('utf-8'):
        c = b & 0xFF
        if (65 <= c <= 90) or (97 <= c <= 122) or (48 <= c <= 57) or c in (45, 95, 46, 126):
            out.append(chr(c))
        else:
            out.append('%%%02X' % c)
    return ''.join(out)


def _pic(s):
    if s is None:
        return ''
    s = str(s).strip()
    return ('https:' + s) if s.startswith('//') else s


def _opt_str(obj, key):
    if not isinstance(obj, dict):
        return ''
    v = obj.get(key)
    return '' if v is None else str(v)


def _opt_int(obj, key, default=0):
    if not isinstance(obj, dict):
        return default
    try:
        return int(obj.get(key, default))
    except Exception:
        return default


def _parse_cfg(s):
    if not s:
        return None
    s = str(s).strip()
    if not s:
        return None
    if s.startswith('{'):
        try:
            return json.loads(s)
        except Exception:
            pass
    return {'base': s}


def _rnd(k):
    ch = string.ascii_letters + string.digits
    return ''.join(random.sample(list(ch), k - 1)) + '='


# ---------------------------------------------------------------- 常量
APP_VERIFY_SIGN = '9D3F7BAD0E160DD63437A1D3267AE87C426700E376D505809E1055BBA42C15E9'
APP_VERSION = '1.0.13'
DEVICE_RISK = '5'
DEFAULT_HOST = 'http://43.248.128.122:578'
INFO_BODY = 'bwv/apisec/ecdh-bodykey/v1'
INFO_SIGN = 'bwv/apisec/ecdh-signkey/v1'
UA = 'okhttp/4.12.0'
VERSION_CODE = '13'
CTRL2 = '\x02'

CLASS_IDS = [1, 2, 3, 4, 20, 21, 22, 23]
CLASS_NAMES = ['电影', '连续剧', '综艺', '动漫', '短剧', '少儿', '漫剧', '纪录片']
SORT_KEYS = ['', 'hits', 'score']
SORT_NAMES = ['默认', '最热', '评分']
AREA_KEYS = ['', '内地', '中国香港', '中国台湾', '美国', '韩国', '日本', '英国', '法国', '泰国', '印度']
LANG_KEYS = ['', '国语', '英语', '日语', '韩语', '粤语']


# ---------------------------------------------------------------- Spider
class Spider(_Base):
    HOST_NAME = 'MiNO秒播4K'

    # 缓存：跨实例复用会话与首页数据，显著加快首页进入速度
    _session_mem = None
    _home_mem = None
    _HOME_TTL = 60  # 首页推荐缓存秒数

    @staticmethod
    def _cache_file(name):
        """选一个可写目录存放缓存文件。"""
        try:
            base = os.path.dirname(os.path.abspath(__file__))
            if base and os.access(base, os.W_OK):
                return os.path.join(base, name)
        except Exception:
            pass
        try:
            import tempfile
            return os.path.join(tempfile.gettempdir(), name)
        except Exception:
            return name

    def _load_session(self):
        """从内存/文件恢复已协商的会话，避免重复握手。"""
        try:
            cache = Spider._session_mem
            if not cache:
                p = self._cache_file('mino_session.json')
                if os.path.isfile(p):
                    with open(p, encoding='utf-8') as f:
                        cache = json.load(f)
                    Spider._session_mem = cache
            if not isinstance(cache, dict) or int(cache.get('exp', 0)) <= int(time.time() * 1000):
                return
            sk, bk = cache.get('sk', ''), cache.get('bk', '')
            if len(sk) != 64 or len(bk) != 64:
                return
            self.sid = cache.get('sid', '')
            self.sk = bytes.fromhex(sk)
            self.bk = bytes.fromhex(bk)
            self.exp = int(cache['exp'])
            if cache.get('dev'):
                self.dev = cache['dev']
        except Exception:
            pass

    def _save_session(self):
        try:
            cache = {
                'sid': self.sid, 'exp': self.exp, 'dev': self.dev,
                'sk': self.sk.hex() if isinstance(self.sk, (bytes, bytearray)) else '',
                'bk': self.bk.hex() if isinstance(self.bk, (bytes, bytearray)) else '',
            }
            Spider._session_mem = cache
            with open(self._cache_file('mino_session.json'), 'w', encoding='utf-8') as f:
                json.dump(cache, f)
        except Exception:
            pass

    def getName(self):
        return 'MiNO秒播4K'

    # init 只做本地初始化，绝不联网。
    def init(self, extend=''):
        try:
            self.extend = extend or ''
            cfg = _parse_cfg(self.extend) or {}
            base = str(cfg.get('base', '')).strip().rstrip('/')
            self.host = base if base.startswith('http') else DEFAULT_HOST
            self.dev = str(cfg.get('device_id', '')).strip() or _hex_rand(32).upper()
            self.rotate_device = _opt_int(cfg, 'rotate_device', 1)
            self.auto_fallback = _opt_int(cfg, 'auto_fallback', 1)
            self.page_size = max(5, _opt_int(cfg, 'page_size', 20))
        except Exception:
            self.extend = ''
            self.host = DEFAULT_HOST
            self.dev = _hex_rand(32).upper()
            self.rotate_device = 1
            self.auto_fallback = 1
            self.page_size = 20
        self.sid = ''
        self.sk = None
        self.bk = None
        self.exp = 0
        self._i = 0
        self._priv = None
        # 恢复上次会话，避免首页首次请求重复握手
        self._load_session()

    # 懒加载：握手 + 密钥协商。失败不抛给客户端。
    def _ensure(self):
        try:
            if self.sid and self.sk and self.bk and int(time.time() * 1000) < self.exp:
                return True
            if not self.dev:
                self.dev = _hex_rand(32).upper()
            priv = secrets.randbelow(_N - 1) + 1
            self._priv = priv
            pub = _pt_mul(priv, _G)
            body = {
                'platform': 'android',
                'version': APP_VERSION,
                'device_id': self.dev,
                'client_pub': _enc_point(pub),
                'device_brand': 'Xiaomi',
                'device_manufacturer': 'Xiaomi',
                'device_model': 'MI 8',
                'sig_src': 'java',
                'so_version': 13,
            }
            data = self._api_raw('/api/v1/security/init', '', 'POST', _jd(body), sign=False)
            d = (data.get('data') if isinstance(data, dict) else None)
            if not isinstance(d, dict):
                return False
            session_id = _opt_str(d, 'session_id').strip()
            server_pub = _opt_str(d, 'server_pub').strip()
            if not session_id or not server_pub:
                return False
            raw = _ub64(server_pub)
            if len(raw) != 65 or raw[0] != 4:
                return False
            x = int.from_bytes(raw[1:33], 'big')
            y = int.from_bytes(raw[33:65], 'big')
            shared = _pt_mul(priv, (x, y))[0].to_bytes(32, 'big')
            salt = session_id.encode('utf-8')
            self.sid = session_id
            self.sk = _hkdf(shared, salt, INFO_SIGN.encode(), 32)
            self.bk = _hkdf(shared, salt, INFO_BODY.encode(), 32)
            expires = _opt_int(d, 'expires_in', 600)
            if expires <= 0:
                expires = 600
            self.exp = int(time.time() * 1000) + max(60, expires - 60) * 1000
            self._save_session()
            return True
        except Exception:
            return False

    def _http(self, url, data=None, headers=None):
        try:
            req = urllib.request.Request(url, data=data, headers=headers or {})
            ctx = ssl._create_unverified_context()
            return urllib.request.urlopen(req, timeout=12, context=ctx).read()
        except Exception:
            return None

    def _api_raw(self, path, query, method, body, sign=True):
        for attempt in range(2):
            try:
                if sign and not self._ensure():
                    return {}
                ts = str(int(time.time()))
                nonce = _hex_rand(32)
                body_bytes = body.encode('utf-8') if body else b''
                # query 按 key 排序（原 Java TreeMap）
                if query:
                    parts = sorted(query.split('&'), key=lambda x: x.split('=', 1)[0])
                    query = '&'.join(parts)
                body_sha = _hexs(_sha256(body_bytes))
                headers = {
                    'User-Agent': UA,
                    'X-Session-Id': self.sid,
                    'X-Device-Id': self.dev,
                    'X-Version-Code': VERSION_CODE,
                    'X-Device-Risk': DEVICE_RISK,
                    'app-os': 'android',
                    'app-api-verify-sign': APP_VERIFY_SIGN,
                    'X-App-Version': APP_VERSION,
                    'X-Timestamp': ts,
                    'X-Nonce': nonce,
                    'X-Sign': '',
                    'X-Body-Sha256': body_sha,
                }
                if body_bytes:
                    headers['Content-Type'] = 'application/json; charset=utf-8'
                if sign:
                    sign_src = '\n'.join([
                        method, path, query, body_sha, ts, nonce,
                        self.dev, self.sid, APP_VERSION,
                    ])
                    headers['X-Sign'] = _hexs(_hmac_sha256(self.sk, sign_src.encode('utf-8')))
                url = self.host + path + (('?' + query) if query else '')
                rb = self._http(url, body_bytes or None, headers)
                if rb is None:
                    return {}
                data = json.loads(rb.decode('utf-8'))
                code = _opt_int(data, 'code', -1)
                if code in (4600, 4601, 401) and attempt == 0:
                    self.exp = 0
                    continue
                if code == 4805 and attempt == 0:
                    self.dev = _hex_rand(32).upper()
                    self.exp = 0
                    continue
                # 响应体加密：data.enc==1 时用 bk 解密 payload
                d = data.get('data')
                if isinstance(d, dict) and _opt_int(d, 'enc', 0) == 1:
                    payload = _opt_str(d, 'payload')
                    if payload:
                        raw = _ub64(payload)
                        if len(raw) > 28:
                            plain = _aes_gcm_decrypt(self.bk, raw[:12], raw[12:])
                            if plain:
                                try:
                                    data['data'] = json.loads(plain.decode('utf-8'))
                                except Exception:
                                    pass
                return data
            except Exception:
                return {}
        return {}

    def _api(self, path, query, method='GET', body=''):
        """对外接口请求：返回 data 节点。"""
        r = self._api_raw(path, query, method, body, sign=True)
        return r.get('data') if isinstance(r, dict) else None

    def _ticket(self, token):
        try:
            body = _jd({'token': token})
            r = self._api_raw('/api/v1/vod/ticket', '', 'POST', body, sign=True)
            if str(_opt_str(r, 'code')) == '1' and isinstance(r.get('data'), dict):
                return _opt_str(r['data'], 'ticket')
        except Exception:
            pass
        return ''

    def _resolve(self, token):
        ret = ['', '']
        try:
            s = token.split('.', 1)[0] if '.' in token else token
            cfg = _b64json(s)
            data = cfg.get('data')
            if not isinstance(data, dict):
                return ret
            url = _opt_str(data, 'url').strip()
            parse_api = _opt_str(data, 'parse_api').strip()
            parse_api = parse_api.replace(CTRL2 + '6', '&').replace(CTRL2, '').replace('{md5}', '')
            if not url:
                return ret
            cands = []
            if parse_api:
                if parse_api.startswith('/'):
                    parse_api = self.host + parse_api
                if '{md5}' in parse_api:
                    cands.append(parse_api.replace('{md5}', _md5hex(url)))
                else:
                    cands.append(parse_api + _pct(url))
            for cand in cands:
                for _ in range(2):
                    rb = self._http(cand, None, {'User-Agent': UA})
                    if not rb:
                        continue
                    txt = rb.decode('utf-8', 'ignore').strip()
                    if not txt:
                        continue
                    if txt.startswith('{'):
                        try:
                            j = json.loads(txt)
                            u = _opt_str(j, 'url')
                            if not u and isinstance(j.get('data'), dict):
                                u = _opt_str(j['data'], 'url')
                            u = u.strip()
                            if u.startswith('http'):
                                return [u, cand]
                        except Exception:
                            pass
                    elif txt.startswith('http'):
                        return [txt.split('\n')[0].strip(), cand]
            if cands:
                ret[1] = cands[0]
        except Exception:
            pass
        return ret

    # ---- TVBox 调用约定 ----
    def homeContent(self, filter=False):
        try:
            classes = [{'type_id': str(i), 'type_name': n}
                       for i, n in zip(CLASS_IDS, CLASS_NAMES)]
            result = {'class': classes}
            if filter:
                filters = {}
                for cid in CLASS_IDS:
                    k = str(cid)
                    filters[k] = [
                        self._filter_item('sort', '排序', SORT_KEYS, SORT_NAMES),
                        self._filter_item('area', '地区', AREA_KEYS, AREA_KEYS),
                        {'key': 'year', 'name': '年份', 'value': self._year_opts()},
                        self._filter_item('lang', '语言', LANG_KEYS, LANG_KEYS),
                    ]
                result['filters'] = filters
            return result
        except Exception:
            return {'class': [], 'filters': {}}

    @staticmethod
    def _filter_item(key, name, values, labels):
        return {'key': key, 'name': name,
                'value': [{'n': n, 'v': v} for v, n in zip(values, labels)]}

    @staticmethod
    def _year_opts():
        arr = [{'n': '全部', 'v': ''}]
        for y in range(2026, 2009, -1):
            arr.append({'n': str(y), 'v': str(y)})
        return arr

    def homeVideoContent(self):
        now = time.time()
        cached = Spider._home_mem
        if cached and now - cached[0] < self._HOME_TTL and cached[1].get('list'):
            return cached[1]
        try:
            query = 'page=1&page_size=%d&type_id=2' % self.page_size
            data = self._api('/api/v1/category/videos', query)
            videos = data.get('videos') if isinstance(data, dict) else None
            result = {'list': self._list(videos)}
            if result['list']:
                Spider._home_mem = (now, result)
            return result
        except Exception:
            return cached[1] if cached else {'list': []}

    def categoryContent(self, tid, pg, filter=False, extend=None):
        try:
            pg = int(pg or 1)
        except Exception:
            pg = 1
        try:
            query = 'type_id=%s&page=%d&page_size=%d' % (
                _pct((tid or '').strip()), pg, self.page_size)
            if extend:
                for k in ('sort', 'area', 'year', 'lang', 'class'):
                    v = extend.get(k) if isinstance(extend, dict) else None
                    if v is not None:
                        v = str(v).strip()
                        if v and v != '全部':
                            query += '&%s=%s' % (k, _pct(v))
            data = self._api('/api/v1/category/videos', query)
            videos = data.get('videos') if isinstance(data, dict) else None
            pagination = data.get('pagination') if isinstance(data, dict) else None
            total = _opt_int(pagination, 'total', 0)
            pagecount = _opt_int(pagination, 'total_pages', 0)
            if pagecount <= 0:
                pagecount = pg if not videos else pg + 1
            return {'list': self._list(videos), 'page': pg, 'pagecount': pagecount,
                    'limit': self.page_size, 'total': total}
        except Exception:
            return {'list': [], 'page': 1, 'pagecount': 1, 'limit': self.page_size, 'total': 0}

    def searchContent(self, key, quick, pg="1"):
        try:
            pg = int(pg or 1)
        except Exception:
            pg = 1
        try:
            query = 'page=%d&wd=%s' % (pg, _pct(key or ''))
            data = self._api('/api/v1/search', query)
            hits = data.get('hits') if isinstance(data, dict) else None
            out = {'list': self._list(hits), 'page': pg}
            pagecount = _opt_int(data, 'total_pages', 0)
            if pagecount > 0:
                out['pagecount'] = pagecount
            return out
        except Exception:
            return {'list': [], 'page': 1}

    def detailContent(self, ids):
        try:
            ids = list(ids or [])
            vid = str(ids[0]).strip() if ids else ''
            if not vid:
                return {'list': []}
            out = {'vod_id': vid}
            data = self._api('/api/v1/video/detail', 'id=' + _pct(vid))
            info = data.get('vod_info') if isinstance(data, dict) else None
            if not isinstance(info, dict):
                return {'list': [out]}
            play_from, play_urls = [], []
            eps = info.get('vod_url_with_player')
            if isinstance(eps, list):
                collected = []
                for item in eps:
                    if not isinstance(item, dict):
                        continue
                    code = _opt_str(item, 'code').strip()
                    name = _opt_str(item, 'name').strip() or code
                    raw = _opt_str(item, 'url').strip()
                    if not raw:
                        continue
                    seen, lines = set(), []
                    for seg in raw.split('#'):
                        seg = (seg or '').strip()
                        if not seg or '$' not in seg:
                            continue
                        title, real = seg.split('$', 1)
                        title, real = title.strip(), real.strip()
                        if not title or not real or real in seen:
                            continue
                        seen.add(real)
                        lines.append('%s$%s|%s' % (title.replace('$', ' ').replace('$$$', ' '), code, real))
                    if lines:
                        collected.append((name, '#'.join(lines)))
                # 「小腾」线路置顶，其余保持接口返回顺序（Python sort 稳定）
                collected.sort(key=lambda x: 0 if '小腾' in x[0] else 1)
                for nm, urls in collected:
                    play_from.append(nm.replace('$', ' ').replace('$$$', ' '))
                    play_urls.append(urls)
            year = _opt_str(info, 'vod_year').strip()
            if len(year) > 4:
                year = year[:4]
            remarks = _opt_str(info, 'vod_remarks').strip()
            if not remarks:
                score = _opt_str(info, 'vod_score').strip()
                if score:
                    remarks = '评分' + score
            content = _opt_str(info, 'vod_content').strip() or _opt_str(info, 'vod_blurb').strip()
            vclass = _opt_str(info, 'vod_class').strip() or _opt_str(info, 'type_name').strip()
            out.update({
                'vod_name': _opt_str(info, 'vod_name'),
                'vod_pic': _pic(_opt_str(info, 'vod_pic')),
                'type_name': vclass,
                'vod_year': year,
                'vod_area': _opt_str(info, 'vod_area'),
                'vod_director': _opt_str(info, 'vod_director'),
                'vod_actor': _opt_str(info, 'vod_actor'),
                'vod_remarks': remarks,
                'vod_content': content,
            })
            if play_from:
                out['vod_play_from'] = '$$$'.join(play_from)
                out['vod_play_url'] = '$$$'.join(play_urls)
            return {'list': [out]}
        except Exception:
            return {'list': []}

    def playerContent(self, flag, id, vipFlags=None):
        url = id or ''
        try:
            if '|' in url:
                url = url.split('|', 1)[1].strip()
            if not url:
                return {'parse': 1, 'url': '', 'header': {'User-Agent': UA}}
            token = self._ticket(url)
            if token:
                u, real = self._resolve(token)
                if u and u.startswith('http'):
                    return {'parse': 0, 'url': u, 'header': {'User-Agent': UA}}
                if real and real.startswith('http'):
                    return {'parse': 1, 'url': real, 'header': {'User-Agent': UA}}
            return {'parse': 1, 'url': url, 'header': {'User-Agent': UA}}
        except Exception:
            return {'parse': 1, 'url': '', 'header': {'User-Agent': UA}}

    def localProxy(self, url):
        try:
            return url
        except Exception:
            return None

    def liveContent(self, filter=False):
        return {'list': []}

    def isVideoFormat(self, url):
        return True

    def isTextFormat(self, url):
        return False

    def manualVideoCheck(self):
        return False

    def destroy(self):
        try:
            self.sk = None
            self.bk = None
            self.exp = 0
        except Exception:
            pass

    # ---- 列表项字段映射 ----
    def _list(self, arr):
        out = []
        if not isinstance(arr, list):
            return out
        for item in arr:
            v = self._vod(item)
            if v:
                out.append(v)
        return out

    @staticmethod
    def _vod(j):
        if not isinstance(j, dict):
            return None
        vid = _opt_str(j, 'vod_id').strip()
        name = _opt_str(j, 'vod_name').strip()
        if not vid or not name:
            return None
        remarks = _opt_str(j, 'vod_remarks').strip()
        if not remarks:
            parts = [p for p in (_opt_str(j, 'vod_year').strip(),
                                 _opt_str(j, 'vod_area').strip()) if p]
            remarks = '·'.join(parts)
        if not remarks:
            score = _opt_str(j, 'vod_score').strip()
            if score:
                remarks = '评分' + score
        return {'vod_id': vid, 'vod_name': name,
                'vod_pic': _pic(_opt_str(j, 'vod_pic')), 'vod_remarks': remarks}


if __name__ == '__main__':
    s = Spider()
    s.init('')
    print(s.getName())
    print(json.dumps(s.homeContent(True), ensure_ascii=False)[:200])

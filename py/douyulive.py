# -*- coding: utf-8 -*-
import hashlib
import json
import re
import ssl
import sys
import time
import urllib.parse
import urllib.request
import uuid

sys.path.append('..')
from base.spider import Spider


host = "https://www.douyu.com"
api = "https://m.douyu.com/api"
ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36"
mobile_ua = "Mozilla/5.0 (Linux; Android 11; Pixel 5) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
default_cover = "./qyg26.png"
mask = 0xFFFFFFFF


def _i32(value):
    value &= mask
    return value - 0x100000000 if value & 0x80000000 else value


def _shr(value, count):
    return (value & mask) >> (count & 31)


def _shl(value, count):
    return _i32(value << (count & 31))


def _numbers(text):
    return [int(item.strip(), 0) for item in text.split(",") if item.strip()]


def _array(source, name):
    match = re.search(r'(?<![A-Za-z0-9_])(?:var\s+)?' + re.escape(name) + r'\s*=\s*\[([^\]]*)\]', source)
    return _numbers(match.group(1)) if match else []


def _value(expr, env):
    expr = expr.strip().replace("%16", "")
    match = re.match(r'^([A-Za-z0-9_]+)\[(\d+)\]$', expr)
    if match:
        return env[match.group(1)][int(match.group(2))]
    if re.match(r'^(?:0x[0-9a-fA-F]+|\d+)$', expr):
        return int(expr, 0)
    raise ValueError("sign expression: " + expr)


def _apply_ops(words, segment, env):
    for stmt in segment.split(";"):
        stmt = stmt.strip()
        match = re.match(r'^[A-Za-z0-9_]+\[(\d+)\]=(?!=)(.+)$', stmt)
        if match and ">>>" in match.group(2) and "<<" in match.group(2):
            index = int(match.group(1))
            shift = re.search(r'>>>(?:\(32-\((.+?)\)\)|\((.+?)\))', match.group(2))
            if shift.group(1):
                count = (32 - _value(shift.group(1), env) % 16) % 32
            else:
                count = _value(shift.group(2), env) % 16
            words[index] = _i32(_shr(words[index], count) | _shl(words[index], 32 - count))
            continue
        match = re.match(r'^[A-Za-z0-9_]+\[(\d+)\]([+\-^])=(.+)$', stmt)
        if match:
            index = int(match.group(1))
            value = _value(match.group(3), env)
            current = words[index]
            if match.group(2) == "+":
                words[index] = _i32(current + value)
            elif match.group(2) == "-":
                words[index] = _i32(current - value)
            else:
                words[index] = _i32(current ^ value)


def _function_body(source, name):
    match = re.search(r'function\s+' + re.escape(name) + r'\s*\([^)]*\)\s*\{', source)
    start = match.end() - 1
    depth = 1
    pos = match.end()
    while pos < len(source):
        if source[pos] == "{":
            depth += 1
        elif source[pos] == "}":
            depth -= 1
            if depth == 0:
                return source[start:pos + 1]
        pos += 1
    return source[start:]


def _decrypted_code(source):
    body = _function_body(source, "ub98484234")
    match = re.search(r'v\s*=\s*([A-Za-z0-9_]+)\.slice\(0\)', body)
    data = _array(source, match.group(1))
    rk = _array(body, "rk")
    k2 = _array(body, "k2")
    lk = _array(body, "lk")
    k = _array(body, "k")
    match = re.search(r'for\(var O=0;O<(\d+);O\+\+\)\{v\[O\]\^=([^;]+);\}', body)
    total = int(match.group(1))
    init = int(match.group(2), 0)
    words = [_i32(item ^ init) for item in data[:total]]
    start = match.end()
    _apply_ops(words, body[start:body.index("for(var I=0;I<", start)], {"lk": lk, "k2": k2})
    delta = 0x9E3779B9
    for index in range(0, total, 2):
        rounds = rk[index // 2]
        v0 = _i32(words[index] ^ k2[0])
        v1 = _i32(words[index + 1] ^ k2[1])
        sum = delta * rounds
        for _ in range(rounds):
            v1 = _i32(v1 - _i32((_i32(_shl(v0, 4) ^ _shr(v0, 5)) + v0) ^ _i32(sum + k[_shr(sum, 11) & 3])))
            sum -= delta
            v0 = _i32(v0 - _i32((_i32(_shl(v1, 4) ^ _shr(v1, 5)) + v1) ^ _i32(sum + k[sum & 3])))
        words[index] = _i32(v0 ^ k2[1])
        words[index + 1] = _i32(v1 ^ k2[0])
    for index in range(total - 1, 0, -1):
        words[index] = _i32(words[index] ^ words[index - 1])
    words[0] = _i32(words[0] ^ init)
    return "".join(chr(word & 0xff) + chr(word >> 8 & 0xff) + chr(word >> 16 & 0xff) + chr(word >> 24 & 0xff)
                   for word in words)


def _sign(source, rid, did, tt):
    code = _decrypted_code(source)
    match = re.search(r'var cb=[^;]*?"([^"]+)"', code)
    version = match.group(1)
    k2 = _array(code, "k2")
    digest = hashlib.md5((str(rid) + str(did) + str(tt) + version).encode()).hexdigest()
    words = []
    for index in range(4):
        a = int(digest[index * 8:index * 8 + 2], 16)
        b = int(digest[index * 8 + 2:index * 8 + 4], 16)
        c = int(digest[index * 8 + 4:index * 8 + 6], 16)
        d = int(digest[index * 8 + 6:index * 8 + 8], 16)
        words.append(_i32(a | ((b << 8) & 0xff00) | _shr(c << 24, 8) | (d << 24)))
    delta = 0x9E3779B9
    for half in range(2):
        v0 = words[half * 2]
        v1 = words[half * 2 + 1]
        sum = 0
        for _ in range(32):
            sum += delta
            v0 = _i32(v0 + _i32((_shl(v1, 4) + k2[0]) ^ _i32(v1 + sum) ^ _i32(_shr(v1, 5) + k2[1])))
            v1 = _i32(v1 + _i32((_shl(v0, 4) + k2[2]) ^ _i32(v0 + sum) ^ _i32(_shr(v0, 5) + k2[3])))
        words[half * 2] = v0
        words[half * 2 + 1] = v1
    start = code.index("}", code.index("re[I*2+1]=v1")) + 1
    end = code.index("{var hc=") if "{var hc=" in code else code.index("var hc=")
    _apply_ops(words, code[start:end], {"k2": k2})
    hex_chars = "0123456789abcdef"
    result = []
    for word in words:
        part = ""
        for index in range(4):
            part += hex_chars[_shr(word, index * 8 + 4) & 15] + hex_chars[_shr(word, index * 8) & 15]
        result.append(part)
    return version, "".join(result)


def _page_number(value):
    try:
        number = int(str(value).strip())
    except Exception:
        number = 1
    return number if number > 0 else 1


def _plain(text):
    return re.sub(r"<[^>]+>", "", str(text or "")).replace("&amp;", "&").strip()


def _image(value):
    text = str(value or "")
    if text.startswith("//"):
        text = "https:" + text
    return text


def _count(value):
    try:
        number = int(value)
    except Exception:
        return str(value or "")
    if number >= 100000000:
        return "%.0f亿" % (number / 100000000.0)
    if number >= 10000:
        return "%.1f万" % (number / 10000.0)
    return str(number)


class Spider(Spider):

    style = {"type": "rect"}
    folder_style = {"type": "rect"}
    limit = 120
    classes_config = [
        {"type_id": "c1_1", "type_name": "网游竞技"},
        {"type_id": "c1_15", "type_name": "单机热游"},
        {"type_id": "c1_9", "type_name": "手游休闲"},
        {"type_id": "c1_2", "type_name": "娱乐天地"},
        {"type_id": "c1_8", "type_name": "颜值"},
        {"type_id": "c1_11", "type_name": "科技文化"},
        {"type_id": "c1_20", "type_name": "语音互动"},
        {"type_id": "c1_13", "type_name": "正能量"},
        {"type_id": "c1_22", "type_name": "赛车竞技"},
    ]
    rates = [
        {"name": "原画", "value": ""},
        {"name": "超清", "value": "3"},
        {"name": "高清", "value": "2"},
    ]

    def init(self, extend=""):
        self.extend = extend
        self.did = uuid.uuid4().hex
        self.catalog = None
        self.catalog_at = 0
        self.script_cache = {}
        self.url_cache = {}

    def getName(self):
        return "斗鱼直播"

    def isVideoFormat(self, url):
        return False

    def manualVideoCheck(self):
        return False

    def destroy(self):
        self.script_cache = {}
        self.url_cache = {}

    def localProxy(self, param):
        return None

    def _headers(self, referer=None):
        return {
            "User-Agent": ua,
            "Referer": referer or host + "/",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Cookie": "dy_did=" + self.did,
        }

    def _text(self, url, headers=None, params=None):
        r = self.fetch(url, headers=headers or self._headers(), params=params, verify=False)
        return r.text if hasattr(r, "text") else r.content.decode("utf-8", "ignore")

    def _json(self, url, params=None, headers=None):
        return self.fetch(url, params=params, headers=headers or self._headers(), verify=False).json()

    def _post_json(self, url, form, headers):
        # getH5Play 对部分房间只认 POST；宿主支持 method/data 时优先走宿主
        body = urllib.parse.urlencode(form)
        request_headers = dict(headers)
        request_headers["Content-Type"] = "application/x-www-form-urlencoded"
        try:
            data = self.fetch(url, headers=request_headers, data=body, method="POST", verify=False).json()
            if data.get("error") in (0, None):
                return data
        except Exception:
            pass
        context = ssl._create_unverified_context()
        request = urllib.request.Request(url, data=body.encode("utf-8"), headers=request_headers, method="POST")
        with urllib.request.urlopen(request, timeout=20, context=context) as response:
            return json.loads(response.read().decode("utf-8", "ignore"))

    def _catalog_data(self):
        now = time.time()
        if self.catalog and now - self.catalog_at < 86400:
            return self.catalog
        try:
            data = self._json(api + "/cate/list", headers=self._headers("https://m.douyu.com/"))
            payload = data.get("data") or {}
        except Exception:
            payload = {}
        if payload.get("cate1Info"):
            self.catalog = payload
            self.catalog_at = now
        return self.catalog or {"cate1Info": [], "cate2Info": []}

    def homeContent(self, filter):
        info = self._catalog_data().get("cate1Info") or []
        classes = []
        for item in info:
            if item.get("cate1Id") and item.get("cate1Name"):
                classes.append({
                    "type_id": "c1_%s" % item.get("cate1Id"),
                    "type_name": item.get("cate1Name"),
                    "land": 1,
                    "ratio": 1.78,
                })
        if not classes:
            classes = [dict(item, land=1, ratio=1.78) for item in self.classes_config]
        return {"class": classes, "list": []}

    def categoryContent(self, tid, pg, filter, extend):
        text = str(tid)
        page = _page_number(pg)
        if text.startswith("c1_"):
            return self._folders(text[3:])
        if text.startswith("all_"):
            return self._rooms(1, text[4:], page)
        if text.startswith("c2_"):
            return self._rooms(2, text[3:], page)
        if text.isdigit():
            return self._folders(text)
        return {"page": page, "pagecount": page, "limit": 0, "total": 0, "list": []}

    def _folders(self, parent):
        subs = [item for item in (self._catalog_data().get("cate2Info") or [])
                if str(item.get("cate1Id")) == str(parent) and item.get("cate2Id") and item.get("cate2Name")]
        cards = [{
            "vod_id": "all_" + str(parent),
            "vod_name": "全部",
            "vod_pic": _image((subs[0].get("icon") or subs[0].get("pic")) if subs else "") or default_cover,
            "vod_tag": "folder",
            "vod_remarks": "全部直播",
            "style": self.folder_style,
        }]
        for item in subs:
            cards.append({
                "vod_id": "c2_" + str(item.get("cate2Id")),
                "vod_name": item.get("cate2Name"),
                "vod_pic": _image(item.get("icon") or item.get("pic")) or default_cover,
                "vod_tag": "folder",
                "vod_remarks": "分区",
                "style": self.folder_style,
            })
        return {"page": 1, "pagecount": 1, "limit": len(cards), "total": len(cards), "list": cards}

    def _rooms(self, kind, ident, page):
        try:
            data = self._json("%s/gapi/rkc/directory/mixList/%s_%s/%s" % (host, kind, ident, page))
        except Exception:
            data = {}
        payload = data.get("data") or {}
        rooms = payload.get("rl") or []
        cards = [self._card(item) for item in rooms]
        cards = [card for card in cards if card]
        return {
            "page": page,
            "pagecount": max(1, int(payload.get("pgcnt") or page)),
            "limit": self.limit,
            "total": self.limit * (page + 1) if len(cards) >= self.limit else self.limit * (page - 1) + len(cards),
            "list": cards,
        }

    def _card(self, item, keyword=""):
        rid = str(item.get("rid") or item.get("room_id") or "")
        if not rid.isdigit():
            return None
        title = _plain(item.get("rn") or item.get("roomName") or item.get("room_name") or "")
        nick = _plain(item.get("nn") or item.get("nickName") or item.get("nickname") or "")
        cover = _image(item.get("rs16") or item.get("rs1") or item.get("roomSrc") or item.get("avatar")) or default_cover
        area = _plain(item.get("c2name") or item.get("cateName") or "")
        hot = item.get("hn") or item.get("hot") or item.get("ol")
        remarks = ""
        if item.get("isLive") == 0:
            remarks = "未开播"
        else:
            if hot:
                remarks = "热度 " + _count(hot) if str(hot).isdigit() else str(hot)
                remarks = remarks if remarks.startswith("热度") else "热度 " + remarks
            if area:
                remarks = "%s · %s" % (remarks, area) if remarks else area
            if not remarks:
                remarks = "直播中"
        name = "%s - %s" % (title, nick) if title and nick else (title or nick or rid)
        return {
            "vod_id": rid,
            "vod_name": name,
            "vod_pic": cover,
            "vod_remarks": remarks,
            "vod_content": title,
            "style": self.style,
        }

    def detailContent(self, ids):
        if not ids:
            return {"list": []}
        rid = self._room_id(ids[0])
        if not rid:
            return {"list": []}
        info = {}
        try:
            data = self._json(api + "/room/info", {"rid": rid},
                              headers=dict(self._headers("https://m.douyu.com/"), **{"User-Agent": mobile_ua}))
            info = (data.get("data") or {}).get("roomInfo") or {}
        except Exception:
            info = {}
        if not info:
            return {"list": []}
        live = str(info.get("isLive")) == "1"
        title = _plain(info.get("roomName") or "")
        nick = _plain(info.get("nickname") or "")
        cover = _image(info.get("roomSrc") or info.get("avatar")) or default_cover
        area = _plain(info.get("cate2Name") or "")
        hot = _plain(info.get("hn") or "")
        lines = ["状态：" + ("直播中" if live else "未开播")]
        if area:
            lines.append("分区：" + area)
        if hot and hot != "0":
            lines.append("热度：" + hot)
        if nick:
            lines.append("主播：" + nick)
        notice = _plain(info.get("notice") or "")
        if notice:
            lines.append("公告：" + notice)
        vod = {
            "vod_id": rid,
            "vod_name": "%s - %s" % (title, nick) if title and nick else (title or nick or rid),
            "vod_pic": cover,
            "vod_area": area,
            "vod_remarks": ("直播中" if live else "未开播"),
            "vod_actor": nick,
            "vod_content": "\n".join(lines),
        }
        if live:
            vod["vod_play_from"] = "斗鱼直播"
            vod["vod_play_url"] = "#".join(
                "%s$%s%s" % (item["name"], rid, ("@" + item["value"]) if item["value"] else "")
                for item in self.rates
            )
        return {"list": [vod]}

    def _room_id(self, value):
        nums = re.findall(r"\d{3,12}", str(value or ""))
        return nums[-1] if nums else ""

    def _script(self, rid):
        now = time.time()
        cached = self.script_cache.get(rid)
        if cached and now - cached[0] < 300:
            return cached[1]
        data = self._json(host + "/swf_api/homeH5Enc", {"rids": rid})
        source = (data.get("data") or {}).get("room" + rid) or ""
        if not source:
            raise RuntimeError("斗鱼播放签名脚本为空")
        self.script_cache[rid] = (now, source)
        return source

    def _live_url(self, rid, rate):
        cached = self.url_cache.get(rid)
        if cached and time.time() - cached[0] < 240:
            return cached[1]
        tt = int(time.time())
        version, sign = _sign(self._script(rid), rid, self.did, tt)
        params = {
            "v": version,
            "did": self.did,
            "tt": tt,
            "sign": sign,
            "cdn": "",
            "rate": rate or "0",
            "iar": "0",
            "iv": "0",
            "ver": "",
            "pt": "2",
        }
        url = host + "/lapi/live/getH5Play/" + rid
        headers = self._headers(host + "/" + rid)
        try:
            data = self._json(url, params, headers=headers)
        except Exception:
            data = {}
        if data.get("error") not in (0, None):
            data = self._post_json(url, params, headers)
        if data.get("error") not in (0, None):
            raise RuntimeError("斗鱼直播地址获取失败：%s" % (data.get("msg") or ""))
        payload = data.get("data") or {}
        rtmp_url = str(payload.get("rtmp_url") or "").rstrip("/")
        rtmp_live = str(payload.get("rtmp_live") or "").lstrip("/")
        if rtmp_url and rtmp_live:
            url = rtmp_url + "/" + rtmp_live
        else:
            url = str(payload.get("hls_url") or "")
        if not url:
            raise RuntimeError("斗鱼直播间没有可用的播放地址")
        self.url_cache[rid] = (time.time(), url)
        return url

    def playerContent(self, flag, id, vipFlags):
        rid = self._room_id(id)
        rate = ""
        if "@" in str(id):
            tail = str(id).rsplit("@", 1)[-1]
            if tail.isdigit():
                rate = tail
        if not rid:
            return {"parse": 0, "url": "", "header": self._headers()}
        try:
            url = self._live_url(rid, rate)
        except Exception:
            return {"parse": 0, "url": "", "header": self._headers(host + "/" + rid)}
        return {
            "parse": 0,
            "url": url,
            "header": {"User-Agent": ua, "Referer": host + "/" + rid},
            "danmaku": "http://127.0.0.1:9978/proxy?do=douyudanmu&room_id=%s" % rid,
        }

    def searchContent(self, key, quick, pg="1"):
        page = _page_number(pg)
        keyword = str(key or "").strip()
        if not keyword:
            return {"page": page, "pagecount": page, "limit": 0, "total": 0, "list": []}
        if keyword.isdigit():
            card = self._detail_card(keyword)
            return {"page": 1, "pagecount": 1, "limit": len(card), "total": len(card), "list": card}
        try:
            data = self._json(host + "/japi/search/api/searchShow",
                              {"kw": keyword, "page": page, "pageSize": "20"})
        except Exception:
            data = {}
        payload = data.get("data") or {}
        rooms = payload.get("relateShow") or []
        cards = [self._card(item) for item in rooms]
        cards = [card for card in cards if card]
        total = int(payload.get("total") or len(cards))
        return {
            "page": page,
            "pagecount": max(1, -(-total // 20)),
            "limit": 20,
            "total": total,
            "list": cards,
        }

    def _detail_card(self, rid):
        result = self.detailContent([rid]).get("list") or []
        cards = []
        for vod in result:
            cards.append({
                "vod_id": vod.get("vod_id"),
                "vod_name": vod.get("vod_name"),
                "vod_pic": vod.get("vod_pic"),
                "vod_remarks": vod.get("vod_remarks"),
                "vod_content": vod.get("vod_content"),
                "style": self.style,
            })
        return cards

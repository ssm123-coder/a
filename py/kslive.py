# -*- coding: utf-8 -*-
import re
import sys
import json
import time
from urllib.parse import unquote

sys.path.append('..')
from base.spider import Spider

class Spider(Spider):

    host = "https://live.kuaishou.com"
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36"

    headers = {
        "User-Agent": ua,
        "Referer": host + "/",
        "Origin": host,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }

    style = {"type": "rect"}
    limit = 50
    board_limit = 20
    max_search = 30
    cover = "./qyg24.jpg"

    groups = [
        {"type_id": "DQRM", "type_name": "热门"},
        {"type_id": "WYJJ", "type_name": "网游"},
        {"type_id": "DJRY", "type_name": "单机"},
        {"type_id": "SYXX", "type_name": "手游"},
        {"type_id": "QP", "type_name": "棋牌"},
        {"type_id": "YL", "type_name": "娱乐"},
        {"type_id": "ZH", "type_name": "综合"},
        {"type_id": "KJ", "type_name": "文化"},
    ]

    def init(self, extend=""):
        self.extend = extend
        self.danmu_map = {}
        self.rooms = {}

    def getName(self):
        return "快手直播"

    def isVideoFormat(self, url):
        return False

    def manualVideoCheck(self):
        return False

    def destroy(self):
        self.danmu_map = {}
        self.rooms = {}

    def localProxy(self, param):
        return None

    def _json(self, url, params=None, headers=None):
        error = None
        for attempt in range(2):
            try:
                r = self.fetch(url, params=params, headers=headers or self.headers, verify=False)
                text = r.text if hasattr(r, "text") else r.content.decode("utf-8", "ignore")
                return json.loads(text)
            except Exception as e:
                error = e
                if attempt == 0:
                    time.sleep(0.4)
        raise error

    # ==================== 列表 ====================

    def homeContent(self, filter):
        classes = [{"type_id": item["type_id"], "type_name": item["type_name"],
                    "land": 1, "ratio": 1.78} for item in self.groups]
        return {"class": classes, "list": []}

    def categoryContent(self, tid, pg, filter, extend):
        text = str(tid or "").strip()
        page = _page_number(pg)
        extend = extend if isinstance(extend, dict) else {}
        picked = str(extend.get("game") or extend.get("cateId") or "").strip()
        if picked:
            return self._game_rooms(_game_id(picked), page)
        if text.startswith("game_"):
            return self._game_rooms(_game_id(text[5:]), page)
        if any(item["type_id"] == text for item in self.groups):
            return self._hot_rooms(text, page)
        if re.fullmatch(r"\d{2,7}", text):
            return self._game_rooms(text, page)
        raise RuntimeError("未知直播分区")

    def _hot_rooms(self, group, page):
        items = self._hot_items(group, page)
        cards = [item for item in (self._card(raw) for raw in items) if item]
        pages = page + 1 if len(items) >= self.limit else page
        return {
            "page": page,
            "pagecount": pages,
            "limit": self.limit,
            "total": len(cards) if len(cards) < self.limit else self.limit * pages,
            "list": cards,
        }

    def _hot_items(self, group, page):
        try:
            data = self._json(self.host + "/live_api/hot/list",
                              {"type": group or "DQRM", "page": str(page)})
        except Exception:
            raise RuntimeError("快手接口连接失败")
        data = data.get("data") if isinstance(data, dict) else None
        items = data.get("list") if isinstance(data, dict) and isinstance(data.get("list"), list) else []
        self._remember(items)
        return items

    def _game_rooms(self, game, page):
        if not game:
            return self._hot_rooms("DQRM", page)
        try:
            data = self._json(self.host + "/live_api/gameboard/list",
                              {"gameId": game, "page": str(page)})
        except Exception:
            raise RuntimeError("快手接口连接失败")
        info = data.get("data") if isinstance(data, dict) else None
        items = info.get("list") if isinstance(info, dict) and isinstance(info.get("list"), list) else []
        self._remember(items)
        cards = [item for item in (self._card(raw) for raw in items) if item]
        more = isinstance(info, dict) and info.get("hasMore") is True
        pages = page + 1 if more and len(items) >= self.board_limit else page
        return {
            "page": page,
            "pagecount": pages,
            "limit": self.board_limit,
            "total": len(cards) if more else self.board_limit * pages - self.board_limit + len(cards),
            "list": cards,
        }

    def _remember(self, items):
        stamp = time.time()
        for item in items:
            if not isinstance(item, dict):
                continue
            rid = str(item.get("id") or "").strip()
            if rid:
                self.rooms[rid] = (stamp, item)
        if len(self.rooms) > 2000:
            for key in list(self.rooms.keys())[:1000]:
                self.rooms.pop(key, None)

    def _card(self, item):
        if not isinstance(item, dict):
            return None
        rid = str(item.get("id") or "").strip()
        if not rid:
            return None
        author = item.get("author") if isinstance(item.get("author"), dict) else {}
        uname = _plain(author.get("name") or "")
        title = _plain(item.get("caption") or "")
        name = "%s - %s" % (uname, title) if uname and title and uname not in title else (title or uname or rid)
        parts = []
        watching = item.get("watchingCount") or item.get("viewCount") or 0
        if watching:
            parts.append("👤%s" % _count_text(watching))
        game = _game_name(item)
        if game:
            parts.append(game)
        quality = _plain(item.get("qualityLabel") or "")
        if quality:
            parts.append(quality)
        if not parts:
            parts.append("直播中")
        return {
            "vod_id": rid,
            "vod_name": name,
            "vod_pic": _image(item.get("poster") or item.get("cover") or author.get("avatar")) or self.cover,
            "vod_remarks": " · ".join(parts),
            "vod_content": title,
            "style": self.style,
        }

    # ==================== 详情 ====================

    def _find_room(self, rid):
        cached = self.rooms.get(rid)
        stale = cached[1] if cached else None
        if cached and time.time() - cached[0] < 300:
            return stale
        for group in self.groups:
            try:
                self._hot_items(group["type_id"], 1)
            except Exception:
                continue
            cached = self.rooms.get(rid)
            if cached:
                return cached[1]
        return stale

    def detailContent(self, ids):
        if not ids:
            return {"list": []}
        rid = _room_id(ids[0])
        if not rid:
            return {"list": []}
        item = self._find_room(rid)
        if not item:
            return {"list": []}
        streams = self._streams(item)
        author = item.get("author") if isinstance(item.get("author"), dict) else {}
        uname = _plain(author.get("name") or "")
        title = _plain(item.get("caption") or "")
        name = "%s - %s" % (uname, title) if uname and title and uname not in title else (title or uname or rid)
        watching = item.get("watchingCount") or item.get("viewCount") or 0
        lines = []
        if uname:
            lines.append("主播：" + uname)
        game = _game_name(item)
        if game:
            lines.append("分区：" + game)
        if watching:
            lines.append("在看：" + _count_text(watching))
        if item.get("likeCount"):
            lines.append("点赞：" + _count_text(item.get("likeCount")))
        quality = _plain(item.get("qualityLabel") or "")
        if quality:
            lines.append("画质：" + quality)
        duration = _duration(item.get("statrtTime"))
        if duration:
            lines.append("已开播：" + duration)
        about = _plain(author.get("description") or "")[:120]
        if about:
            lines.append("简介：" + about)

        playlist = []
        for label, url in _unique_labels(streams):
            self.danmu_map[url] = rid
            playlist.append("%s$%s" % (label, url))
        vod = {
            "vod_id": rid,
            "vod_name": name,
            "vod_pic": _image(item.get("poster") or item.get("cover") or author.get("avatar")) or self.cover,
            "vod_year": "",
            "vod_area": game,
            "vod_remarks": ("👤" + _count_text(watching)) if watching else "直播中",
            "vod_actor": uname,
            "vod_content": "\n".join(lines) or title,
            "vod_play_from": "快手直播",
            "vod_play_url": "#".join(playlist),
        }
        return {"list": [vod]}

    def _streams(self, item):
        found = []
        seen = set()

        def push(url, label, score):
            url = str(url or "").strip()
            if not url or url in seen or not _live_url(url):
                return
            seen.add(url)
            found.append({
                "url": url,
                "label": _plain(label) or _quality_name(url),
                "score": score,
            })

        for play in item.get("playUrls") or []:
            if not isinstance(play, dict):
                continue
            adaptation = play.get("adaptationSet")
            adaptation = adaptation if isinstance(adaptation, dict) else {}
            for rep in adaptation.get("representation") or []:
                if not isinstance(rep, dict):
                    continue
                push(rep.get("url"), rep.get("name") or rep.get("shortName"), _quality_score(rep))
        for url in _collect_urls(item):
            push(url, "", 0)
        found.sort(key=lambda entry: entry["score"], reverse=True)
        return found

    # ==================== 播放 / 搜索 ====================

    def playerContent(self, flag, id, vipFlags):
        if not id:
            return {"parse": 0, "url": "", "header": self.headers}
        result = {
            "parse": 0,
            "url": id,
            "header": {
                "User-Agent": self.ua,
                "Referer": self.host + "/",
            },
        }
        room_id = self.danmu_map.get(id) or _room_id(id)
        if room_id:
            result["danmaku"] = "http://127.0.0.1:9978/proxy?do=ksdanmu&room_id=%s" % room_id
        return result

    def searchContent(self, key, quick, pg="1"):
        keyword = str(key or "").strip()
        page = _page_number(pg)
        if not keyword:
            return {"page": page, "pagecount": page, "limit": 0, "total": 0, "list": []}
        cards = []
        seen = set()
        if re.fullmatch(r"[A-Za-z0-9_-]{6,64}", keyword):
            item = self._find_room(keyword)
            card = self._card(item) if item else None
            if card:
                return {"page": page, "pagecount": page, "limit": 1,
                        "total": 1, "list": [card]}
        low = keyword.lower()
        for group in self.groups:
            if len(cards) >= self.max_search:
                break
            try:
                items = self._hot_items(group["type_id"], 1)
            except Exception:
                continue
            for item in items:
                if len(cards) >= self.max_search:
                    break
                if not isinstance(item, dict):
                    continue
                rid = str(item.get("id") or "").strip()
                if not rid or rid in seen:
                    continue
                hay = " ".join([str(item.get("caption") or ""),
                                _plain((item.get("author") or {}).get("name") or ""),
                                _game_name(item)]).lower()
                if low not in hay:
                    continue
                card = self._card(item)
                if card:
                    seen.add(rid)
                    cards.append(card)
        return {
            "page": page,
            "pagecount": page,
            "limit": len(cards),
            "total": len(cards),
            "list": cards,
        }


# ==================== 工具 ====================

def _page_number(value):
    try:
        number = int(str(value).strip())
    except Exception:
        number = 1
    return number if number > 0 else 1


def _room_id(raw):
    text = str(raw or "").strip()
    try:
        text = unquote(text)
    except Exception:
        pass
    match = re.search(r"[?&](?:liveStreamId|liveStreamID|streamId|srcStrm)=([A-Za-z0-9_-]{4,64})", text)
    if match:
        return match.group(1)
    match = re.search(r"kuaishou:([A-Za-z0-9_-]{4,64})", text)
    if match:
        return match.group(1)
    # URL 里没有明确参数时不要瞎猜：旧的兜底正则会从 live.kuaishou.com 里抠出 "kuaishou"，
    # 导致所有房间都拿同一个假 id 去轮询，看到的就是同一间房的弹幕。
    if "://" in text or "/" in text or "?" in text:
        return ""
    text = text.split("?")[0].split("@")[0]
    if re.fullmatch(r"[A-Za-z0-9_-]{4,64}", text):
        return text
    return ""


def _game_id(value):
    text = str(value or "").strip()
    match = re.search(r"[A-Za-z0-9_-]{1,64}", text)
    return match.group(0) if match else ""


def _image(value):
    text = str(value or "").strip()
    if text.startswith("//"):
        return "https:" + text
    return text


def _plain(text):
    return re.sub(r"<[^>]+>", "", str(text or "")).replace("&amp;", "&").strip()


def _game_name(item):
    info = item.get("gameInfo") if isinstance(item, dict) else None
    name = info.get("name") if isinstance(info, dict) else ""
    return _plain(name or item.get("gameName") or "")


def _count_text(value):
    if value in (None, ""):
        return ""
    text = str(value).strip()
    try:
        number = float(text)
    except Exception:
        return text
    if number >= 100000000:
        return "%.1f亿" % (number / 100000000.0)
    if number >= 10000:
        return "%.1f万" % (number / 10000.0)
    return str(int(number))


def _duration(start):
    try:
        seconds = int(time.time() - int(start) / 1000.0)
    except Exception:
        return ""
    if seconds <= 0:
        return ""
    hours = seconds // 3600
    minutes = seconds % 3600 // 60
    if hours > 0:
        return "%d小时%d分钟" % (hours, minutes)
    if minutes > 0:
        return "%d分钟" % minutes
    return "%d秒" % seconds


def _live_url(text):
    return bool(re.search(r"\.flv|\.m3u8|\.mp4|txsecret|wssecret|ty_secret|ty_time",
                          str(text or "").lower()))


def _quality_name(url):
    match = re.search(r"Avc(Sd|Hd|Fhd)", str(url or ""), re.I)
    if not match:
        return "直播"
    return {"sd": "高清", "hd": "超清", "fhd": "蓝光"}.get(match.group(1).lower(), "直播")


def _quality_score(rep):
    kind = str(rep.get("qualityType") or "").upper()
    score = {"STANDARD": 1000, "HIGH": 2000, "SUPER": 3000, "BLUE_RAY": 4000}.get(kind, 0)
    try:
        score += int(rep.get("bitrate") or 0)
    except Exception:
        pass
    return score


def _collect_urls(node):
    urls = []
    keys = ("url", "playUrl", "play_url", "hlsUrl", "flvUrl", "src")

    def walk(current):
        if isinstance(current, list):
            for item in current:
                walk(item)
            return
        if not isinstance(current, dict):
            return
        for value in current.values():
            if isinstance(value, (dict, list)):
                walk(value)
        for key in keys:
            value = current.get(key)
            if isinstance(value, str):
                urls.append(value)
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, str):
                        urls.append(item)

    walk(node)
    return urls


def _unique_labels(streams):
    result = []
    used = {}
    for index, entry in enumerate(streams):
        label = entry.get("label") or ("线路%d" % (index + 1))
        if label in used:
            used[label] += 1
            label = "%s%d" % (label, used[label])
        else:
            used[label] = 1
        result.append((label, entry["url"]))
    return result

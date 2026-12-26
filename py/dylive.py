# -*- coding: utf-8 -*-
import re
import sys
import json
import time
from urllib.parse import unquote

sys.path.append('..')
from base.spider import Spider

class Spider(Spider):

    host = "https://live.douyin.com"
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36"
    ua_phone = "Mozilla/5.0 (iPhone; CPU iPhone OS 16_4_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.4 Mobile/15E148 Safari/604.1"

    headers = {
        "User-Agent": ua,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }

    style = {"type": "rect"}
    folder_style = {"type": "rect"}
    limit = 15
    cover = "https://p3-sign.douyinpic.com/tos-cn-i-0813c001_ov~tplv-dy-360p.jpeg"
    partition_url = "https://webcast.amemv.com/webcast/web/partition/detail/room/v2/"
    search_url = "https://webcast.amemv.com/webcast/web/partition/search/"
    reflow_url = "https://webcast.amemv.com/webcast/room/reflow/info/"

    classes_config = [
        {"type_id": "4_101", "type_name": "聊天", "land": 1},
        {"type_id": "4_102", "type_name": "音乐", "land": 1},
        {"type_id": "4_103", "type_name": "游戏", "land": 1},
        {"type_id": "4_104", "type_name": "二次元", "land": 1},
        {"type_id": "4_105", "type_name": "舞蹈", "land": 1},
        {"type_id": "4_106", "type_name": "文化", "land": 1},
        {"type_id": "4_107", "type_name": "生活", "land": 1},
        {"type_id": "4_108", "type_name": "运动", "land": 1},
    ]

    themes = [
        {"id": "1", "name": "射击"},
        {"id": "2", "name": "竞技"},
        {"id": "3", "name": "单机"},
        {"id": "4", "name": "棋牌"},
        {"id": "5", "name": "休闲益智"},
        {"id": "6", "name": "角色扮演"},
        {"id": "7", "name": "策略卡牌"},
    ]

    games_config = [
        {"id": "1011032", "type": 1, "name": "三角洲行动", "genre": "射击", "subs": []},
        {"id": "1010017", "type": 1, "name": "无畏契约", "genre": "射击", "subs": []},
        {"id": "1010032", "type": 1, "name": "和平精英", "genre": "射击", "subs": []},
        {"id": "1010026", "type": 1, "name": "绝地求生", "genre": "射击", "subs": []},
        {"id": "1010037", "type": 1, "name": "穿越火线", "genre": "射击", "subs": []},
        {"id": "1010015", "type": 1, "name": "穿越火线：枪战王者", "genre": "射击", "subs": []},
        {"id": "1010018", "type": 1, "name": "暗区突围", "genre": "射击", "subs": []},
        {"id": "1010080", "type": 1, "name": "使命召唤手游", "genre": "射击", "subs": []},
        {"id": "1010045", "type": 1, "name": "王者荣耀", "genre": "竞技", "subs": []},
        {"id": "1010014", "type": 1, "name": "英雄联盟", "genre": "竞技", "subs": []},
        {"id": "1010023", "type": 1, "name": "英雄联盟手游", "genre": "竞技", "subs": []},
        {"id": "1010093", "type": 1, "name": "DOTA2", "genre": "竞技", "subs": []},
        {"id": "1010041", "type": 1, "name": "第五人格", "genre": "竞技", "subs": []},
        {"id": "1010331", "type": 1, "name": "跑跑卡丁车", "genre": "竞技", "subs": []},
        {"id": "1010033", "type": 1, "name": "QQ飞车手游", "genre": "竞技", "subs": []},
        {"id": "1010030", "type": 1, "name": "实况足球", "genre": "竞技", "subs": []},
        {"id": "1010005", "type": 1, "name": "云顶之弈", "genre": "策略卡牌", "subs": []},
        {"id": "1010055", "type": 1, "name": "金铲铲之战", "genre": "策略卡牌", "subs": []},
        {"id": "1010397", "type": 1, "name": "炉石传说", "genre": "策略卡牌", "subs": []},
        {"id": "1010061", "type": 1, "name": "三国杀", "genre": "策略卡牌", "subs": []},
        {"id": "1010145", "type": 1, "name": "部落冲突", "genre": "策略卡牌", "subs": []},
        {"id": "1010042", "type": 1, "name": "火影忍者手游", "genre": "角色扮演", "subs": []},
        {"id": "1010039", "type": 1, "name": "原神", "genre": "角色扮演", "subs": []},
        {"id": "1010043", "type": 1, "name": "崩坏：星穹铁道", "genre": "角色扮演", "subs": []},
        {"id": "1010013", "type": 1, "name": "明日方舟", "genre": "角色扮演", "subs": []},
        {"id": "1010364", "type": 1, "name": "逆水寒", "genre": "角色扮演", "subs": []},
        {"id": "1010249", "type": 1, "name": "剑网3", "genre": "角色扮演", "subs": []},
        {"id": "1010150", "type": 1, "name": "魔兽世界", "genre": "角色扮演", "subs": []},
        {"id": "1010053", "type": 1, "name": "梦幻西游", "genre": "角色扮演", "subs": []},
        {"id": "1010092", "type": 1, "name": "地下城与勇士", "genre": "角色扮演", "subs": []},
        {"id": "1010233", "type": 1, "name": "命运方舟", "genre": "角色扮演", "subs": []},
        {"id": "1010011", "type": 1, "name": "蛋仔派对", "genre": "休闲益智", "subs": []},
        {"id": "1010263", "type": 1, "name": "元梦之星", "genre": "休闲益智", "subs": []},
        {"id": "1010010", "type": 1, "name": "球球大作战", "genre": "休闲益智", "subs": []},
        {"id": "1010038", "type": 1, "name": "猛兽派对", "genre": "休闲益智", "subs": []},
        {"id": "1010035", "type": 1, "name": "光遇", "genre": "休闲益智", "subs": []},
        {"id": "1010313", "type": 1, "name": "狼人杀", "genre": "休闲益智", "subs": []},
        {"id": "1010022", "type": 1, "name": "我的世界", "genre": "单机", "subs": []},
        {"id": "1010046", "type": 1, "name": "迷你世界", "genre": "单机", "subs": []},
        {"id": "1010396", "type": 1, "name": "泰拉瑞亚", "genre": "单机", "subs": []},
        {"id": "1010335", "type": 1, "name": "饥荒", "genre": "单机", "subs": []},
        {"id": "1010324", "type": 1, "name": "植物大战僵尸", "genre": "单机", "subs": []},
        {"id": "1010791", "type": 1, "name": "星露谷物语", "genre": "单机", "subs": []},
        {"id": "1010062", "type": 1, "name": "欢乐斗地主", "genre": "棋牌", "subs": []},
    ]

    icons = {
        "聊天": "./qyg1.png",
        "音乐": "./qyg2.png",
        "游戏": "./qyg3.png",
        "二次元": "./qyg4.png",
        "舞蹈": "./qyg5.png",
        "文化": "./qyg6.png",
        "生活": "./qyg7.png",
        "运动": "./qyg8.png",
        "三角洲行动": "./qyg9.png",
        "王者荣耀": "./qyg10.png",
        "无畏契约": "./qyg11.png",
        "英雄联盟": "./qyg12.png",
        "和平精英": "./qyg13.png",
        "火影忍者手游": "./qyg14.png",
        "绝地求生": "./qyg15.png",
        "穿越火线": "./qyg16.png",
        "射击": "./qyg11.png",
        "竞技": "./qyg12.png",
        "单机": "./qyg19.png",
        "棋牌": "./qyg20.png",
        "休闲益智": "./qyg21.png",
        "角色扮演": "./qyg22.png",
        "策略卡牌": "./qyg23.png",
    }

    def init(self, extend=""):
        self.extend = extend
        self.cookie_cache = ""
        self.danmu_map = {}

    def getName(self):
        return "抖音直播"

    def isVideoFormat(self, url):
        return False

    def manualVideoCheck(self):
        return False

    def destroy(self):
        self.danmu_map = {}

    def localProxy(self, param):
        return None

    def _get_cookie(self):
        if self.cookie_cache:
            return self.cookie_cache
        try:
            resp = self.fetch(self.host, headers=self.headers, verify=False)
            cookies = resp.headers.get('set-cookie', '')
            if cookies:
                match = re.search(r'ttwid=([^;]+)', cookies)
                if match:
                    self.cookie_cache = f"ttwid={match.group(1)}"
        except Exception:
            pass
        return self.cookie_cache

    def _get_headers(self):
        cookie = self._get_cookie()
        hd = self.headers.copy()
        hd["Referer"] = self.host
        if cookie:
            hd["Cookie"] = cookie
        return hd

    def _enter_room(self, web_rid, room_id):
        url = "https://live.douyin.com/webcast/room/web/enter/"
        params = {
            "aid": "6383",
            "app_name": "douyin_web",
            "live_id": "1",
            "device_platform": "web",
            "enter_from": "web_live",
            "browser_language": "zh-CN",
            "browser_platform": "Win32",
            "browser_name": "Chrome",
            "browser_version": "120.0.0.0",
            "web_rid": web_rid,
            "room_id_str": room_id,
            "enter_source": "",
            "is_need_double_stream": "false"
        }
        r = self.fetch(url, params=params, headers=self._get_headers(), verify=False)
        data = r.json()
        if not data.get('data', {}).get('data'):
            return None
        return data['data']['data'][0]

    @staticmethod
    def _resolution_map():
        return {
            "FULL_HD1": "蓝光",
            "HD1": "超清",
            "ORIGION": "原画",
            "SD1": "标清",
            "SD2": "高清"
        }

    # ==================== 框架标准方法 ====================

    def homeContent(self, filter):
        classes, _ = self._category_data()
        return {"class": classes, "list": []}

    def _category_data(self):
        cached = _CAT_CACHE.get(self.host)
        if cached and time.time() - cached[0] < 86400 and cached[1]:
            return cached[1], cached[2]
        try:
            data = self._fetch_category()
        except Exception:
            data = None
        classes = self._classes_from(data)
        tree = self._tree_from(data)
        if not classes:
            return self.classes_config, tree
        _CAT_CACHE[self.host] = (time.time(), classes, tree)
        return classes, tree

    def _fetch_category(self):
        headers = dict(self.headers)
        headers["Referer"] = self.host + "/"
        for agent in (self.ua, self.ua_phone):
            headers["User-Agent"] = agent
            try:
                r = self.fetch("https://live.douyin.com/categorynew/4_103", headers=headers, verify=False)
                html = r.text if hasattr(r, "text") else r.content.decode("utf-8", "ignore")
            except Exception:
                continue
            block = _rsc_push(html)
            if not block:
                continue
            try:
                return _rsc_value(block)
            except Exception:
                continue
        return None

    def _classes_from(self, data):
        items = (data.get("categoryData") if isinstance(data, dict) else None) or []
        out = []
        seen = set()
        for item in items:
            part = (item or {}).get("partition") or {}
            pid = str(part.get("id_str") or "")
            ptype = part.get("type")
            title = part.get("title") or ""
            if not pid or ptype is None or not title:
                continue
            tid = "%s_%s" % (ptype, pid)
            if tid in seen:
                continue
            seen.add(tid)
            out.append({"type_id": tid, "type_name": title, "land": 1})
        return out

    def _tree_from(self, data):
        items = (data.get("categoryData") if isinstance(data, dict) else None) or []
        node = None
        for item in items:
            part = (item or {}).get("partition") or {}
            if str(part.get("id_str") or "") == "103":
                node = item
                break
        if not node:
            return None
        kind = str((node.get("partition") or {}).get("type") or "")
        if not kind:
            return None
        subs = []
        for sub in node.get("sub_partition") or []:
            part = (sub or {}).get("partition") or {}
            sid = str(part.get("id_str") or "")
            stype = part.get("type")
            name = part.get("title") or ""
            if not sid or stype is None or not name:
                continue
            children = []
            for game in sub.get("sub_partition") or []:
                inner = (game or {}).get("partition") or {}
                gid = str(inner.get("id_str") or "")
                gtype = inner.get("type")
                gname = inner.get("title") or ""
                if gid and gtype is not None and gname:
                    children.append({"id": gid, "type": gtype, "name": gname})
            subs.append({"id": sid, "type": stype, "name": name, "subs": children})
        return {"id": "%s_103" % kind, "name": "游戏", "subs": subs}

    def _cached_tree(self):
        cached = _CAT_CACHE.get(self.host)
        if cached and time.time() - cached[0] < 86400 and cached[1]:
            return cached[2]
        return None

    def homeVideoContent(self):
        return {}

    def categoryContent(self, tid, pg, filter, extend):
        text = _normalize_tid(str(tid).strip())
        page = _page_number(pg)
        extend = extend if isinstance(extend, dict) else {}

        if text.startswith("douyin/s/"):
            return self._search_keyword(unquote(text[9:]), page)

        picked = str(extend.get("game") or extend.get("cateId") or "").strip()
        if picked:
            return self._path(picked, page)

        if text.startswith("game_"):
            return self._path(text[5:], page)

        game_id = (self._cached_tree() or {}).get("id") or "4_103"
        if text == game_id:
            return self._game_page(page)

        if any(item["type_id"] == text for item in self._cached_classes()):
            return self._rooms(text, page)

        if re.fullmatch(r"\d+_\d+(_\d+_\d+)*", text):
            return self._rooms(text, page)

        if text == "douyin":
            return self._game_page(page)
        raise RuntimeError("未知直播分区")

    def _game_page(self, page):
        tree = self._cached_tree()
        if not tree or not tree.get("subs"):
            tree = {"id": "4_103", "name": "游戏", "subs": list(self.games_config)}
        return self._folders(self._game_folders(tree), page)

    def _game_icon(self, name, genre=""):
        return self.icons.get(name) or self.icons.get(genre) or self.icons.get("游戏") or self.cover

    def _game_folders(self, tree):
        groups = []
        if any(item.get("subs") for item in tree["subs"]):
            for sub in tree["subs"]:
                groups.append({"id": "%s@@%s_%s" % (tree["id"], sub["type"], sub["id"]),
                               "name": sub["name"], "pic": self._game_icon(sub["name"]),
                               "remarks": "游戏题材"})
            return groups
        for theme in self.themes:
            groups.append({"id": "%s@@1_%s" % (tree["id"], theme["id"]),
                           "name": theme["name"], "pic": self._game_icon(theme["name"]),
                           "remarks": "游戏题材"})
        seen = set()
        for game in list(tree["subs"]) + list(self.games_config):
            gid = str(game.get("id") or "")
            if not gid or gid in seen:
                continue
            seen.add(gid)
            gtype = game.get("type") or 1
            groups.append({"id": "%s@@%s_%s" % (tree["id"], gtype, gid),
                           "name": game.get("name") or gid,
                           "pic": self._game_icon(game.get("name") or "", game.get("genre") or ""),
                           "remarks": "热门游戏"})
        return groups

    def _path(self, path, page):
        ident = str(path).strip()
        if re.fullmatch(r"\d+_\d+", ident):
            return self._game_page(page) if ident == "4_103" else self._rooms(ident, page)
        return self._click([part for part in ident.split("@@") if part], page)

    def _click(self, parts, page):
        if not parts:
            raise RuntimeError("抖音分类路径无效")
        if len(parts) == 1:
            return self._game_page(page)
        if len(parts) >= 3:
            return self._rooms("%s_%s_%s" % (parts[0], parts[1], parts[2]), page)
        pieces = str(parts[1]).split("_")
        kind = pieces[0] if pieces else ""
        ident = pieces[1] if len(pieces) > 1 else ""
        node = None
        for item in (self._cached_tree() or {}).get("subs") or []:
            if str(item["type"]) == str(kind) and item["id"] == ident and item.get("subs"):
                node = item
                break
        if not node:
            return self._rooms("%s_%s" % (parts[0], parts[1]), page)
        groups = [{"id": "%s@@%s@@%s_%s" % (parts[0], parts[1], game["type"], game["id"]),
                   "name": game["name"], "pic": self._game_icon(game["name"]),
                   "remarks": "游戏"} for game in node["subs"]]
        return self._folders(groups, page)

    def _folders(self, items, page):
        cards = [{"vod_id": "game_" + item["id"], "vod_name": item["name"],
                  "vod_pic": item.get("pic") or self.cover, "vod_remarks": item.get("remarks") or "",
                  "vod_tag": "folder", "style": dict(self.folder_style)} for item in items]
        return {"list": cards, "page": page, "pagecount": 1, "limit": len(cards) or 20, "total": len(cards)}

    def _rooms(self, cid, page):
        if not re.fullmatch(r"\d+_\d+(_\d+_\d+)*", str(cid)):
            raise RuntimeError("抖音分类编号格式错误")
        partition, kind = _partition_of(cid)
        items = self._partitions(partition, kind, (page - 1) * self.limit) if partition else None
        if items is None:
            if page > 1:
                return {"list": [], "page": page, "pagecount": page, "limit": self.limit, "total": 0}
            items = self._category_rooms(cid)
        cards = [card for card in (self._item_card(item) for item in (items or [])) if card]
        if not cards and page == 1 and not items:
            raise RuntimeError("抖音分类没有获取到直播间")
        return {"list": cards, "page": page,
                "pagecount": page + 1 if len(cards) >= self.limit else page,
                "limit": self.limit, "total": len(cards)}

    def _partitions(self, partition, kind, offset):
        params = {
            "aid": "6383", "app_name": "douyin_web", "live_id": "1",
            "device_platform": "web", "count": str(self.limit), "offset": str(offset),
            "partition": str(partition), "partition_type": str(kind), "req_from": "2",
        }
        headers = dict(self.headers)
        headers["User-Agent"] = self.ua_phone
        headers["Referer"] = self.host + "/"
        try:
            r = self.fetch(self.partition_url, params=params, headers=headers, verify=False)
            data = r.json()
        except Exception:
            return None
        if not isinstance(data, dict) or _to_int(data.get("status_code"), -1) != 0:
            return None
        rooms = (data.get("data") or {}).get("data")
        if not isinstance(rooms, list):
            return None
        return rooms

    def _category_rooms(self, cid):
        headers = dict(self.headers)
        headers["Referer"] = self.host + "/"
        for agent in (self.ua, self.ua_phone):
            headers["User-Agent"] = agent
            try:
                r = self.fetch("https://live.douyin.com/categorynew/%s" % cid, headers=headers, verify=False)
                html = r.text if hasattr(r, "text") else r.content.decode("utf-8", "ignore")
            except Exception:
                continue
            block = _rsc_push(html)
            if not block:
                continue
            try:
                data = _rsc_value(block)
            except Exception:
                continue
            rooms = (data.get("roomsData") or {}) if isinstance(data, dict) else {}
            items = rooms.get("data") if isinstance(rooms, dict) else None
            if isinstance(items, list) and items:
                return items
        return []

    def _item_card(self, item):
        if not isinstance(item, dict):
            return None
        room = item.get("room") if isinstance(item.get("room"), dict) else None
        if room is None and isinstance(item.get("data"), dict):
            room = item["data"]
        room = room or item
        room_id = str(room.get("id_str") or room.get("id") or "")
        if not room_id:
            return None
        owner = room.get("owner") if isinstance(room.get("owner"), dict) else {}
        web_rid = str(item.get("web_rid") or owner.get("web_rid") or "")
        if not web_rid:
            return None
        title = str(room.get("title") or "")
        nickname = str(owner.get("nickname") or "")
        name = title or nickname or web_rid
        if nickname and title and nickname not in title:
            name = "%s - %s" % (nickname, title)
        users = room.get("user_count") or 0
        remark = ("👤" + _count_text(users)) if users else (
            str(item.get("game_tag") or item.get("tag_name") or room.get("video_feed_tag") or "").strip() or "直播中")
        return {
            "vod_id": "%s_%s" % (web_rid, room_id),
            "vod_name": name,
            "vod_pic": _first_url(room.get("cover")) or self.cover,
            "vod_remarks": remark,
            "vod_content": title,
            "style": dict(self.style)
        }

    def _room_info(self, web_rid):
        try:
            room = self._enter_room(web_rid, "")
        except Exception:
            room = None
        if not room:
            room = self._web_rid_room(web_rid)
        return room or None

    def _search_room(self, raw):
        text = str(raw).strip()
        if len(text) >= 15:
            room = self._reflow_room(text)
            if not room:
                return None
            web_rid = str((room.get("owner") or {}).get("web_rid") or "")
            return self._item_card({"web_rid": web_rid, "room": room})
        room = self._room_info(text)
        if not room:
            return None
        web_rid = str((room.get("owner") or {}).get("web_rid") or text)
        return self._item_card({"web_rid": web_rid, "room": room})

    def _web_rid_room(self, web_rid):
        try:
            r = self.fetch("%s/%s" % (self.host, web_rid), headers=self._get_headers(), verify=False)
            html = r.text if hasattr(r, "text") else r.content.decode("utf-8", "ignore")
        except Exception:
            return None
        match = re.search(r'"roomId\\?":\\?"(\d{15,20})', html)
        if not match:
            return None
        return self._reflow_room(match.group(1))

    def _reflow_room(self, room_id):
        params = {"type_id": "0", "live_id": "1", "room_id": str(room_id), "app_id": "1128"}
        headers = dict(self.headers)
        headers["User-Agent"] = self.ua_phone
        headers["Referer"] = self.host + "/"
        try:
            r = self.fetch(self.reflow_url, params=params, headers=headers, verify=False)
            data = r.json()
        except Exception:
            return None
        if not isinstance(data, dict) or _to_int(data.get("status_code"), -1) != 0:
            return None
        return (data.get("data") or {}).get("room")

    def _keyword_marks(self, kw):
        marks = []
        seen = set()
        headers = dict(self.headers)
        headers["User-Agent"] = self.ua_phone
        headers["Referer"] = self.host + "/"
        params = {"keyword": kw, "aid": "6383", "partition_type": "4",
                  "count": str(self.limit), "offset": "0"}
        results = []
        for _ in range(2):
            try:
                r = self.fetch(self.search_url, params=params, headers=headers, verify=False)
                data = r.json()
                results = ((data.get("data") or {}).get("SearchResult") if isinstance(data, dict) else None) or []
            except Exception:
                results = []
            if results:
                break
            time.sleep(0.4)
        for item in results[:4]:
            part = (item or {}).get("partition") or {}
            pid = str(part.get("id_str") or "")
            ptype = part.get("type")
            if not pid or ptype is None:
                continue
            ident = "4_103@@%s_%s" % (ptype, pid)
            if ident not in seen:
                seen.add(ident)
                marks.append(ident)
        for game in self.games_config:
            if kw.lower() in game["name"].lower():
                ident = "4_103@@%s_%s" % (game["type"], game["id"])
                if ident not in seen:
                    seen.add(ident)
                    marks.append(ident)
        for item in self._cached_classes():
            if kw.lower() in item["type_name"].lower() and item["type_id"] not in seen:
                seen.add(item["type_id"])
                marks.append(item["type_id"])
        for theme in self.themes:
            if kw.lower() in theme["name"].lower():
                ident = "4_103@@1_%s" % theme["id"]
                if ident not in seen:
                    seen.add(ident)
                    marks.append(ident)
        return marks[:4]

    def _mark_rooms(self, ident):
        target = ident[5:] if ident.startswith("game_") else ident
        if "@@" in target:
            target = "_".join([part for part in target.split("@@") if part])
        return self._rooms(target, 1)

    def _cached_classes(self):
        cached = _CAT_CACHE.get(self.host)
        if cached and cached[1]:
            return cached[1]
        return self.classes_config

    def _search_keyword(self, kw, page):
        kw = str(kw).strip()
        if not kw:
            return {"list": [], "page": 1, "pagecount": 1, "limit": 1, "total": 0}
        if re.fullmatch(r"\d{9,20}", kw):
            card = self._search_room(kw)
            return {"list": [card] if card else [], "page": 1, "pagecount": 1,
                    "limit": 1, "total": 1 if card else 0}
        if page > 1:
            return {"list": [], "page": page, "pagecount": page, "limit": 1, "total": 0}
        cards = []
        seen = set()
        for ident in self._keyword_marks(kw):
            try:
                result = self._mark_rooms(ident)
            except Exception:
                continue
            for card in result.get("list") or []:
                if card["vod_id"] in seen:
                    continue
                seen.add(card["vod_id"])
                cards.append(card)
                if len(cards) >= 30:
                    break
            if len(cards) >= 30:
                break
        return {"list": cards, "page": 1, "pagecount": 1, "limit": 30, "total": len(cards)}

    def searchContent(self, key, quick, pg="1"):
        return self._search_keyword(str(key).strip(), _page_number(pg))

    def _parse_room_id(self, raw):
        nums = re.findall(r"\d{9,20}", str(raw))
        if not nums:
            return "", ""
        if len(nums) == 1:
            return nums[0], ""
        first, second = nums[0], nums[1]
        if len(second) > len(first):
            return first, second
        return second, first

    def detailContent(self, ids):
        if not ids:
            return {"list": []}
        raw_id = str(ids[0])
        web_rid, room_id = self._parse_room_id(raw_id)
        if not room_id and web_rid:
            info = self._room_info(web_rid)
            room_id = str((info or {}).get("id_str") or (info or {}).get("id") or "")
            web_rid = str(((info or {}).get("owner") or {}).get("web_rid") or web_rid)
        if not room_id:
            return {"list": []}

        try:
            try:
                info = self._enter_room(web_rid, room_id)
            except Exception:
                info = None
            if info is None:
                info = self._reflow_room(room_id)
            if info is None:
                return {"list": []}

            resolution_map = self._resolution_map()

            flv_pull = info.get('stream_url', {}).get('flv_pull_url', {})
            flv_episodes = []
            for k, v in flv_pull.items():
                name = resolution_map.get(k, k)
                self.danmu_map[v] = room_id
                flv_episodes.append(f"{name}${v}")

            hls_pull = info.get('stream_url', {}).get('hls_pull_url_map', {})
            hls_episodes = []
            for k, v in hls_pull.items():
                name = resolution_map.get(k, k)
                self.danmu_map[v] = room_id
                hls_episodes.append(f"{name}${v}")

            vod_play_from = ""
            vod_play_url = ""
            if flv_episodes:
                vod_play_from += "FLV$$$"
                vod_play_url += "#".join(flv_episodes) + "$$$"
            if hls_episodes:
                vod_play_from += "HLS"
                vod_play_url += "#".join(hls_episodes)

            vod_play_from = vod_play_from.rstrip("$$$")
            vod_play_url = vod_play_url.rstrip("$$$")

            vod = {
                "vod_id": raw_id,
                "vod_name": info['title'],
                "vod_pic": info['cover']['url_list'][0],
                "vod_actor": info['owner']['nickname'],
                "vod_content": info['title'],
                "vod_play_from": vod_play_from,
                "vod_play_url": vod_play_url
            }
            return {"list": [vod]}
        except Exception:
            return {"list": []}

    def playerContent(self, flag, id, vipFlags):
        if not id:
            return {"parse": 0, "url": "", "header": self.headers}
        result = {
            "parse": 0,
            "url": id,
            "header": {
                "User-Agent": self.ua,
                "Referer": self.host
            }
        }
        room_id = self.danmu_map.get(id)
        if room_id:
            result["danmaku"] = f"http://127.0.0.1:9978/proxy?do=dydanmu&room_id={room_id}"
        return result

# ==================== 分类页 RSC 解析 ====================
# 抖音的分类树不在接口里，而是埋在 /categorynew 页面的 RSC 数据块中，
# 这里按「找到含 categoryData 的那一块 → 去行号前缀 → 解析 JSON」处理。

_CAT_CACHE = {}


def _bracket_end(text, start):
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                return index
    return -1


def _rsc_push(content):
    mark = "self.__pace_f.push([1,"
    start_from = 0
    while True:
        index = content.find(mark, start_from)
        if index < 0:
            return ""
        start = content.find("[", index)
        if start < 0:
            return ""
        end = _bracket_end(content, start)
        if end < 0:
            return ""
        block = content[start:end + 1]
        start_from = end + 1
        if "categoryData" not in block and "roomsData" not in block:
            continue
        try:
            array = json.loads(block)
            text = array[1] if isinstance(array, list) and len(array) > 1 else None
            if isinstance(text, str) and ("categoryData" in text or "roomsData" in text):
                return block
        except Exception:
            continue


def _deep_object(node, key, depth=0):
    if depth > 32:
        return None
    if isinstance(node, list):
        for item in node:
            found = _deep_object(item, key, depth + 1)
            if found:
                return found
        return None
    if isinstance(node, dict):
        if isinstance(node.get(key), list):
            return node
        for value in node.values():
            found = _deep_object(value, key, depth + 1)
            if found:
                return found
    return None


def _rooms_object(node):
    if isinstance(node, list):
        for item in node:
            found = _rooms_object(item)
            if found:
                return found
        return None
    if isinstance(node, dict):
        if "roomsData" in node:
            return node
        for value in node.values():
            found = _rooms_object(value)
            if found:
                return found
    return None


def _rsc_value(block):
    array = json.loads(block)
    text = array[1] if isinstance(array, list) and len(array) > 1 else ""
    if isinstance(text, str):
        text = re.sub(r"^\d+:", "", text)
    root = json.loads(text)
    categories = _deep_object(root, "categoryData")
    rooms = _rooms_object(root)
    if categories:
        if rooms and rooms.get("roomsData") and not categories.get("roomsData"):
            categories["roomsData"] = rooms["roomsData"]
        return categories
    return rooms or root


def _page_number(value):
    try:
        number = int(str(value).strip())
    except Exception:
        return 1
    return number if number > 0 else 1


def _normalize_tid(text):
    parts = str(text).split("$")
    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
        return "%s_%s" % (parts[1], parts[0])
    return str(text)


def _partition_of(cid):
    parts = str(cid).split("_")
    if len(parts) < 2:
        return "", ""
    return parts[-1], parts[-2]


def _to_int(value, default=-1):
    try:
        return int(value)
    except Exception:
        return default


def _first_url(value):
    if isinstance(value, dict):
        urls = value.get("url_list") or []
    elif isinstance(value, list):
        urls = value
    elif isinstance(value, str):
        return value
    else:
        urls = []
    for url in urls:
        if isinstance(url, str) and url:
            return url
    return ""


def _count_text(value):
    try:
        number = float(value)
    except Exception:
        return ""
    if number <= 0:
        return ""
    if number >= 100000000:
        return "%.1f亿" % (number / 100000000.0)
    if number >= 10000:
        return "%.1f万" % (number / 10000.0)
    return str(int(number))
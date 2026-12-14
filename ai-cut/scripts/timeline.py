"""Typed local frame timeline. Validate editorial constraints before expensive work."""

import argparse
import json
import math
import re
from pathlib import Path

from common import dur, fps, primary, probe, read, run_main
from geometry import check_area, check_inside

RATES = (24, 25, 30, 48, 50, 60)
ROLES = ("voice", "ambience", "fx", "music", "film")
CUES = ("focus", "detent", "air", "sub", "glass", "paper", "lock")


def req(ok, msg):
    if not ok:
        raise ValueError(msg)


def num(x):
    return type(x) in (int, float) and math.isfinite(x)


def vector(x, len_):
    return isinstance(x, list) and len(x) == len_ and all(num(i) for i in x)


def rect(r, normal=False):
    return (
        vector(r, 4)
        and min(r[2:]) > 0
        and (not normal or (min(r) >= 0 and r[0] + r[2] <= 1.000001 and r[1] + r[3] <= 1.000001))
    )


def shown_subs(scene):
    """SRT keeps all speech. A cue already carried by the main artwork may be left out of the burn."""
    omit = set(scene.get("srtOnly", []))
    return [q for q in scene.get("subs", []) if q[0] not in omit]


def interval(row, n):
    a = row.get("at", 0)
    b = row.get("n", n - a)
    return a, a + b


def known(d, fields, where):
    extra = set(d) - set(fields.split())
    req(not extra, f"{where} 不认识字段 {sorted(extra)}")


def color(s):
    return isinstance(s, str) and bool(re.fullmatch(r"[0-9A-Fa-f]{6}", s))


def numeric(d, fields, where):
    for k in fields.split():
        if k in d:
            req(num(d[k]), f"{where} {k} 需数字")


def motion(d, where):
    numeric(d, "opacity yaw pitch roll radius shadow blur", where)
    req(
        0 <= d.get("opacity", 1) <= 1 and 0 <= d.get("shadow", 0) <= 1 and d.get("radius", 0) >= 0,
        where + " 透明度、阴影或圆角无效",
    )
    req(max(abs(d.get(k, 0)) for k in ["yaw", "pitch"]) < 84, where + " 透视角过大")
    req(0 <= d.get("blur", 0) <= 80, where + " blur 应为 0 至 80 像素")
    if "box" in d:
        req(rect(d["box"]), where + " box 需 [x,y,w,h]")


def validate(path, notes=None):
    path = Path(path).resolve()
    t = read(path)
    warns = [] if notes is None else notes
    known(t, "size fps media scenes look keep avoid treatment name", path.name)
    W, H = t["size"]
    rate = t["fps"]
    req(all(type(n) == int and 64 <= n <= 8192 and n % 2 == 0 for n in [W, H]), "尺寸需偶数 64–8192")
    req(type(rate) == int and rate in RATES, "时间线 fps 取 24/25/30/48/50/60，其他源用时间戳重采样")
    style = t.setdefault("look", {})
    known(
        style,
        "bg font captionSize captionY captionWeight captionColor captionX captionWidth captionPlate accent",
        "look",
    )
    for k in ["bg", "accent", "captionColor"]:
        if k in style:
            req(color(style[k]), k + " 颜色需为 RRGGBB")
    numeric(style, "captionX captionY captionSize captionWeight captionWidth", "look")
    if "captionSize" in style:
        req(style["captionSize"] >= 10, "字幕过小")
    req(type(style.get("captionPlate", False)) is bool, "captionPlate 需布尔值")
    req(1 <= style.get("captionWeight", 600) <= 1000, "captionWeight 需在 1–1000")
    for k in ["keep", "avoid"]:
        req(
            isinstance(t.get(k, []), list) and all(isinstance(v, str) and v.strip() for v in t.get(k, [])),
            k + " 需是非空文本组成的列表",
        )
    m = t["media"]
    infos = {}
    uses = {}
    refs = {}
    for mid, asset in m.items():
        known(asset, "path kind mirror mask cursor note source rights", "media." + mid)
        kind = asset["kind"]
        req(
            kind in ("camera", "screen", "audio", "footage", "original", "external", "still"),
            f"{mid} 未知 kind",
        )
        p = (path.parent / asset["path"]).resolve(strict=True)
        req(p.is_file() and p != path, f"{mid} 不是素材")
        asset["path"] = str(p)
        if "mirror" in asset:
            req(type(asset["mirror"]) is bool, mid + " mirror 需布尔值")
        req(not asset.get("mirror") or kind == "camera", mid + " 只允许镜像独立人像")
        if kind == "screen":
            req("mask" in asset, f"{mid} 核查隐私后，登记 mask 区域或明确填 []")
        if kind == "external":
            req(
                all(isinstance(asset.get(k), str) and asset[k].strip() for k in ("source", "rights")),
                mid + " 需要记录素材源和使用依据",
            )
        if "cursor" in asset:
            from pointer import track as pointer_track

            req(kind == "screen" and isinstance(asset["cursor"], str), mid + " cursor 仅支持录屏的真实轨迹")
            cp = (path.parent / asset["cursor"]).resolve(strict=True)
            req(cp.is_file() and cp.suffix.lower() == ".json" and cp != path, mid + " 光标需为本地 JSON")
            asset["cursor"] = str(cp)
            pointer_track(str(cp))
        for r in asset.get("mask", []):
            req(rect(r, True), mid + " 遮挡区需在原图 [0,1] 内")
        if p not in infos:
            infos[p] = probe(p)
        refs[mid] = infos[p]

    def add_note(msg):
        if msg not in warns:
            warns.append(msg)

    offset = 0
    ids = set()
    captions = []
    all_text = []
    cuts = []
    req(t["scenes"], "空时间线")
    for scene in t["scenes"]:
        sid = scene["id"]
        n = scene["n"]
        where = f"镜头 {sid}"
        known(
            scene,
            "id n intent chapter layers sound subs titles bg checks note review_crossings srtOnly",
            where,
        )
        req(
            isinstance(sid, str) and re.fullmatch(r"[\w-]+", sid) and sid not in ids,
            "重复或非法镜头 ID " + str(sid),
        )
        ids.add(sid)
        req(type(n) == int and n > 0, where + " 帧长必须为正整数")
        req(str(scene.get("intent", "")).strip(), where + " 缺意图")
        if "bg" in scene:
            req(color(scene["bg"]), where + " 背景色非法")
        if scene.get("review_crossings"):
            raise ValueError(where + " 切点穿过字幕，请核听并重新分句后清除 review_crossings")
        if not scene.get("layers") and not scene.get("titles"):
            add_note(where + " 无画面，仅背景与字幕")
        cuts.append({"id": sid, "start": offset, "end": offset + n, "intent": scene["intent"]})
        for track in ("layers", "titles", "sound"):
            for j, r in enumerate(scene.get(track, [])):
                tag = f"{sid}.{track}[{j}]"
                req(type(r.get("at", 0)) is int and type(r.get("n", 1)) is int, tag + " 区间需整数帧")
                a, b = interval(r, n)
                length = b - a
                req(type(a) == int and type(b) == int and 0 <= a < b <= n, tag + " 无效区间")
                numeric(r, "in speed db pan fadeIn fadeOut", tag)
                req(r.get("in", 0) >= 0 and r.get("speed", 1) > 0, tag + " 非法起始时间或速度")
                if track == "titles":
                    known(
                        r,
                        "at n text xy size font weight color anchor effect enter exit tracking shadow italic",
                        tag,
                    )
                    req(
                        vector(r["xy"], 2) and num(r["size"]) and r["size"] > 0 and r["text"],
                        tag + " 文字参数",
                    )
                    req(
                        r.get("anchor", "left") in ("left", "center", "right")
                        and r.get("effect", "reveal") in ("hold", "fade", "reveal", "track", "rise"),
                        tag + " 未知排字方式或动效",
                    )
                    if "color" in r:
                        req(color(r["color"]), tag + " 非法颜色")
                    numeric(r, "weight enter exit tracking shadow", tag)
                    req(
                        type(r.get("italic", False)) is bool and 1 <= r.get("weight", 600) <= 1000,
                        tag + " 标题字重或斜体无效",
                    )
                    req(0 <= r.get("shadow", 0) <= 1, tag + " 标题阴影应在 0..1")
                    req(r.get("enter", 0) + r.get("exit", 0) <= length, tag + " 动画长于文字时长")
                    req(
                        isinstance(r["text"], str)
                        and "\n" not in r["text"]
                        and all(type(r.get(k, 0)) is int and r.get(k, 0) >= 0 for k in ["enter", "exit"]),
                        tag + " 每层一个单行标题，入出动画需正整数或 0",
                    )
                    all_text.append(r["text"])
                    continue
                if track == "sound":
                    known(r, "at n src in db pan stream role fadeIn fadeOut cue gainKeys", tag)
                    if "gainKeys" in r:
                        env = r["gainKeys"]
                        req(isinstance(env, list) and len(env) >= 2, tag + " 音量曲线至少需要两个点")
                        last_frame = -1
                        base = r.get("db", -25 if "cue" in r else 0)
                        for point in env:
                            req(
                                vector(point, 2)
                                and type(point[0]) is int
                                and last_frame < point[0] <= length
                                and (last_frame >= 0 or point[0] == 0),
                                tag + " 音量关键帧要从 0 帧起严格递增且在声音段内",
                            )
                            req(
                                -120 <= point[1] <= 36 and point[1] + base <= 36,
                                tag + " 音量关键帧增益越界",
                            )
                            last_frame = point[0]
                    req(r["role"] in ROLES and abs(r.get("pan", 0)) <= 1, tag + " 未知声轨或声像越界")
                    req(
                        r.get("db", 0) <= 36 and min(r.get("fadeIn", 0), r.get("fadeOut", 0)) >= 0,
                        tag + " 无效增益或淡变",
                    )
                    if "cue" in r:
                        req(
                            r["role"] == "fx" and r["cue"] in CUES and "src" not in r, tag + " 音效类型无效"
                        )
                        continue
                else:
                    known(
                        r,
                        "at n src in speed box fit crop focus opacity yaw pitch roll radius shadow keys freeze border pointer pointerEnd shade blur shutter inside",
                        tag,
                    )
                    motion(r, tag)
                    if "pointerEnd" in r:
                        req(
                            "pointer" in r
                            and type(r["pointerEnd"]) is int
                            and 0 < r["pointerEnd"] <= length,
                            tag + " pointerEnd 需是图层内的结束帧",
                        )
                    req(
                        num(r.get("shutter", 0)) and 0 <= r.get("shutter", 0) <= 1,
                        tag + " shutter 取帧长 0..1",
                    )
                    req(num(r.get("shade", 0)) and 0 <= r.get("shade", 0) <= 1, tag + " shade 需在 0..1")
                    req(type(r.get("freeze", False)) is bool, tag + " freeze 需布尔值")
                    req(r.get("fit", "contain") in ("contain", "cover"), tag + " 不支持拉伸")
                    if "focus" in r:
                        req(
                            vector(r["focus"], 2) and all(0 <= z <= 1 for z in r["focus"]),
                            tag + " focus 范围 0..1",
                        )
                    if "crop" in r:
                        req(rect(r["crop"], True), tag + " crop 越界")
                    if "border" in r:
                        req(color(r["border"]), tag + " 边框颜色")
                    prev = -1
                    for key in r.get("keys", []):
                        known(key, "f box opacity yaw pitch roll radius shadow blur ease via", tag)
                        req(
                            type(key["f"]) == int
                            and prev < key["f"] <= length
                            and key.get("ease", "smooth") in ("smooth", "linear", "out", "in", "smoother"),
                            tag + " 关键帧顺序、范围或缓动有误",
                        )
                        motion(key, tag)
                        if "via" in key:
                            req(
                                "box" in key and key["f"] > 0 and vector(key["via"], 2),
                                tag + " via 要和非起始的 box 一起指定一个二维控制点",
                            )
                        prev = key["f"]
                mid = r["src"]
                asset = m[mid]
                info = refs[mid]
                req(
                    asset.get("rights", "").strip().casefold()
                    not in (
                        "reference",
                        "unknown",
                        "blocked",
                        "仅参考",
                        "未知",
                        "未授权",
                        "禁止",
                        "待核实",
                    ),
                    tag + " 素材标为参考或使用依据不清",
                )
                if track == "layers":
                    if "pointer" in r:
                        req(
                            asset.get("cursor") and num(r["pointer"]) and 0 < r["pointer"] <= 6,
                            tag + " 需提供可用光标及合理大小",
                        )
                    st = primary(info, "video")
                    req(st, tag + " 无画面轨")
                    req(
                        st.get("color_transfer") not in ("smpte2084", "arib-std-b67"),
                        tag + " HDR 源须先做经过审看的 SDR 转换",
                    )
                    req(type(r.get("inside", False)) is bool, tag + " inside 需布尔值")
                    if r.get("inside") or (asset["kind"] in ("camera", "screen") and r.get("keys")):
                        check_inside(r, info, W, H, length, tag, add_note)
                    if asset["kind"] == "screen" and (r.get("fit") == "cover" or "crop" in r):
                        add_note(tag + " 核查是否已有完整界面交代以及局部放大的理由")
                    if asset["kind"] in ("footage", "external", "original"):
                        v0 = r.get("in", 0)
                        v1 = v0 + (0 if r.get("freeze") else length * r.get("speed", 1) / rate)
                        for v, w, other in uses.setdefault(asset["path"], []):
                            if min(w, v1) - max(v, v0) > 0.35:
                                add_note(f"{other} 和 {tag} 重用相同源时间段，检查是否有效回扣")
                        uses[asset["path"]].append((v0, v1, tag))
                    if r.get("speed", 1) < 0.95 and fps(st.get("avg_frame_rate")) * r["speed"] < rate - 0.5:
                        add_note(tag + " 慢放将重复采样，回看运动是否顿挫")
                else:
                    idx = r.get("stream", 0)
                    ls = [s for s in info["streams"] if s["codec_type"] == "audio"]
                    req(type(idx) == int and 0 <= idx < len(ls), tag + " 缺少相应音轨")
                    st = ls[idx]
                end = dur(info, st)
                t0 = r.get("in", 0)
                t1 = t0 + length * r.get("speed", 1) / rate
                if end and not (track == "layers" and (asset["kind"] == "still" or r.get("freeze"))):
                    req(t1 <= end + max(0.025, 1 / rate), f"{tag} 源仅 {end:.3f}s，要求至 {t1:.3f}s")
                if end and asset["kind"] != "still":
                    req(t0 < end, tag + " 源入点超过结尾")
        last = 0
        for a, b, c in scene.get("subs", []):
            req(
                type(a) == int and type(b) == int and last <= a < b <= n and c.strip(),
                where + " 字幕重叠、空白或越界",
            )
            if (b - a) / rate < 0.6 or sum(
                0.5 if ord(u) < 128 else 1.0 for u in c.replace(" ", "")
            ) * rate / (b - a) > 10:
                add_note(f"{sid} 复查读速 {c[:14]}")
            last = b
            all_text.append(c)
            captions.append([a + offset, b + offset, c])
        omit = scene.get("srtOnly", [])
        req(
            isinstance(omit, list)
            and all(type(k) is int for k in omit)
            and len(omit) == len(set(omit))
            and set(omit) <= {q[0] for q in scene.get("subs", [])},
            sid + " srtOnly 需列出本镜字幕的起始帧，不得重复",
        )
        for e in scene.get("checks", []):
            known(e, "name click visible verdict hold end layer sourceTime roi", sid + ".checks")
            req(isinstance(e.get("name"), str) and e["name"].strip(), sid + " 操作需命名")
            v = e["visible"]
            ver = e.get("verdict", v)
            end = e.get("end", n)
            req(
                all(type(u) == int for u in [v, ver, end, e.get("click", 0), e.get("hold", 0)])
                and 0 <= e.get("click", 0) <= v <= ver < end <= n
                and end - v >= e.get("hold", 0) >= 0,
                f"{sid} {e['name']} 操作、可见结果、评价或可读停留不合序",
            )
            if "roi" in e:
                req(
                    "layer" in e and rect(e["roi"], True) and e.get("name"),
                    sid + " roi 需附目标画面层和原画归一化坐标",
                )
            if "sourceTime" in e:
                req("layer" in e and num(e["sourceTime"]), sid + " 需给出目标画面层和实录秒数")
            if "layer" in e:
                req(
                    type(e["layer"]) == int and 0 <= e["layer"] < len(scene["layers"]),
                    sid + " 结果画面图层序号无效",
                )
                layer = scene["layers"][e["layer"]]
                a, b = interval(layer, n)
                req(a <= v < end <= b, sid + " 结果没有在对应画面区间内")
                if "click" in e:
                    req(a <= e["click"] < b, sid + " 点击不在对应画面区间内")
                if "roi" in e:
                    check_area(t, scene, e, refs, add_note)
                if "sourceTime" in e:
                    expected = a + round(
                        (e["sourceTime"] - layer.get("in", 0)) * rate / layer.get("speed", 1)
                    )
                    if layer.get("freeze") or t["media"][layer["src"]]["kind"] == "still":
                        req(
                            abs(e["sourceTime"] - layer.get("in", 0)) <= 1 / rate,
                            sid + " 定格帧与实录标记不符",
                        )
                    else:
                        req(abs(v - expected) <= 1, sid + " 结果与实录标记未对齐")
        offset += n
    txt = "\n".join(all_text)
    for s in t.get("keep", []):
        req(s in txt, "遗漏指定文字 " + s)
    for s in t.get("avoid", []):
        req(s not in txt, "仍存在已删除文字 " + s)
    return t, dict(
        frames=offset,
        fps=rate,
        seconds=offset / rate,
        size=t["size"],
        cuts=cuts,
        captions=captions,
        flags=warns,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan")
    p.add_argument("--typeset", action="store_true", help="用最终字体核对字形和字幕宽度")
    args = p.parse_args()
    t, summary = validate(args.plan)
    if args.typeset:
        from visual import preflight

        summary["flags"].extend(preflight(t))
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    run_main(main)

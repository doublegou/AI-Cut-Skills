"""Locate candidate takes for a Chinese script or audit a timed SRT against independent speech."""

import argparse
import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np
from common import digest, parse_srt, protect, read, run_main, save
from timeline import req

TOKENS = re.compile(r"[a-z]+|\d+(?:[.]\d+)*|[%℃]|[^\W_]", re.UNICODE)
SENSITIVE = re.compile(
    r"[a-z0-9%]|[零一二三四五六七八九十百千万亿两没不未无非仅都超约比]|至少|最多|最长|上限|最低|最高|只能|以下|以上|之前|之后|全部|将近"
)
CONDITION = re.compile(
    r"(?:无须|无需|不再|不必|不要|没有|还没|并非|至多|最多|最低|最长|最高|至少|只能|大约|将近|未|无|非|不|没|仅|约)$"
)


def tokenize(text):
    return TOKENS.findall(unicodedata.normalize("NFKC", text).casefold())


def script(path):
    if path.suffix.lower() == ".srt":
        return [{"text": s, "expected_sec": [a, b]} for a, b, s in parse_srt(path)]
    rows = []
    for i, paragraph in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not paragraph.strip() or re.match(r"^\s*#{1,6}\s", paragraph):
            continue
        for sentence in re.split(r"(?<=[。！？!?；;])|(?<=\.)\s+(?=[A-Za-z])", paragraph):
            sentence = sentence.strip()
            if not tokenize(sentence):
                continue
            if len(tokenize(sentence)) <= 30:
                rows.append(dict(text=sentence, line=i))
                continue
            group = ""
            for phrase in re.split("(?<=[，,])", sentence):
                if len(tokenize(group)) >= 9 and len(tokenize(group + phrase)) > 23:
                    rows.append(dict(text=group, line=i))
                    group = ""
                group += phrase
            if tokenize(group):
                rows.append(dict(text=group, line=i))
    return rows


def timed(rows):
    text = []
    marks = []
    for row in rows:
        label = row["id"]
        words = row.get("words", [])
        # Whisper can split an English name across many segments. Preserve
        # the packet range instead of assigning the whole line's timestamps.
        tokens = tokenize(row["text"])
        pieces = [("".join(tokenize(w)), a, b, score) for a, b, w, score in words]
        text.extend(tokens)
        if not pieces or "".join(v[0] for v in pieces) != "".join(tokens):
            a, b = row["start"], row["end"]
            req(0 <= a <= b, "转写时间无效")
            marks.extend([(a, b, label, "line", None)] * len(tokens))
            continue
        by_char = []
        for part, a, b, score in pieces:
            req(0 <= a <= b, "转写时间无效")
            by_char.extend([(a, b, score)] * len(part))
        offset = 0
        for token in tokens:
            span = by_char[offset : offset + len(token)]
            marks.append(
                (
                    min(x[0] for x in span),
                    max(x[1] for x in span),
                    label,
                    "word",
                    min((x[2] for x in span if x[2] is not None), default=None),
                )
            )
            offset += len(token)
    return text, marks


def distance(query, stream, free_start):
    """Levenshtein costs at every end boundary, with an optional free initial skip.

    Each row computes deletion and substitution first. A prefix minimum then closes
    all insertion paths, avoiding a Python loop over the whole source per character.
    """
    k = np.arange(len(stream) + 1, dtype=np.int32)
    prev = np.zeros_like(k) if free_start else k
    for c in query:
        step = prev + 1
        step[1:] = np.minimum(step[1:], prev[:-1] + (stream != c))
        prev = np.minimum.accumulate(step - k) + k
    return prev


def hits(q, v):
    m = len(q)
    if not m or not len(v):
        return []
    costs = distance(q, v, True)
    # Fuzzy related readings are useful leads. Tiny utterances have too little
    # identifying content to tolerate arbitrary single-token substitutions.
    threshold = int(m * 0.42) if m >= 4 else 0
    ends = np.flatnonzero(
        (costs <= threshold) & (costs <= np.r_[costs[1:], m + 1]) & (costs <= np.r_[m + 1, costs[:-1]])
    )
    candidates = []
    for j in sorted(ends.tolist(), key=lambda i: (costs[i], i)):
        if any(a < j <= b or abs(j - b) < max(1, m * 0.45) for _, a, b in candidates):
            continue
        chunk = v[max(0, j - 2 * m - 2) : j][::-1]
        dist = distance(q[::-1], chunk, False)
        # Do not borrow the previous sentence's tail to stand in for a
        # missing filler. Neighboring qualifiers are checked separately.
        k = int(np.argmin(dist))
        a = j - k
        if k > 0 and not any(min(b, j) - max(l, a) > 0.45 * min(k, b - l) for _, l, b in candidates):
            candidates.append((int(dist[k]), a, j))
        if len(candidates) >= 12:
            break
    return candidates


def changes(q, actual):
    return [
        {"script": "".join(q[i:j]), "heard": "".join(actual[k:l])}
        for op, i, j, k, l in SequenceMatcher(None, q, actual, autojunk=False).get_opcodes()
        if op != "equal"
    ]


def match(data, lines, timed_srt=False):
    original = data["lines"]
    words, marks = timed(original)
    req(words, "没有可对照的转写。请用独立转写或已有的原声字幕")
    names = {s: i for i, s in enumerate(sorted(set(words)))}
    encoded = np.array([names[s] for s in words], dtype=np.int32)
    starts = np.array([m[0] for m in marks])
    ends = np.array([m[1] for m in marks])
    rows = []
    covered = set()
    prior = None
    for number, line in enumerate(lines, 1):
        wanted = tokenize(line["text"])
        if not wanted:
            continue
        required = np.array([names.get(w, -1) for w in wanted], dtype=np.int32)
        s, e = 0, len(words)
        if timed_srt:
            l, r = line["expected_sec"]
            valid = np.flatnonzero((starts < r + 0.85) & (ends > l - 0.85))
            if valid.size:
                s, e = int(valid[0]), int(valid[-1] + 1)
            else:
                e = 0
        found = []
        for cost, first, last in hits(required, encoded[s:e]):
            first += s
            last += s
            refs = marks[first:last]
            a, b = min(v[0] for v in refs), max(v[1] for v in refs)
            actual = words[first:last]
            diff = changes(wanted, actual)
            issues = []
            if any(SENSITIVE.search(d["script"] + d["heard"]) for d in diff):
                issues.append("数字、英文、否定或范围词有出入")
            if any(not d["heard"] and len(tokenize(d["script"])) >= 3 for d in diff):
                issues.append("有连续缺字，检查前后是否另录")
            if first and marks[first - 1][1] + 0.3 >= a:
                prefix = "".join(words[max(0, first - 3) : first])
                m = CONDITION.search(prefix)
                if m and not "".join(wanted).startswith(m.group(0)):
                    issues.append("核听前置限定 " + m.group(0))
            if any(left[1] + 0.9 < right[0] for left, right in zip(refs, refs[1:])):
                issues.append("跨停顿，检查重录")
            if any(v[4] is not None and v[4] < 0.3 for v in refs):
                issues.append("低置信词")
            timing = "line" if any(v[3] == "line" for v in refs) else "word"
            if (
                timed_srt
                and timing == "word"
                and (a > l + 0.5 or b < r - 0.85 or a < l - 0.5 or b > r + 0.5)
            ):
                issues.append("核对声画和字幕起止")
            ids = list(dict.fromkeys(v[2] for v in refs))
            if any(
                set(ids).intersection(pair.get("lines", []))
                and pair["onsets"][-1] >= a - 0.55
                and pair["onsets"][0] < b
                for pair in data.get("possible_restart", [])
            ):
                issues.append("附近两次起音相似")
            found.append(
                dict(
                    range_sec=[a, b],
                    timing=timing,
                    source_ids=ids,
                    edit_distance=cost,
                    heard_tokens="".join(actual),
                    differences=diff,
                    listen=issues,
                )
            )
        if timed_srt:
            found.sort(key=lambda c: (c["edit_distance"], abs(c["range_sec"][0] - l)))
        found = found[:4]
        flags = []
        if not found:
            flags.append("未定位")
        else:
            best = found[0]
            covered.update(best["source_ids"])
            now = best["range_sec"][0]
            if len(found) > 1 and found[1]["edit_distance"] <= best["edit_distance"] + max(
                1, len(wanted) * 0.18
            ):
                flags.append("存在多个相近读法")
            if prior is not None and prior > now + 0.4:
                flags.append("所选候选逆序")
            if best["differences"]:
                flags.append("字词差异")
            flags += best["listen"]
            prior = now
        rows.append(dict(index=number, **line, units=len(wanted), review=flags, candidates=found))
    req(rows, "稿子没有可匹配的正文")
    return dict(
        ai_cut_alignment=1,
        timed=timed_srt,
        rows=rows,
        unmatched_lines=[x["id"] for x in original if x["id"] not in covered],
        notice="候选按转写差异排列，不代表表演质量。时间来自识别词或整行，不可直接当剪口。未命中只说明文字未找到。未覆盖行、歧义、限定词和口误都要核听。",
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("voice", help="独立 voice 转写 JSON")
    p.add_argument("script", type=Path, help="UTF-8 稿子或 SRT")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--timed", action="store_true", help="仅在 SRT 与独立实录转写属同一时钟时使用")
    a = p.parse_args()
    data = read(a.voice)
    req(data.get("ai_cut_voice") == 1, "需要 voice 的输出")
    req(not a.timed or a.script.suffix.lower() == ".srt", "--timed 需要同一时钟的 SRT")
    req(not a.timed or data.get("method") != "srt", "需用原声独立转写来核对 SRT，不能用字幕自己证明自己")
    out = protect(a.out, [a.voice, a.script, data["path"]], [".json"])
    req(not out.exists() or read(out).get("ai_cut_alignment") == 1, "请换用其他输出文件名")
    result = match(data, script(a.script), a.timed)
    result.update(voice_sha256=digest(a.voice), script_sha256=digest(a.script))
    save(out, result)
    n = sum(bool(r["candidates"]) for r in result["rows"])
    print(
        f"定位 {n}/{len(result['rows'])} 句，{sum(bool(r['review']) for r in result['rows'])} 句建议复听 · {out}"
    )


if __name__ == "__main__":
    run_main(main)

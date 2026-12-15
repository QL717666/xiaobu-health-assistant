"""知识库检索：标题感知切分 + 中文二元组 BM25（零依赖，无外部向量库）。

为什么不用向量库：
- 语料规模只有 4~5 万字，BM25 足够快且可解释；
- 检查现场不需要下载模型、不需要 GPU、不依赖网络；
- 报告里可以明确写出"为什么选 BM25"，比堆一个用不明白的向量库更站得住。

切分策略：
- 按 `## ` 二级标题切小节，小节内按空行切段落再装箱到 ~420 字；
- 相邻块保留 80 字重叠，避免答案被切断；
- 每块带 doc / section / tags 元数据，回答时可以标注来源。
"""

import json
import math
import re
from collections import Counter
from pathlib import Path

from config import KNOWLEDGE_DIR

CHUNK_SIZE = 420
CHUNK_OVERLAP = 80
TOP_K = 3
MIN_SCORE = 1.2          # 低于这个分数认为"没检索到"
CACHE_PATH = Path(__file__).resolve().parent / "data" / "kb_index.json"

# 口语 → 规范词的扩展表（查询改写的最小可用版本）
SYNONYMS = {
    "睡不着": ["失眠", "入睡困难"],
    "失眠": ["睡眠卫生", "入睡"],
    "睡眠": ["睡眠卫生", "作息"],
    "熬夜": ["作息", "睡眠不足"],
    "早八": ["早晨", "起床", "作息"],
    "胖": ["体重", "肥胖", "减脂"],
    "减肥": ["减脂", "能量", "体重"],
    "喝水": ["饮水", "水量", "补水"],
    "喝多少水": ["饮水", "水量"],
    "水": ["饮水", "补水"],
    "盐": ["食盐", "钠", "少盐"],
    "糖": ["添加糖", "含糖饮料"],
    "拉肚子": ["腹泻", "肠胃"],
    "发烧": ["发热", "体温"],
    "感冒": ["流感", "上呼吸道"],
    "头晕": ["低血糖", "贫血", "中暑"],
    "没胃口": ["食欲", "饮食"],
    "心慌": ["心悸", "焦虑"],
    "紧张": ["焦虑", "考试焦虑"],
    "焦虑": ["压力", "情绪", "放松"],
    "抑郁": ["情绪低落", "求助", "心理咨询"],
    "情绪": ["心理", "压力"],
    "室友": ["人际", "宿舍", "边界"],
    "腰酸": ["久坐", "颈椎", "拉伸"],
    "背痛": ["久坐", "颈椎", "拉伸"],
    "久坐": ["坐姿", "起身活动"],
    "增肌": ["抗阻", "力量训练", "蛋白质"],
    "受伤": ["运动损伤", "冰敷"],
    "emo": ["情绪", "抑郁"],
    "难受": ["情绪", "身体不适"],
    "跑步": ["有氧", "800米", "配速"],
    "体测": ["800米", "1000米", "立定跳远", "肺活量"],
    "降温": ["气温", "保暖", "穿衣"],
    "下雨": ["降水", "降雨", "带伞"],
    "台风": ["预警", "停课"],
    "潮湿": ["回南天", "湿度", "防潮"],
    "晒": ["紫外线", "防晒"],
    "外卖": ["饮食", "油盐"],
    "食堂": ["饮食", "打菜"],
    "报告": ["学术诚信", "引用"],
    "考试": ["备考", "考试焦虑"],
    "论文": ["引用", "学术"],
}


# ---------------- 解析与切分 ----------------

def _parse_front_matter(text: str) -> tuple[dict, str]:
    meta: dict = {}
    if not text.startswith("---"):
        return meta, text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return meta, text
    for line in parts[1].splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta, parts[2].lstrip("\n")


def _split_sections(body: str) -> list[tuple[str, str]]:
    """按二级标题切小节，返回 [(标题, 正文)]。"""
    sections: list[tuple[str, list[str]]] = []
    title = "概述"
    buf: list[str] = []
    for line in body.splitlines():
        if line.startswith("## "):
            if buf:
                sections.append((title, buf))
            title = line[3:].strip()
            buf = []
        else:
            buf.append(line)
    if buf:
        sections.append((title, buf))

    out = []
    for t, lines in sections:
        text = "\n".join(lines).strip()
        if text:
            out.append((t, text))
    return out


def _pack(text: str) -> list[str]:
    """段落装箱成块，带重叠。"""
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[str] = []
    buf = ""
    for p in paras:
        if not buf:
            buf = p
        elif len(buf) + len(p) + 1 <= CHUNK_SIZE:
            buf += "\n" + p
        else:
            chunks.append(buf)
            tail = buf[-CHUNK_OVERLAP:] if len(buf) > CHUNK_OVERLAP else buf
            buf = tail + "\n" + p
    if buf:
        chunks.append(buf)
    return chunks


def load_chunks(use_cache: bool = False) -> list[dict]:
    """读取 knowledge/*.md，输出带元数据的块列表。"""
    if use_cache and CACHE_PATH.exists():
        try:
            return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass

    chunks: list[dict] = []
    # 只索引正文语料（01-xx.md ~ 99-xx.md），清单、说明类文件不进检索库
    files = sorted(
        p for p in KNOWLEDGE_DIR.glob("*.md") if re.match(r"^\d{2}-", p.name)
    )
    for path in files:
        raw = path.read_text(encoding="utf-8", errors="ignore")
        meta, body = _parse_front_matter(raw)
        doc = meta.get("doc") or path.stem
        tags = [t.strip() for t in (meta.get("tags") or "").split(",") if t.strip()]
        source = meta.get("source") or ""
        for section, text in _split_sections(body):
            for i, piece in enumerate(_pack(text)):
                chunks.append({
                    "id": f"{path.stem}#{len(chunks)}",
                    "file": path.name,
                    "doc": doc,
                    "section": section,
                    "part": i,
                    "text": piece,
                    # 索引时把「文档名 + 小节标题」也算进去：
                    # 标题往往就是最准的关键词（如「3. 外卖的高油高盐藏在哪里」）
                    "index": f"{doc} {section} {piece}",
                    "tags": tags,
                    "source": source,
                })
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(json.dumps(chunks, ensure_ascii=False), encoding="utf-8")
    return chunks


# ---------------- 分词与 BM25 ----------------

_CJK = re.compile(r"[\u4e00-\u9fff]+")
_TOKEN = re.compile(r"[\u4e00-\u9fff]+|[A-Za-z]+|\d+")


def tokenize(text: str) -> list[str]:
    """中文按二元组切，英文数字按整词。无需分词词典。"""
    tokens: list[str] = []
    for m in _TOKEN.finditer(text.lower()):
        s = m.group()
        if _CJK.match(s):
            if len(s) == 1:
                tokens.append(s)
            else:
                tokens.extend(s[i:i + 2] for i in range(len(s) - 1))
        else:
            tokens.append(s)
    return tokens


class BM25:
    def __init__(self, docs_tokens: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.tokens = docs_tokens
        self.k1, self.b = k1, b
        self.n = len(docs_tokens)
        self.avgdl = sum(len(d) for d in docs_tokens) / max(1, self.n)
        self.tf = [Counter(d) for d in docs_tokens]
        df = Counter()
        for d in docs_tokens:
            for t in set(d):
                df[t] += 1
        self.idf = {
            t: math.log(1 + (self.n - c + 0.5) / (c + 0.5)) for t, c in df.items()
        }

    def score(self, query_tokens: list[str], i: int) -> float:
        tf = self.tf[i]
        dl = len(self.tokens[i])
        total = 0.0
        for t in dict.fromkeys(query_tokens):     # 去重，避免长查询主导
            f = tf.get(t, 0)
            if not f:
                continue
            idf = self.idf.get(t, 0.0)
            total += idf * f * (self.k1 + 1) / (
                f + self.k1 * (1 - self.b + self.b * dl / self.avgdl))
        return total

    def top(self, query_tokens: list[str], k: int) -> list[tuple[int, float]]:
        scored = [(i, self.score(query_tokens, i)) for i in range(self.n)]
        scored = [x for x in scored if x[1] > 0]
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:k]


_index: dict | None = None


def build(force: bool = False) -> dict:
    global _index
    if _index is not None and not force:
        return _index
    chunks = load_chunks()
    _index = {
        "chunks": chunks,
        "bm25": BM25([tokenize(c.get("index") or c["text"]) for c in chunks]),
    }
    return _index


def expand(query: str) -> list[str]:
    """口语扩展：把学生常用说法映射到知识库里的规范表述。"""
    tokens = tokenize(query)
    for phrase, extras in SYNONYMS.items():
        if phrase in query:
            for e in extras:
                tokens.extend(tokenize(e))
    return tokens


def search(query: str, k: int = TOP_K) -> list[dict]:
    """返回最相关的若干块，附带分数。低于阈值返回空列表。"""
    idx = build()
    if not idx["chunks"]:
        return []
    tokens = expand(query)
    hits = idx["bm25"].top(tokens, k * 4)          # 多召回一些再截断
    results = []
    seen: set[tuple[str, str]] = set()
    for i, score in hits:
        if score < MIN_SCORE:
            continue
        c = idx["chunks"][i]
        key = (c["doc"], c["section"])
        if key in seen:            # 同一小节的相邻块只保留得分最高的那块
            continue
        seen.add(key)
        results.append({**c, "score": round(score, 2)})
        if len(results) >= k:
            break
    return results


def answer_context(query: str, k: int = TOP_K) -> tuple[str, list[dict]]:
    """给大模型用的上下文片段，带来源编号。"""
    hits = search(query, k)
    if not hits:
        return "", []
    blocks = []
    for n, h in enumerate(hits, 1):
        blocks.append(f"[{n}]（{h['doc']}·{h['section']}）\n{h['text']}")
    return "\n\n".join(blocks), hits


def stats() -> dict:
    idx = build()
    chunks = idx["chunks"]
    return {
        "docs": len({c["file"] for c in chunks}),
        "chunks": len(chunks),
        "avg_chars": round(sum(len(c["text"]) for c in chunks) / max(1, len(chunks))),
        "total_chars": sum(len(c["text"]) for c in chunks),
    }

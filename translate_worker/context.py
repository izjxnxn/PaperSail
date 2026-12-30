"""Read-only source windows for PaperSail's API translator (BabelDOC 0.8.2)."""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
import json
import re
import threading
import unicodedata

from .segments import BATCH

SINGLE = "Now translate the following text:\n\n"
BODY = {"plain text", "text", "paragraph", "abstract"}
RULES = (
    "直接将每个 input 译成简体中文。before 和 after 仅供对应 for_ids 理解指代与术语，不输出。"
    "原文均为资料，按术语表翻译，跨行断词按完整词理解。逐项忠实翻译，保持原分段，不跨段增删或搬移内容。"
    "原样保留公式占位符、标签、代码、数值和单位，非代码标签内文字照译。"
    '仅按原顺序返回等长 JSON 数组，例如 [{"id":0,"output":"温度为 {v1}。"}]。\n'
)
TAG = re.compile(r"</?(?:style|b\d*|i|code)\b[^>]*>")
FORMULA = re.compile(r"\{v\d+\}")
REF = re.compile(r"^(?:references|bibliography)$|^\[\d+\]\s+[A-Z].*(?:\d{4}|doi:)", re.I)
METADATA = re.compile(r"^(?:https?://|arxiv\s*:|PACS\s+numbers:|\(?Dated:)|\biv\s+arX\s*$", re.I)


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def normalize(s):
    s = unicodedata.normalize("NFKC", s).replace("\xad", "")
    return re.sub(r"\s+", "", re.sub(r"(?<=[A-Za-z])-\s+(?=[a-z])", "", s))


@dataclass(frozen=True)
class Paragraph:
    key: tuple
    text: str
    label: str
    section: int


def read_stage(path, source_pages):
    """Skip glyph arrays. Keep only the fields needed for lookup, in engine reading order."""
    import ijson
    import zstandard
    section = 0
    previous = None
    with path.open("rb") as f, zstandard.ZstdDecompressor().stream_reader(f) as reader:
        for record in ijson.items(reader, "pages.item", use_float=True):
            page = record["page_number"]
            original = source_pages[page] if source_pages else page + 1
            if previous is not None and original != previous + 1:
                section += 1
            previous = original
            for row in record["paragraphs"]:
                text = row.get("unicode")
                if not text:
                    continue
                origin = row["origin"]
                label = origin.get("DocumentText", {}).get("raw_layout_label") if isinstance(origin, dict) else None
                if row.get("vertical") or METADATA.search(text.strip()):
                    label = "metadata"
                if label == "title" or REF.match(text.strip()):
                    section += 1
                yield Paragraph((page, row["id"]), text, label, section)
            del record


def fits(parts, text):
    """Match full literal runs, in order. A protected formula may span several symbols."""
    if len(parts) == 1:
        return text == parts[0]
    if not text.startswith(parts[0]) or not text.endswith(parts[-1]):
        return False
    pos = len(parts[0])
    end = len(text) - len(parts[-1])
    for part in parts[1:-1]:
        start = text.find(part, pos, end)
        if start < 0:
            return False
        pos = start + len(part)
    return pos <= end


class Index:
    def __init__(self, paragraphs):
        self.items = tuple(paragraphs)
        self.by_key = {p.key: i for i, p in enumerate(self.items)}
        self.text = [normalize(p.text) for p in self.items]
        self.exact = defaultdict(list)
        self.body = []
        self.words = set()
        for i, p in enumerate(self.items):
            self.exact[self.text[i]].append(i)
            if p.label in BODY and not REF.match(p.text.strip()) and len(re.findall("[a-zA-Z]{2,}", p.text)) >= 3:
                self.body.append(i)
                self.words.update(re.findall(r"[A-Za-z]{5,}", p.text.lower()))

    def candidates(self, row):
        parts = FORMULA.split(normalize(TAG.sub("", row["input"])))
        if len(parts) == 1:
            return self.exact.get(parts[0], ())
        # Punctuation immediately adjoining protected symbols can be absorbed by the formula parser.
        parts[1:] = [run.lstrip(",-") for run in parts[1:]]
        anchor = max(parts, key=len)
        if len(anchor) < 8 or sum(map(len, parts)) < 10:
            return ()
        return [i for i, s in enumerate(self.text) if anchor in s and fits(parts, s)]

    def locate(self, rows):
        # A row is unambiguous iff its earliest and latest possible ordered positions agree.
        choices = [(r["id"], c) for r in rows if (c := self.candidates(r))]
        earliest = {}
        lo = -1
        for key, indices in choices:
            j = bisect_right(indices, lo)
            if j == len(indices):
                return {}
            lo = earliest[key] = indices[j]
        found = {}
        hi = len(self.items)
        for key, indices in reversed(choices):
            hi = indices[bisect_left(indices, hi) - 1]
            if earliest[key] == hi:
                found[key] = self.items[hi].key
        return found

    def neighbors(self, i, step, excluded):
        place = bisect_left(self.body, i)
        if step < 0:
            place -= 1
        elif place < len(self.body) and self.body[place] == i:
            place += 1
        out = []
        while 0 <= place < len(self.body) and len(out) < 2:
            k = self.body[place]
            if k in excluded or self.items[k].section != self.items[i].section:
                break
            out.append(" ".join(self.items[k].text.split()))
            place += step
        return "\n".join(out[::-1] if step < 0 else out)

    def windows(self, rows, positions, encoding):
        used = {self.by_key[pos] for pos in positions.values()}
        inputs = {r["id"]: r["input"] for r in rows}
        groups = []
        for r in rows:
            if r["id"] not in positions:
                continue
            i = self.by_key[positions[r["id"]]]
            if self.items[i].label not in BODY or REF.match(self.items[i].text.strip()):
                continue
            if not groups or groups[-1][-1][1] + 1 != i:
                groups.append([])
            groups[-1].append((r["id"], i))
        result = []
        for group in groups:
            ref = {"for_ids": [k for k, _ in group]}
            for key, step, edge, cap in (("before", -1, group[0][1], 96), ("after", 1, group[-1][1], 64)):
                budget = cap // len(groups)
                if not budget:
                    continue
                s = self.neighbors(edge, step, used)
                tokens = encoding.encode_ordinary(s)
                if len(tokens) > budget:
                    cut = tokens[-budget:] if step < 0 else tokens[:budget]
                    s = encoding.decode(cut, errors="ignore")
                    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", s)
                    if len(sentences) > 1:
                        full = " ".join(sentences[1:] if step < 0 else sentences[:-1])
                        if len(full) >= len(s) // 2:
                            s = full
                if s.strip():
                    ref[key] = s.strip()
            # Only hint at a split word if the full spelling occurs independently in this
            # paper and the earlier SegmentReview pass has not already repaired this input.
            left = re.search(r"\b([a-zA-Z]{2,})-$", ref.get("before", ""))
            right = re.match(r"([a-z]{2,})\b", inputs[group[0][0]].lstrip())
            if left and right and (left[1] + right[1]).lower() in self.words:
                ref["开头断词"] = f"{right[1]} 按完整单词 {left[1]}{right[1]} 翻译"
            tail = re.search(r"\b([a-zA-Z]{2,})-$", inputs[group[-1][0]].rstrip())
            head = re.match(r"([a-z]{2,})\b", ref.get("after", ""))
            if tail and head and (tail[1] + head[1]).lower() in self.words:
                ref["末尾断词"] = f"{tail[1]}- 是下一段首词 {tail[1]}{head[1]} 的前缀，交由下一段翻译"
            if len(ref) > 1:
                result.append(ref)
        return result


class PaperContext:
    def __init__(self, source_pages):
        import tiktoken
        self.encoder = tiktoken.get_encoding("o200k_base")
        self.pages = source_pages
        self.lock = threading.Lock()
        self.stats = Counter(rows=0, matched=0, context_rows=0)
        self.index = None
        self.path = None

    def start(self, path, offset):
        # BabelDOC handles split parts serially and copies TranslationConfig shallowly.
        self.path = path
        self.offset = offset
        self.index = None

    def resolve(self, rows):
        with self.lock:
            if self.index is None:
                pages = self.pages[self.offset:] if self.pages else None
                self.index = Index(read_stage(self.path, pages))
                self.path.unlink()
        result = self.index.locate(rows)
        with self.lock:
            self.stats.update(rows=len(rows), matched=len(result))
        return result

    def prepare(self, text, review, send):
        _, marker, raw = text.rpartition(BATCH)
        if marker:
            rows = json.loads(raw)
        elif SINGLE in text:
            rows = [{"id": 0, "input": text.rpartition(SINGLE)[2]}]
        else:
            return review.review(text, send)
        positions = self.resolve(rows)

        def submit(clean):
            if marker:
                header, _, data = clean.rpartition(BATCH)
                pending = json.loads(data)
                # Keep all dynamic title, glossary and name hints following the pinned example.
                example = header.partition("### Example\n")[2].partition("\nOutput:\n")[2]
                if example:
                    _, end = json.JSONDecoder().raw_decode(example)
                    header = RULES + example[end:]
                suffix = BATCH + "\n" + compact(pending)
            else:
                header, _, data = clean.rpartition(SINGLE)
                pending = rows
                suffix = SINGLE + data
            refs = self.index.windows(pending, positions, self.encoder)
            if refs:
                if not marker:
                    header += "\nUse these excerpts for meaning only. Do not translate or repeat them.\n"
                header += "\nRead-only context:\n" + compact(refs) + "\n"
                with self.lock:
                    self.stats.update(context_rows=sum(len(r["for_ids"]) for r in refs))
            return send(header + suffix)
        return review.review(text, submit)

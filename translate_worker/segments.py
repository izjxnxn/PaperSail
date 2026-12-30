"""Repair line-end word divisions with physical source evidence, before translation."""
from collections import Counter, defaultdict
import json
import re
import threading
import unicodedata

MARKS = re.compile(r"\{v\d+\}|</?(?:style|b\d*|i|code)\b[^>]*>")
UNIT = re.compile(r"(?<![\w.])([-+−]?\d+(?:\.\d+)?(?:[Ee][-+]?\d+)?)\s*"
                  r"([kMGmunµ]?Pa|[μµnmck]?m|[kM]?N|[mk]?J|[kMG]?Hz|eV|°C|K|%|[千兆吉]?赫兹?)(?!\w)", re.ASCII)
SUFFIX = re.compile(r"(?:tion|sion|tions|sions|ment|ments|ity|ities|ical|cal|ally|ous|ence|ance|ness|ing|ings|ed|ly|able|ible|ation|ated|ative|ure|ary|ental|cies|tive|sis|cial|cient|tial|ture|ization)$")
BATCH = "## Here is the input:"
PROSE_WORDS = re.compile(r"[A-Za-z]{2,}")
GRAMMAR = frozenset("the of in is are be we to that for from on with this by and an as at".split())


def copied_prose(source, target):
    """Find a continuous English passage copied from the source, even on a partly Chinese page."""
    def words(value):
        return PROSE_WORDS.findall(unicodedata.normalize("NFKC", MARKS.sub(" ", value)))

    original = None
    for part in re.split("[一-鿿]+", target):
        if len(part) < 23:
            continue
        tokens = words(part)
        if len(tokens) < 8 or not GRAMMAR.intersection(t.lower() for t in tokens):
            continue
        if sum(t.islower() and len(t) > 3 for t in tokens) < 2:
            continue
        # Author-year entries and numbered bibliographies may intentionally be left in English.
        if re.search(r"(?i)https?://|@|\bdoi\b|^\s*\[\d+\]\s+[A-Z]|,\s*(?:19|20)\d\d[a-z]?\.", part):
            continue
        if original is None:
            original = " " + " ".join(words(source)) + " "
        if " " + " ".join(tokens) + " " in original:
            return " ".join(part.split())[:96]
    return ""


def quantities(text):
    def canonical(unit):
        if "赫" in unit:
            return {"千":"k", "兆":"M", "吉":"G", "赫":""}[unit[0]] + "Hz"
        return unit.replace("μ","µ")
    return Counter(value.replace("−","-") + canonical(unit) for value,unit in UNIT.findall(text))


def divisions(pages, numbers=None):
    """Retain printed context on each side, and never join across omitted pages."""
    lines = []
    for i, page in enumerate(pages):
        if numbers and i and numbers[i] != numbers[i-1] + 1:
            lines.append(None)
        for block in page.get_text("dict",flags=0)["blocks"]:
            for line in block.get("lines", []):
                if line["dir"][0] > .99:
                    value = "".join(s["text"] for s in line["spans"]).strip()
                    if value and not value.isdigit():
                        lines.append(unicodedata.normalize("NFKC", value))
    words = Counter(re.findall(r"[a-zA-Z]+(?:-[a-zA-Z]+)*", "\n".join(filter(None,lines)).lower()))
    pairs = set()
    for index,a in enumerate(lines):
        if not a:
            continue
        tail = re.search(r"\b([A-Za-z]{2,})[-\u00ad]$", a)
        if not tail:
            continue
        for step,b in enumerate(lines[index+1:index+17]):
            if not b:
                break
            head = re.match(r"([a-z]{2,})\b", b)
            if not head:
                continue
            left,right = tail[1],head[1]
            if words[left.lower()+"-"+right]:
                break
            if words[left.lower()+right] or (step == 0 and SUFFIX.fullmatch(right)):
                pairs.add((left,right," ".join(a.split()[-4:]), " ".join(b.split()[:4]),step))
                break
    return pairs


class SegmentReview:
    def __init__(self, pairs):
        self.pairs = sorted({tuple(pair[:2]) for pair in pairs})
        self.boundaries = set()
        for pair in pairs:
            if len(pair) == 5:
                x,y,a,b,step = pair
                if step == 0 and len(a.split()) == len(b.split()) == 4:
                    self.boundaries.add((x,a,b))
        self.audit = Counter()
        self.notes = []
        self.edges = Counter()
        self.table_terms = {}
        self.table_aliases = {}
        self.protected = {}
        self.single_terms = {}
        self.term_hits = 0
        self.lock = threading.Lock()
        self.pattern = (re.compile(r"\b(?:"+"|".join(re.escape(x)+r"-\s+"+re.escape(y) for x,y in self.pairs)+r")\b")
                        if pairs else None)
        self.left = defaultdict(list)
        for x,y in self.pairs:
            self.left[x].append(y)

    def fix(self, value):
        if self.pattern:
            value, n = self.pattern.subn(lambda m: re.sub(r"-\s+", "", m[0]), value)
            self.audit["joined"] += n
        return value

    @staticmethod
    def split_prefix(text, stem, *, adjacent=False):
        # "… . The propaga-" must not leave a standalone article in the other column.
        before = text[:-len(stem)-1].rstrip()
        article = re.search(r"(?<=[.!?])\s+(The|An|A)$", before)
        if article:
            return before[:article.start()], article[1] + " " + stem
        # In a confirmed pair, keep a superlative with its adjective. A bare
        # 'most' at a column end can be translated as an independent quantifier.
        if adjacent:
            phrase = re.search(r"\s+((?:[a-z]{3,}ing )?the (?:most|least))$", before)
            if phrase and before[:phrase.start()].strip():
                return before[:phrase.start()], phrase[1] + " " + stem
        return before, stem

    def prepare(self, rows):
        for row in rows:
            if row.get("layout_label", "plain text") in ("plain text","text","paragraph"):
                row["input"] = self.fix(row["input"])
        # Transfer the entire word to the next segment, retaining each row's markers and id.
        for a,b in zip(rows,rows[1:]):
            if any(row.get("layout_label","plain text") not in ("plain text","text","paragraph") for row in (a,b)):
                continue
            tail = re.search(r"\b([A-Za-z]{2,})-$",a["input"])
            head = re.match(r"([a-z]{2,})\b",b["input"])
            if tail and head and head[1] in self.left.get(tail[1],[]) and a["input"][:tail.start()].strip():
                a["input"], prefix = self.split_prefix(a["input"], tail[1], adjacent=True)
                b["input"] = prefix + b["input"]
                self.audit["joined"] += 1
        # The engine can split a sentence across API requests. Only apply a repair at
        # a batch edge when four source words exactly anchor the corresponding side.
        if rows:
            first, last = rows[0], rows[-1]
            for word, tail, head in sorted(self.boundaries):
                if (sum(1 for _,t,_ in self.boundaries if t == tail) != 1
                        or sum(1 for _,_,h in self.boundaries if h == head) != 1):
                    continue
                if first.get("layout_label") == "plain text" and first["input"].startswith(head):
                    first["input"] = self.split_prefix(tail, word)[1] + first["input"]
                    self.edges[tail,head] += 1
                    self.audit["joined"] += 1
                if (last.get("layout_label") == "plain text" and last["input"].endswith(tail)
                        and last["input"][:-len(word)-1].strip()):
                    last["input"], _ = self.split_prefix(last["input"], word)
                    self.edges[tail,head] -= 1

    def finish(self):
        for (tail,head),delta in self.edges.items():
            if delta:
                self.audit["跨段断词需核对"] += abs(delta)
                self.notes.append(f"断词两端未能同时确认  {tail} / {head}")

    def set_table_terms(self, entries):
        self.table_terms = {item.source.strip():item.target.strip() for item in entries
                            if item.target.strip() and not MARKS.search(item.target)}
        # In table cells PDF text reconstruction may turn a hyphen into a word
        # boundary. Never collapse two conflicting user terms onto one translation.
        options = defaultdict(set)
        for source, target in self.table_terms.items():
            options[source.replace("-", " ")].add(target)
        self.table_aliases = {key:next(iter(values)) for key,values in options.items()
                              if len(values)==1 and key not in self.table_terms}

    def review(self, text, send):
        prefix, marker, raw = text.rpartition(BATCH)
        if not marker:
            # BabelDOC can ask for a second pass for an individual short label.
            # Only replay exact matches identified in a previous table batch.
            _, single, source = text.rpartition("Now translate the following text:\n\n")
            if single:
                with self.lock:
                    term = self.single_terms.get(source.strip())
                if term:
                    return term
                result = send(text)
                self.check(source, result)
                return result
            return send(text)
        rows = json.loads(raw)
        with self.lock:
            self.prepare(rows)
        # Short labels lack sentence context. Use only a whole-cell match from the
        # user's own CSV. Never substitute a substring of a formula or a paragraph.
        given = {}
        for row in rows:
            source = row["input"].strip()
            if row.get("layout_label") != "table_text" or MARKS.search(source):
                continue
            term = self.table_terms.get(source) or self.table_aliases.get(source)
            if term:
                given[row["id"]] = term
                with self.lock:
                    self.single_terms[source] = term
        pending = [row for row in rows if row["id"] not in given]
        # A name preserved in its original font looks like a variable to the model.
        # Supply its meaning only when both neighbouring words anchor a unique name.
        hints = []
        for row in pending:
            for (left,right),terms in sorted(self.protected.items()):
                if len(terms) != 1:
                    continue
                pattern = r"\b"+re.escape(left)+r"\s*(<b\d+>|\{v\d+\})\s*"+re.escape(right)+r"\b"
                match = re.search(pattern,row["input"])
                if match and "</"+match[1][1:] not in row["input"]:
                    hints.append(f"ID {row['id']}: {match[1]} represents the original word {next(iter(terms))} in '{next(iter(terms))} {right}'.")
        if hints:
            prefix += "\nKeep the placeholder itself instead of spelling out the protected word. " + " ".join(hints) + "\n"
        answer = send(prefix+marker+"\n"+json.dumps(pending, ensure_ascii=False, indent=2)) if pending else "[]"
        if given:
            self.validate(pending, answer, record=False)
            with self.lock:
                self.term_hits += len(given)
            outputs = {item["id"]:item["output"] for item in json.loads(answer)}
            outputs.update(given)
            answer = json.dumps([{"id":r["id"],"output":outputs[r["id"]]} for r in rows],ensure_ascii=False)
        self.validate(rows, answer)
        return answer

    def validate(self, rows, answer, record=True):
        try:
            replies = json.loads(answer)
            outputs = {item["id"]:item["output"] for item in replies}
            if len(outputs) != len(replies) or set(outputs) != {r["id"] for r in rows}:
                raise ValueError("批次编号异常")
            for row in rows:
                original, translated = row["input"], outputs[row["id"]]
                if not isinstance(translated,str) or not translated.strip():
                    raise ValueError("空译文")
                if row.get("layout_label") in ("plain text", "paragraph", "text", "title") and copied_prose(original, translated):
                    raise ValueError("英文正文未翻译")
                self.check(original, translated, record)
        except (ValueError, TypeError, KeyError) as error:
            with self.lock:
                self.audit["批次异常，需核对单段重译"] += 1
                excerpt = " / ".join(re.sub(r"\s+", " ", r["input"])[:55] for r in rows[:3])
                reason = str(error) if type(error) is ValueError else "批次格式异常"
                self.notes.append(f"核对单段重译  {reason}  {excerpt}")
            raise

    def check(self, original, translated, record=True):
        if not isinstance(translated,str) or not translated.strip():
            raise ValueError("空译文")
        before, after = MARKS.findall(original), MARKS.findall(translated)
        if Counter(before) != Counter(after):
            raise ValueError("公式或样式标记丢失")
        if not record:
            return
        with self.lock:
            if before != after:
                self.audit["公式或样式次序有变化"] += 1
                self.notes.append("标记顺序变化，核对变量与语句的对应关系  " +
                                  re.sub(r"\s+", " ", original)[:92])
            source, target = quantities(original), quantities(translated)
            if source != target:
                self.audit["数值或单位有变化"] += 1
                lost = "、".join((source-target).elements()) or "无"
                added = "、".join((target-source).elements()) or "无"
                self.notes.append(f"单位核对  未匹配 {lost}，新增 {added}")
            if len(re.findall(r"\b[a-zA-Z]{3,}\b",original)) >= 20 and not re.search("[一-鿿]",translated):
                self.audit["长段未出现中文"] += 1

"""Input windows must be tied to source positions, never to dispatch order."""
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from translate_worker.context import Index, Paragraph, BATCH, SINGLE, PaperContext
from translate_worker.segments import SegmentReview


def row(i, text):
    return dict(id=i, input=text, layout_label="plain text")


def index(*values):
    return Index(Paragraph((0,i),s,"plain text",0) for i,s in enumerate(values))


class Chars:
    def encode_ordinary(self, text):
        return list(text)

    def decode(self, tokens, **kw):
        return "".join(tokens)


class ContextTests(unittest.TestCase):
    def test_identical_candidates_are_not_assigned_by_completion_order(self):
        idx = index("a", "repeated", "b", "repeated", "c")
        self.assertEqual(idx.locate([row(0,"repeated")]), {})
        self.assertEqual(idx.locate([row(4,"repeated"),row(7,"b")]), {4:(0,1),7:(0,2)})
        self.assertEqual(idx.locate([row(0,"c"),row(1,"a")]), {})

    def test_formula_and_weak_labels(self):
        idx = index("The stress σ is specified.", "The loss F is specified.", "AP > 33")
        self.assertEqual(idx.locate([row(3,"The stress {v1} is specified.")]), {3:(0,0)})
        self.assertFalse(idx.locate([row(0,"AP {v1}")]))
        self.assertFalse(idx.locate([row(0,"The stress {v1} is specified differently.")]))

    def test_split_windows_do_not_copy_other_targets(self):
        idx = index("one two three", "four five six", "seven eight nine", "ten eleven twelve")
        rows = [row(0,idx.items[0].text), row(1,idx.items[3].text)]
        refs = idx.windows(rows, idx.locate(rows), Chars())
        self.assertEqual([r["for_ids"] for r in refs], [[0],[1]])
        self.assertEqual(refs[0]["after"],"four five six\nseven eight nine")
        self.assertEqual(refs[1]["before"],refs[0]["after"])

    def test_section_boundary_and_budget(self):
        data = [Paragraph((0,0),"prior section last paragraph","plain text",0),
                Paragraph((0,1),"current paragraph in section","plain text",1),
                Paragraph((0,2),"new section text "*20,"plain text",1)]
        idx = Index(data)
        rows = [row(0,data[1].text)]
        ref = idx.windows(rows,idx.locate(rows),Chars())[0]
        self.assertNotIn("before",ref)
        self.assertLessEqual(len(ref["after"]),64)

    def test_confirmed_split_and_already_repaired_input(self):
        idx = index("The evolution of damage.", "Here the evo-", "lution equation holds.")
        refs = idx.windows([row(0, "lution equation holds.")], {0:(0,2)}, Chars())
        self.assertIn("evolution", refs[0]["开头断词"])
        refs = idx.windows([row(0, "evolution equation holds.")], {0:(0,2)}, Chars())
        self.assertNotIn("开头断词", refs[0])
        self.assertIn("末尾断词",idx.windows([row(0,"Here the evo-")], {0:(0,1)}, Chars())[0])

    def test_primary_retry_and_term_passthrough(self):
        # Constructor needs the worker tokenizer. Use a character budget in this hermetic unit test.
        from unittest.mock import patch, MagicMock
        with patch.dict("sys.modules", tiktoken=MagicMock()):
            ctx = PaperContext(None)
        ctx.encoder = Chars()
        ctx.index = index("The previous test.", "The current test.", "The following test.")
        review = SegmentReview([])
        prompt = ('rules\n### Example\nInput:\n[]\nOutput:\n[]\nTitle and glossary\n'
                  + BATCH + json.dumps([row(1,"The current test.")]))
        def call(i):
            sent = []
            def send(s):
                sent.append(s)
                return '[{"id":1,"output":"试验"}]' if BATCH in s else "试验"
            ctx.prepare(prompt if i%2 else SINGLE+"The current test.", review, send)
            return sent[0]
        with ThreadPoolExecutor(max_workers=8) as pool:
            values = list(pool.map(call, range(16)))
        self.assertEqual(len(set(values)),2)
        self.assertTrue(all('The previous test.' in s and 'The following test.' in s for s in values))
        self.assertIn("Title and glossary",values[1])
        self.assertNotIn("### Example",values[1])
        self.assertEqual(json.loads(values[1].partition(BATCH)[2]),[row(1,"The current test.")])
        self.assertEqual(ctx.prepare("terms",review,str),"terms")

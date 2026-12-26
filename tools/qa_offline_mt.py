"""Local Argos en-zh fixture for layout comparisons on public papers only."""
import json
import re
import sys
import threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
import ctranslate2 as ct
import sentencepiece as spm

base = Path(sys.argv[1])
sp = spm.SentencePieceProcessor(model_proto=(base / 'sentencepiece.model').read_bytes())
mt = ct.Translator("argos",files={p.name:p.read_bytes() for p in (base/'model').iterdir() if p.is_file()},
                   device='cpu', compute_type='int8', inter_threads=2, intra_threads=4)
lock = threading.Lock()
cache = Path(sys.argv[2])
memo = json.loads(cache.read_bytes()) if cache.exists() else {}
keep = re.compile(r'(\{[^{}]{1,30}\}|<[^<>]{1,40}>|\[\[[^\]]*\]\]|%%[^%]*%%|\n+)')

def translate(s):
    parts = keep.split(s)
    todo = {}
    for i, part in enumerate(parts):
        if keep.fullmatch(part) or not re.search('[A-Za-z]{3}',part):
            continue
        key = part.strip()
        if key not in memo:
            todo[key] = sp.encode(key, out_type=str)
    if todo:
        results = mt.translate_batch(list(todo.values()), beam_size=2, max_decoding_length=300, max_input_length=512,
                                     no_repeat_ngram_size=4)
        with lock:
            for k,r in zip(todo,results):
                memo[k] = sp.decode(r.hypotheses[0]) or k
            cache.write_text(json.dumps(memo,ensure_ascii=False),encoding="utf8")
    # SentencePiece sometimes leaves the word-boundary token in the decoded
    # fixture. Only clean model output, never the source or protected tags.
    return ''.join(memo[p.strip()].replace("▁"," ").strip() if p.strip() in memo and not keep.fullmatch(p)
                   else p for p in parts)

def answer(prompt):
    for match in reversed(list(re.finditer(r'\[\s*\{\s*"', prompt))):
        try:
            data,_ = json.JSONDecoder().raw_decode(prompt[match.start():])
        except ValueError:
            continue
        if data and 'input' in data[0]:
            return json.dumps([dict(id=i['id'],output=translate(i['input'])) for i in data],ensure_ascii=False)
    for mark in ('Now translate the following text:\n\n','Output only the translation.\n\n'):
        if mark in prompt:
            return translate(prompt.split(mark)[-1])
    if 'phase-field fracture' in prompt:
        return '相场断裂'
    if 'extract' in prompt.lower() and 'term' in prompt.lower():
        return '[]'
    raise ValueError('unrecognized request')

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*a):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        prompt = data['messages'][-1]['content']
        try:
            txt = answer(prompt)
        except Exception as e:
            print('unexpected', str(e), prompt[:160],prompt[-130:],flush=True)
            self.send_error(400)
            return
        result = json.dumps({'choices':[{'message':{'role':'assistant','content':txt},'finish_reason':'stop'}],
                             'usage':{'prompt_tokens':0,'completion_tokens':0}}).encode()
        self.send_response(200)
        self.send_header('Content-Length',str(len(result)))
        self.send_header('Content-Type','application/json')
        self.end_headers()
        self.wfile.write(result)

server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
print(server.server_port,flush=True)
server.serve_forever()

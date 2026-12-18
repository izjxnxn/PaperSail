"""Compare two frozen engines on public articles. Requires isolated home and Argos, no real key."""
import sys, json, time, subprocess, os, hashlib, shutil
from pathlib import Path
import pymupdf as pdf

PAPERS = {'1401.1621':[1,2,3,4,5], '1708.02002':[3,5,9,10], '1602.03837':[2,3,6],
          '1506.02640':[2,3,8], '0907.0700':[4,5,6,16], 'quant-ph-0702225':[23,59,61,63,75]}
def main():
    root=Path(sys.argv[1]).resolve()
    assert Path.home().is_relative_to(root) and Path(os.environ['MINERU_ZOTERO_HOME']).is_relative_to(root)
    env=dict(os.environ, ZMT_LLM_KEY='offline-test', NO_PROXY='localhost,127.0.0.1',
             HTTP_PROXY='http://127.0.0.1:1', HTTPS_PROXY='http://127.0.0.1:1', HF_HUB_OFFLINE='1')
    model=root/'model/translate-en_zh-1_9'
    service=subprocess.Popen([root/'MT/Scripts/python.exe',Path(__file__).with_name('qa_offline_mt.py'),
                             model,root/'dictionary-v3.json'],stdout=subprocess.PIPE,env=env)
    try:
        port=int(service.stdout.readline())
        for mode in sys.argv[2:]:
            engine={'old':[root/'legacy/BabelDocWorker/BabelDocWorker.exe'],
                    'new':[Path('dist/BabelDocWorker/BabelDocWorker.exe').resolve()],
                    'dev':[sys.executable,'translate_worker/worker.py']}[mode]
            for name,pages in PAPERS.items():
                if os.getenv('QA_PAPER') and os.getenv('QA_PAPER')!=name: continue
                source=root/(name+'.pdf')
                folder=root/mode/name
                folder.mkdir(parents=True,exist_ok=True)
                sample=folder/'input.pdf'
                doc=pdf.open(source)
                doc.select([i-1 for i in pages])
                doc.save(sample)
                doc.close()
                glossary=folder/'terms.csv'
                glossary.write_text('source,target\ncrack,裂纹\nfracture,断裂\n',encoding='utf-8')
                job=dict(name='dual.pdf',mono_name='mono.pdf',mono=True,lang_in='en',lang_out='zh',
                         input=str(sample),output_dir=str(folder),work_dir=str(folder/'work'),page_count=len(pages),
                         qps=8,provider='custom',base=f'http://127.0.0.1:{port}/v1',model='Argos-en-zh-1.9-'+mode+'-'+os.environ.get('QA_RUN','compare4'),
                         auto_terms=False,glossary=str(glossary),keep_references=True)
                (folder/'job.json').write_text(json.dumps(job),encoding='utf8')
                tick=time.perf_counter()
                with (folder/'stderr.log').open('wb') as err:
                    proc=subprocess.run([*engine,'--job',folder/'job.json'],env=env,stdout=subprocess.PIPE,stderr=err,timeout=360)
                (folder/'events.log').write_bytes(proc.stdout)
                events=[json.loads(line) for line in proc.stdout.splitlines() if line.startswith(b'{"type"')]
                last=events[-1] if events else {}
                (folder/"elapsed.txt").write_text(str(time.perf_counter()-tick))
                print(mode,name,proc.returncode,round(time.perf_counter()-tick,2),
                      {k:v for k,v in last.items() if k not in ('dual','mono','model')},flush=True)
                if proc.returncode or last.get('type')!='done':raise RuntimeError(folder)
                assert not last['glossary_error']
    finally:
        service.terminate()
        output=service.communicate(timeout=8)[0]
        if output:print(output[:450])

if __name__=='__main__':
    main()

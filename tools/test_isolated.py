"""Offline test entry point. Run with python -I -B tools/test_isolated.py."""
import os
import socket
import sys
import tempfile

if not __debug__:
    raise SystemExit("Do not run tests with -O")
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root),str(root/'tests')]
tmp=tempfile.TemporaryDirectory(prefix="PaperSail-隔离验证-")
folder=Path(tmp.name)
tempfile.tempdir=str(folder)
os.environ.pop("MINERU_ZOTERO_TRANSLATOR",None)
os.environ.update(QT_QPA_PLATFORM="offscreen",APPDATA=str(folder),MINERU_ZOTERO_HOME=str(folder/"app"),LOCALAPPDATA=str(folder),USERPROFILE=str(folder),NO_PROXY='127.0.0.1,localhost',TEMP=str(folder),TMP=str(folder),PYTHONDONTWRITEBYTECODE='1')
sockets=set()
def limit(event,args):
    if event=='socket.bind':
        sock,addr=args
        assert addr == ('127.0.0.1',0), 'refuse fixed port'
        sockets.add(sock)
    if event=='socket.connect':
        _,addr=args
        assert addr[0]=='127.0.0.1' and addr[1]!=23119 and any(s.fileno()>=0 and s.getsockname()==addr for s in tuple(sockets)), 'refuse non-test service'
    if event=='socket.getaddrinfo':
        assert args[0] in ('localhost','127.0.0.1'), 'refuse DNS'
    if event=='subprocess.Popen':
        import subprocess
        assert str(args[1]).startswith(subprocess.list2cmdline([sys.executable])+' ') and str(folder) in str(args[1]) and 'fake_engine.py' in str(args[1]), 'refuse real process'
sys.addaudithook(limit)
import unittest,faulthandler
faulthandler.enable()
faulthandler.dump_traceback_later(360,exit=True)

suite=unittest.defaultTestLoader.discover(str(root/'tests'))
print('tests',suite.countTestCases(),flush=True)
result=unittest.TextTestRunner().run(suite)
tmp.cleanup()
sys.exit(not result.wasSuccessful())

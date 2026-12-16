"""Final.2R directed release verification. No research/model runner imports."""
import collections
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import sysconfig
import tempfile
import time
import venv
import zipfile

sys.stdout.reconfigure(encoding='utf-8')
E = Path(__file__).resolve().parent
REPO = E.parents[1]
PROJECT = REPO.parent
DELIVERY = PROJECT/'PrimoAgent_Final_Delivery'
ZIP = PROJECT/'PrimoAgent_Final_Delivery.zip'
EXPECTED = '0fe440bbaf589532e7c65a0bb14a8b8f103b16da9a02c0573960bc2396f98232'
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def save(n,v): (E/n).write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding='utf-8')
def inv(p): return {q.relative_to(p).as_posix():sha(q) for q in p.rglob('*') if q.is_file()}

actualsha=sha(ZIP)
if actualsha!=EXPECTED: raise RuntimeError('ZIP fingerprint does not match authorized Final.2R archive')
before=inv(DELIVERY)
W=Path(tempfile.mkdtemp(prefix='Final2R_tmp_',dir=PROJECT))
unpack=W/'unpacked'; unpack.mkdir()
with zipfile.ZipFile(ZIP) as z:
    infos=z.infolist(); files=[x.filename for x in infos if not x.is_dir()]
    if len(files)!=len(set(files)): raise RuntimeError('duplicate ZIP entry')
    for x in infos:
        if not (unpack/x.filename).resolve().is_relative_to(unpack.resolve()): raise RuntimeError('unsafe ZIP path')
        if ((x.external_attr>>16)&0o170000)==0o120000: raise RuntimeError('ZIP symlink')
    crc=z.testzip(); z.extractall(unpack)
R=unpack/'PrimoAgent_Final_Delivery'
extracted=inv(R)
checks=[]
for line in (R/'SHA256SUMS.txt').read_text(encoding='utf-8-sig').splitlines():
    if not line.strip(): continue
    expected,name=line.split(maxsplit=1); name=name.lstrip('*').replace('\\','/')
    if not (R/name).resolve().is_relative_to(R.resolve()): raise RuntimeError('unsafe checksum path')
    checks.append(dict(file=name,expected=expected,actual=extracted.get(name),match=extracted.get(name)==expected))
m=read(R/'manifest.json')
integrity=dict(expected_zip_sha256=EXPECTED,actual_zip_sha256=actualsha,correct_current_archive=True,
    work=str(W),extracted_root=str(R),zip_files=len(files),directory_files=len(before),extracted_files=len(extracted),
    crc_error=crc,directory_zip_equal=before==extracted,checksum_entries=len(checks),
    duplicate_checksum_names=len(checks)-len({x['file'] for x in checks}),checksum_errors=[x for x in checks if not x['match']],
    checksum_uncovered=sorted(set(extracted)-{x['file'] for x in checks}),manifest_counts={k:m.get(k) for k in ['n_files','content_files','generated_files','sha256_entries']},
    reports=len(list((R/'reports').glob('*.md'))),zip_bytes=ZIP.stat().st_size)
save('integrity.json',integrity); save('delivery_inventory.json',before)

# Hash-only validation of original private frozen evidence; no re-scoring or
# re-interpretation of research data. Compare with the existing independent seal.
old=read(REPO/'review/P7B_CODEX_FINAL_EVALUATION/integrity_audit.json')
ref=REPO/'review/P7B_CODEX_AUDIT_V2/private/P7B_3B_FROZEN_REFERENCE_V1'
private=[]
for group in ['frozen_reference']:
    for row in old['hash_checks'][group]:
        path=ref/row['file']
        actual=sha(path) if path.exists() else None
        private.append(dict(group=group,file=row['file'],expected=row['actual'],actual=actual,match=actual==row['actual']))
for name,row in read(ref/'manifest.json')['artifacts'].items():
    path=REPO/name if name.startswith('review/') else ref/name
    actual=sha(path) if path.exists() else None
    private.append(dict(group='reference_manifest',file=name,expected=row['sha256'],actual=actual,match=actual==row['sha256']))
prior=read(REPO/'review/P7B_CODEX_FINAL_EVALUATION/manifest.json')
for name,row in prior['artifacts'].items():
    if not row.get('access','').startswith('private'): continue
    path=(REPO/name) if name.startswith('docs/') else (REPO/'review/P7B_CODEX_FINAL_EVALUATION'/name)
    actual=sha(path) if path.exists() else None
    private.append(dict(group='6E_private_artifacts',file=name,expected=row['sha256'],actual=actual,match=actual==row['sha256']))
save('private_integrity.json',dict(checks=private,errors=[x for x in private if not x['match']],reference_manifest_matches_6E=sha(ref/'manifest.json')==prior['frozen_reference_manifest_hash']))

# Empty venv, sanitized environment, Python-layer network/source-workspace guard.
venvdir=W/'venv'; venv.EnvBuilder(with_pip=False,system_site_packages=False).create(venvdir)
py=venvdir/'Scripts/python.exe'
bootstrap=W/'guard.py'
bootstrap.write_text(r'''
import atexit,json,os,pathlib,runpy,sys
root=pathlib.Path(sys.argv[1]).resolve(); hostsite=sys.argv[2]; mode=sys.argv[3]; args=sys.argv[4:]
project=pathlib.Path(r'C:\Users\DELL\Desktop\primoagent').resolve(); events=[]
def guard(event,values):
    if event in ['socket.connect','socket.getaddrinfo']:
        events.append(dict(event=event,blocked=True)); raise PermissionError('Final.2R audit: network disabled')
    if event=='open' and values and isinstance(values[0],(str,bytes,os.PathLike)):
        p=pathlib.Path(os.fsdecode(values[0])).resolve()
        if p.is_relative_to(project) and not p.is_relative_to(root.parents[1]):
            events.append(dict(event=event,path=str(p),blocked=True)); raise PermissionError('Final.2R audit: original workspace unavailable')
sys.addaudithook(guard)
atexit.register(lambda:pathlib.Path(os.environ['AUDIT_EVENTS']).write_text(json.dumps(events),encoding='utf-8'))
os.chdir(root); sys.path.insert(0,str(root))
if hostsite!='-': sys.path.append(hostsite)
if mode=='cli':
    sys.argv=[str(root/'primoagent.py')]+args; runpy.run_path(str(root/'primoagent.py'),run_name='__main__')
else:
    sys.argv=['pytest']+args; runpy.run_module('pytest',run_name='__main__')
''',encoding='utf-8')
env={k:os.environ[k] for k in ['SystemRoot','WINDIR','COMSPEC','PATHEXT'] if k in os.environ}
env.update(PATH=str(py.parent)+os.pathsep+str(Path(sys.base_prefix)),TEMP=str(W),TMP=str(W),USERPROFILE=str(W),HOME=str(W),
    PYTHONIOENCODING='utf-8',PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1',PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',NO_PROXY='*')
runs=[]
def run(label,mode,args,host=False):
    ev=W/(label+'_events.json'); started=time.monotonic()
    cp=subprocess.run([str(py),'-B','-E','-s',str(bootstrap),str(R),sysconfig.get_paths()['purelib'] if host else '-',mode]+args,
        cwd=R,env=dict(env,AUDIT_EVENTS=str(ev)),capture_output=True,encoding='utf-8',errors='replace',timeout=60)
    (E/(label+'.stdout.txt')).write_text(cp.stdout,encoding='utf-8'); (E/(label+'.stderr.txt')).write_text(cp.stderr,encoding='utf-8')
    row=dict(label=label,args=args,exit_code=cp.returncode,elapsed_seconds=round(time.monotonic()-started,3),
        environment='fresh stdlib-only venv; explicit installed pytest site path' if host else 'fresh stdlib-only venv',
        events=read(ev),stdout_tail=cp.stdout[-700:],stderr_tail=cp.stderr[-1200:])
    runs.append(row); save('runs.json',runs); print(json.dumps(row,ensure_ascii=False),flush=True)
for command in ['demo','results','news','passport','verify']: run(command,'cli',[command])
run('smoke','test',['tests/test_delivery_smoke.py','-q','--import-mode=importlib','-p','no:cacheprovider'],True)
integrity.update(original_directory_unchanged=before==inv(DELIVERY),original_zip_unchanged=sha(ZIP)==actualsha,
    extracted_runtime_changed_files=[x for x in extracted if (R/x).exists() and sha(R/x)!=extracted[x]],
    extracted_runtime_added_files=sorted(set(inv(R))-set(extracted)))
save('integrity.json',integrity)
print(json.dumps(integrity,ensure_ascii=False),flush=True)

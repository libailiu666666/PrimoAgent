"""Independent Final.2 acceptance harness; never imports the source repository."""
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import sysconfig
import tempfile
import venv
import zipfile

sys.stdout.reconfigure(encoding='utf-8')

PROJECT = Path(r'C:\Users\DELL\Desktop\primoagent')
SOURCE = PROJECT / 'PrimoAgent_Final_Delivery'
ARCHIVE = PROJECT / 'PrimoAgent_Final_Delivery.zip'
EVIDENCE = Path(__file__).resolve().parent
WORK = Path(tempfile.mkdtemp(prefix='Final2_tmp_', dir=PROJECT))
EXTRACT = WORK / 'unpacked'
EXTRACT.mkdir()

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def inventory(root):
    return {p.relative_to(root).as_posix(): sha(p) for p in root.rglob('*') if p.is_file()}

def save(name, obj):
    (EVIDENCE / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')

original = inventory(SOURCE)
archive_sha = sha(ARCHIVE)
with zipfile.ZipFile(ARCHIVE) as z:
    names = [i.filename for i in z.infolist() if not i.is_dir()]
    unsafe = []
    for i in z.infolist():
        target = (EXTRACT / i.filename).resolve()
        if not target.is_relative_to(EXTRACT.resolve()) or ((i.external_attr >> 16) & 0o170000) == 0o120000:
            unsafe.append(i.filename)
    if unsafe or len(names) != len(set(names)):
        raise RuntimeError('unsafe or duplicate ZIP entries')
    zip_crc_error = z.testzip()
    z.extractall(EXTRACT)

roots = list(EXTRACT.rglob('primoagent.py'))
ROOT = next(p.parent for p in roots if (p.parent / 'README.md').exists())
unpacked_before = inventory(ROOT)
checksums = {}
for line in (ROOT / 'SHA256SUMS.txt').read_text(encoding='utf-8-sig').splitlines():
    if line.strip():
        digest, name = line.split(maxsplit=1)
        checksums[name.lstrip('*').replace('\\', '/')] = digest.lower()
missing = [p for p in checksums if p not in unpacked_before]
bad = [p for p, h in checksums.items() if p in unpacked_before and unpacked_before[p] != h]
integrity = dict(archive_sha256=archive_sha, work=str(WORK), extracted_root=str(ROOT),
    zip_file_count=len(names), original_file_count=len(original), extracted_file_count=len(unpacked_before),
    zip_crc_error=zip_crc_error, unsafe_entries=unsafe,
    directory_zip_identical=original == unpacked_before,
    missing_from_zip=sorted(set(original)-set(unpacked_before)), extra_in_zip=sorted(set(unpacked_before)-set(original)),
    different_in_zip=[p for p in original.keys() & unpacked_before.keys() if original[p] != unpacked_before[p]],
    checksum_entries=len(checksums), checksum_missing=missing, checksum_bad=bad,
    checksum_uncovered=sorted(set(unpacked_before)-set(checksums)),
    total_bytes=sum(p.stat().st_size for p in ROOT.rglob('*') if p.is_file()),
    archive_bytes=ARCHIVE.stat().st_size)
save('integrity.json', integrity)
save('original_inventory.json', original)

# A new empty venv: no repository, user site, secrets, .env, or external network.
ENVROOT = WORK / 'venv'
venv.EnvBuilder(with_pip=False, system_site_packages=False).create(ENVROOT)
PYTHON = ENVROOT / 'Scripts' / 'python.exe'
HOST_SITE = sysconfig.get_paths()['purelib']
bootstrap = WORK / 'run_guarded.py'
bootstrap.write_text(r'''
import json, os, pathlib, runpy, sys
root = pathlib.Path(sys.argv[1]).resolve()
hostsite, mode = sys.argv[2:4]
args = sys.argv[4:]
project = pathlib.Path(r'C:\Users\DELL\Desktop\primoagent').resolve()
events = []
def guard(event, values):
    if event in ('socket.connect', 'socket.getaddrinfo'):
        events.append({'event': event, 'blocked': True})
        raise PermissionError('Final.2 audit: external network prohibited')
    if event == 'open' and values and isinstance(values[0], (str, bytes, os.PathLike)):
        path = pathlib.Path(os.fsdecode(values[0])).resolve()
        if path.is_relative_to(project) and not path.is_relative_to(root.parents[1]):
            events.append({'event': event, 'path': str(path), 'blocked': True})
            raise PermissionError('Final.2 audit: source workspace access prohibited')
sys.addaudithook(guard)
import atexit
atexit.register(lambda: pathlib.Path(os.environ['AUDIT_EVENTS']).write_text(json.dumps(events), encoding='utf-8'))
os.chdir(root)
sys.path.insert(0, str(root))
if hostsite != '-':
    sys.path.append(hostsite)
if mode == 'cli':
    sys.argv = [str(root / 'primoagent.py')] + args
    runpy.run_path(str(root / 'primoagent.py'), run_name='__main__')
else:
    sys.argv = ['pytest'] + args
    runpy.run_module('pytest', run_name='__main__')
''', encoding='utf-8')
env = {k: os.environ[k] for k in ['SystemRoot', 'WINDIR', 'COMSPEC', 'PATHEXT'] if k in os.environ}
env.update(PATH=str(PYTHON.parent) + os.pathsep + str(Path(sys.base_prefix)),
    TEMP=str(WORK), TMP=str(WORK), USERPROFILE=str(WORK), HOME=str(WORK),
    PYTHONIOENCODING='utf-8', PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1',
    PYTEST_DISABLE_PLUGIN_AUTOLOAD='1', NO_PROXY='*')
runs = []
def run(label, mode, args, host=False, timeout=90):
    events_path = WORK / (label + '_events.json')
    childenv = dict(env, AUDIT_EVENTS=str(events_path))
    cmd = [str(PYTHON), '-B', '-E', '-s', str(bootstrap), str(ROOT), HOST_SITE if host else '-', mode] + args
    import time
    started = time.monotonic()
    result = subprocess.run(cmd, cwd=ROOT, env=childenv, capture_output=True, timeout=timeout, encoding='utf-8', errors='replace')
    (EVIDENCE / (label + '.stdout.txt')).write_text(result.stdout, encoding='utf-8')
    (EVIDENCE / (label + '.stderr.txt')).write_text(result.stderr, encoding='utf-8')
    row = dict(label=label, args=args, exit_code=result.returncode, elapsed_seconds=round(time.monotonic()-started, 3),
        dependencies='explicit host site packages; not repository' if host else 'fresh stdlib-only venv',
        api_credentials_supplied=False, events=json.loads(events_path.read_text()) if events_path.exists() else None,
        stdout_tail=result.stdout[-1200:], stderr_tail=result.stderr[-1800:])
    runs.append(row)
    save('runs.json', runs)
    print(json.dumps(row, ensure_ascii=False), flush=True)

for entry in ['demo', 'results', 'news', 'passport', 'research', 'verify']:
    run(entry, 'cli', [entry])
# Explicitly supply installed, declared numpy/pandas for the optional full-data entry.
# Missing frozen inputs must stop BEFORE any research computation, never copy source data.
run('research_with_declared_dependencies', 'cli', ['research'], host=True)
run('light_tests', 'test', ['tests/test_delivery_smoke.py', '-q', '--import-mode=importlib', '-p', 'no:cacheprovider'], host=True)
run('documented_test_collection', 'test', ['tests/', '--collect-only', '-q', '--import-mode=importlib', '-p', 'no:cacheprovider', '--maxfail=1'], host=True)
integrity['original_directory_unchanged'] = inventory(SOURCE) == original
integrity['original_zip_unchanged'] = sha(ARCHIVE) == archive_sha
after = inventory(ROOT)
integrity['runtime_changed_files'] = [p for p in after.keys() & unpacked_before.keys() if after[p] != unpacked_before[p]]
integrity['runtime_added_files'] = sorted(set(after)-set(unpacked_before))
save('integrity.json', integrity)
print(json.dumps(integrity, ensure_ascii=False), flush=True)

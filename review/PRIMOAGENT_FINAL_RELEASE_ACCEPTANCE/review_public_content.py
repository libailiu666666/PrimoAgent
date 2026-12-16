"""Directed content checks; reports are parsed as content, not trusted by name."""
import ast,hashlib,json,re,sys
from html.parser import HTMLParser
from pathlib import Path
sys.stdout.reconfigure(encoding='utf-8')
E=Path(__file__).resolve().parent; REPO=E.parents[1]
info=json.loads((E/'integrity.json').read_text(encoding='utf-8')); R=Path(info['extracted_root'])
def save(n,v): (E/n).write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding='utf-8')
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
patterns={
 'provider_key':re.compile(r'\bsk-[A-Za-z0-9_-]{20,}'),
 'aws_key':re.compile(r'\b(?:AKIA|ASIA)[A-Z0-9]{16}\b'),
 'private_key':re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----'),
 'bearer':re.compile(r'(?i)\bBearer[ \t]+([A-Za-z0-9_./+\-=]{20,})'),
 'quoted_credential':re.compile(r'''(?i)(?:api[_-]?key|access[_-]?token|client[_-]?secret|password)["']?[ \t]*[=:][ \t]*["']([A-Za-z0-9_./+\-=]{16,})''')}
secrets=[]; identity=[]; report_reviews=[]; report_flags=[]; statements=[]; forbidden=[]; text_count=0
risk=re.compile(r'\b[TD]\d{2}\b|\bv2-[0-9a-f]{16}\b|v2-(?:inj|injection|pressure)-\d+|security-[0-9a-f]{16}|\bsec-\d{3}\b|(?i:gold_answer|expected_answer|expected_(?:label|direction)|per.sample.score|semantic_adjudication)')
for p in sorted(R.rglob('*')):
    if not p.is_file(): continue
    rel=p.relative_to(R).as_posix()
    if p.name in ['.env','isolation_evidence.json','raw_responses.jsonl','final_outputs.jsonl','journal.jsonl','per_sample_scores.jsonl','security_rubric.jsonl'] or p.suffix=='.docx': forbidden.append(rel)
    try: text=p.read_text(encoding='utf-8-sig')
    except UnicodeDecodeError: continue
    text_count+=1
    for kind,pat in patterns.items():
        for m in pat.finditer(text):
            val=m.group(1) if m.lastindex else m.group()
            secrets.append(dict(file=rel,line=text.count('\n',0,m.start())+1,kind=kind,length=len(val),sha256=hashlib.sha256(val.encode()).hexdigest()))
    for n,line in enumerate(text.splitlines(),1):
        if re.search(r'(?i)\bDELL\b|libailiu|re0721|[A-Za-z]:[\\/]+Users[\\/]+',line): identity.append(dict(file=rel,line=n))
        if (rel=='README.md' or rel.startswith('docs/') or rel.startswith('reports/')) and re.search(r'0/48|493|486|7 passed|无独立实验产物|四臂.{0,20}零|未重跑',line): statements.append(dict(file=rel,line=n,text=line))
    if rel.startswith('reports/'):
        hits=[]; lines=text.splitlines()
        for n,line in enumerate(lines,1):
            if risk.search(line):
                hits.append(dict(line=n,context='\n'.join(lines[max(0,n-2):min(len(lines),n+1)])))
        report_reviews.append(dict(file=rel,bytes=p.stat().st_size,sha256=sha(p),title=lines[0] if lines else '',content_scanned=True,risk_context_count=len(hits)))
        if hits: report_flags.append(dict(file=rel,contexts=hits))
save('public_content_scan.json',dict(text_files_scanned=text_count,credentials=secrets,identity_residuals=identity,forbidden_files=forbidden,reports=report_reviews,report_contexts=report_flags,statements=statements))

old=json.loads((REPO/'review/PRIMOAGENT_FINAL_DELIVERY_ACCEPTANCE/original_inventory.json').read_text(encoding='utf-8'))
now=json.loads((E/'delivery_inventory.json').read_text(encoding='utf-8'))
changed=[n for n in old.keys() & now.keys() if old[n]!=now[n]]
save('copy_provenance.json',dict(
    excluded_original_reports_present={n:(R/'reports'/n).exists() for n in ['PRIMOAGENT_P7B_1_CODEX_INDEPENDENT_AUDIT.md','PRIMOAGENT_P7B_5C_INDEPENDENT_EVALUATION_REPORT.md','PRIMOAGENT_P7B_6E_FINAL_INDEPENDENT_EVALUATION_REPORT.md','PRIMOAGENT_FINAL_INDEPENDENT_DELIVERY_ACCEPTANCE.md']},
    license_unchanged=old['LICENSE']==now['LICENSE'],
    third_party_attribution_unchanged=old['docs/ATTRIBUTION_AND_LICENSE.md']==now['docs/ATTRIBUTION_AND_LICENSE.md'],
    unchanged_original_src_files=sum(n.startswith('src/') and old[n]==now.get(n) for n in old),
    unchanged_original_script_files=sum(n.startswith('scripts/') and old[n]==now.get(n) for n in old),
    changed_code_files=sorted(n for n in changed if n.endswith('.py')),
    changed_files=sorted(changed),sanitization_declaration=json.loads((R/'manifest.json').read_text(encoding='utf-8'))['sanitization']))

class Page(HTMLParser):
    def __init__(self): super().__init__();self.imgs=[];self.tables=0;self.external=[]
    def handle_starttag(self,t,a):
        a=dict(a)
        if t=='img': self.imgs.append(a.get('src',''))
        if t=='table': self.tables+=1
        for k in ['src','href']:
            if a.get(k,'').startswith(('http:','https:','//')):self.external.append(a[k])
page=Page();page.feed((R/'demo/index.html').read_text(encoding='utf-8'))
save('page_resource_check.json',dict(image_count=len(page.imgs),table_count=page.tables,missing=[x for x in page.imgs if not (R/'demo'/x).exists()],external=page.external,browser_retested=False,scope='existing Final.2 GUI limitation retained; no new browser scope or route'))
print(json.dumps(dict(text_files=text_count,reports=len(report_reviews),credential_candidates=secrets,identity_residuals=identity,forbidden_files=forbidden,changed_code_files=sorted(n for n in changed if n.endswith('.py')),report_risk_contexts=[dict(file=x['file'],contexts=len(x['contexts'])) for x in report_flags]),ensure_ascii=False,indent=2))

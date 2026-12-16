"""Diagnose Yahoo Finance reachability: cookie -> crumb -> chart chain."""
import requests, warnings, sys
warnings.filterwarnings("ignore")
sys.stdout.reconfigure(encoding="utf-8")

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"}
s = requests.Session()
s.headers.update(UA)

print("1) fc.yahoo.com (cookie):", end=" ")
try:
    r = s.get("https://fc.yahoo.com", timeout=15, allow_redirects=False)
    print(f"HTTP {r.status_code}, cookies={dict(s.cookies).keys()}")
except Exception as e:
    print(f"FAIL {type(e).__name__}: {str(e)[:100]}")

print("2) getcrumb:", end=" ")
try:
    r = s.get("https://query2.finance.yahoo.com/v1/test/getcrumb", timeout=15)
    print(f"HTTP {r.status_code}, body={r.text[:60]!r}")
    crumb = r.text.strip() if r.status_code == 200 else None
except Exception as e:
    print(f"FAIL {type(e).__name__}: {str(e)[:100]}")
    crumb = None

for host in ("query1", "query2"):
    url = f"https://{host}.finance.yahoo.com/v8/finance/chart/AAPL?range=1mo&interval=1d"
    if crumb:
        url += f"&crumb={crumb}"
    print(f"3) {host} chart:", end=" ")
    try:
        r = s.get(url, timeout=15)
        body = r.text[:120].replace("\n", " ")
        print(f"HTTP {r.status_code}, body={body!r}")
    except Exception as e:
        print(f"FAIL {type(e).__name__}: {str(e)[:100]}")

#!/usr/bin/env python3
"""Post-deployment smoke test for AdvisorFlow.

Calls the main endpoints after a deploy and reports what passed and failed:
  1. The API is up: GET /health, retried while the free tier cold-starts.
  2. Salesforce connectivity: the public read endpoints (/api/households,
     /api/opportunities, /api/activities, /api/dashboard) return 200 with JSON.
     They read live from Salesforce, so this proves the API can reach the org.
  3. Write protection: POST /api/households without a token is refused
     (401, or 403 on a read-only deployment). Nothing is created.
  4. The web app's front page loads.

Standard library only, so it runs anywhere Python 3.9+ is installed.
Exits with code 1 if any check fails, so a pipeline step can fail the release.

Usage:
  python scripts/smoke_test.py
  python scripts/smoke_test.py --api https://<api-host> --web https://<web-host> --json
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

DEFAULT_API = "https://app-advisorflow-api-ee1.azurewebsites.net"
DEFAULT_WEB = "https://zealous-pebble-02abce610.4.azurestaticapps.net"

# Reads are anonymous since API 1.6.0; each one queries Salesforce.
READ_ENDPOINTS = ["/api/households", "/api/opportunities", "/api/activities", "/api/dashboard"]


def call(url, method="GET", body=None, timeout=30):
    """Return (status, milliseconds, text, error)."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"User-Agent": "advisorflow-smoke-test", "Accept": "application/json",
                                          **({"Content-Type": "application/json"} if data else {})})
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, int((time.perf_counter() - start) * 1000), resp.read(65536).decode("utf-8", "replace"), None
    except urllib.error.HTTPError as e:
        return e.code, int((time.perf_counter() - start) * 1000), "", None
    except Exception as e:  # DNS, timeout, TLS
        return 0, int((time.perf_counter() - start) * 1000), "", str(e)


def main():
    parser = argparse.ArgumentParser(description="AdvisorFlow post-deployment smoke test")
    parser.add_argument("--api", default=os.environ.get("AF_API_URL", DEFAULT_API))
    parser.add_argument("--web", default=os.environ.get("AF_WEB_URL", DEFAULT_WEB))
    parser.add_argument("--retries", type=int, default=18, help="health retries, 10 seconds apart")
    parser.add_argument("--json", action="store_true", help="print a JSON report")
    args = parser.parse_args()
    api, web = args.api.rstrip("/"), args.web.rstrip("/")
    results = []

    def record(check, ok, detail):
        results.append({"check": check, "status": "PASS" if ok else "FAIL", "detail": detail})

    # 1. Health, retried while the app wakes up
    for attempt in range(1, args.retries + 1):
        status, ms, _, err = call(f"{api}/health")
        if status == 200:
            break
        time.sleep(10)
    record("API health", status == 200,
           f"200 in {ms} ms (attempt {attempt})" if status == 200 else f"status {status} {err or ''}".strip())

    # 2. Read endpoints: 200 with valid JSON means Salesforce answered
    for path in READ_ENDPOINTS:
        status, ms, text, err = call(f"{api}{path}")
        try:
            json.loads(text)
            valid = True
        except ValueError:
            valid = False
        ok = status == 200 and valid
        record(f"Read {path}", ok,
               f"200 JSON in {ms} ms" if ok else f"status {status}{' (not JSON)' if status == 200 else ''} {err or ''}".strip())

    # 3. Writes need a signed-in advisor; an anonymous POST must be refused
    status, ms, _, err = call(f"{api}/api/households", method="POST", body={})
    record("Writes need sign-in", status in (401, 403),
           f"anonymous POST refused ({status})" if status in (401, 403) else f"expected 401/403, got {status} {err or ''}".strip())

    # 4. Web front page
    status, ms, text, err = call(web)
    ok = status == 200 and "<html" in text.lower()
    record("Web app loads", ok, f"200 in {ms} ms" if ok else f"status {status} {err or ''}".strip())

    failed = sum(r["status"] == "FAIL" for r in results)
    if args.json:
        print(json.dumps({"api": api, "web": web, "passed": failed == 0, "results": results}, indent=2))
    else:
        print(f"\nAdvisorFlow smoke test  {api}\n")
        for r in results:
            print(f"  [{r['status']}] {r['check']:<28} {r['detail']}")
        print(f"\n{'ALL CHECKS PASSED' if failed == 0 else f'{failed} CHECK(S) FAILED'}\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

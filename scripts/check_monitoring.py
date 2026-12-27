"""Check target discovery, rule evaluation and every provisioned PromQL query."""
import argparse
import json
import math
import re
from pathlib import Path
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

BOARDS = Path(__file__).resolve().parents[1]/"monitoring/grafana/dashboards"


def validate_demo(api, workers):
    board = json.loads((BOARDS.parents[2]/"demo/boards/live.json").read_text())
    end = int(time.time())
    failed = []
    count = 0
    # Historical chart samples should not hide a current exporter timeout.
    for expr in ('up{job="state"} == 1', 'pipeline_state_up == 1', 'demo_records_stored >= 0'):
        if not api("query", query=expr)["result"]:
            failed.append("Missing current demo reading: "+expr)
    online = api("query",query='up{job="workers"} == 1')["result"]
    if len(online) != workers:
        failed.append(f"Expected {workers} live workers, found {len(online)}")
    for panel in board["panels"]:
        for target in panel.get("targets",[]):
            count += 1
            name = panel["title"]
            try:
                if target["datasource"]["uid"] != "demo-prom":
                    raise ValueError("wrong datasource")
                expr = target["expr"]
                if target["instant"]:
                    rows = api("query",query=expr)["result"]
                else:
                    rows = api("query_range",query=expr,start=end-300,end=end,step=5)["result"]
                if name == "Availability":
                    roster = {r["metric"]["worker"] for r in api("query",query="worker_expected")["result"]}
                    if not roster or not roster <= {r["metric"]["worker"] for r in rows}:
                        raise ValueError("configured worker missing")
                if not any(math.isfinite(float(v)) for r in rows for _,v in
                           (r["values"] if "values" in r else [r["value"]])):
                    if name.startswith(("Mean ","Worker CPU","Worker RAM")) or workers == 0:
                        print("Idle or unsupported:",name)
                    else:
                        failed.append("Empty "+name)
            except Exception as exc:
                failed.append(f"{name}: {exc}")
    for failure in failed:
        print(failure)
    print(count,"demo queries checked;",len(failed),"failures")
    return int(bool(failed))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url")
    parser.add_argument("--demo",action="store_true")
    parser.add_argument("--workers",type=int)
    parser.add_argument("--resources",action="store_true")
    args = parser.parse_args()
    args.url = args.url or ("http://localhost:39090" if args.demo else "http://localhost:9090")
    if args.workers is None:
        args.workers = 1 if args.demo else 4

    def api(path,**params):
        with urlopen(args.url+"/api/v1/"+path+"?"+urlencode(params),timeout=10) as response:
            result = json.load(response)
        if result["status"] != "success":
            raise ValueError(result["error"])
        return result["data"]

    if args.demo:
        return validate_demo(api, args.workers)

    failures = []
    targets = api("targets",state="active")["activeTargets"]
    required = set("workers api enricher rabbitmq queues postgres_exporter pushgateway state grafana prometheus".split())
    if args.workers == 0:
        required.discard("workers")
    if args.resources:
        required.add("cadvisor")
    for target in targets:
        job = target["labels"]["job"]
        required.discard(job)
        print(job,target["health"])
        if target["health"] != "up":
            failures.append(job+" "+target["lastError"])
    failures.extend("Missing "+name for name in required)
    workers = api("query",query="worker_info")["result"]
    # A stopped replica can leave gaps in Compose numbering.
    online = {item["metric"].get("worker","") for item in workers}
    if (len(workers) != args.workers or len(online) != args.workers or
            any(not re.fullmatch(r"worker-[1-9][0-9]*", name) for name in online)):
        failures.append("Wrong worker labels or count")
    baseline = api("query",query="max(expected_workers)")["result"]
    if not baseline:
        failures.append("Worker baseline unavailable")
    expected_count = int(float(baseline[0]["value"][1])) if baseline else 0
    roster = {f"worker-{n+1}" for n in range(expected_count)}
    rules = [r for g in api("rules")["groups"] for r in g["rules"]]
    if len(rules)<9 or any(r["health"]!="ok" for r in rules):
        failures.append("Missing or unhealthy recording rules")
    for q in ("pipeline_state_up","pg_up"):
        if not any(float(t["value"][1])==1 for t in api("query",query=q)["result"]):
            failures.append(q+" is down")
    sources = {"inbox","hn","github","huggingface","stackexchange","arxiv","swebench","aider","epoch"}
    for metric in ("source_health","source_interval_seconds","source_records_fetched",
                   "source_records_inserted","source_records_skipped"):
        actual = {r["metric"]["source"] for r in api("query",query=metric)["result"]}
        if sources - actual:
            failures.append(f"{metric} missing {sorted(sources-actual)}")
    end = int(time.time())
    count = 0
    files = sorted(BOARDS.glob("*.json"))
    if len(files)!=7 or (BOARDS/"overview.json").exists() or not (BOARDS/"glance.json").is_file():
        failures.append("Expected seven dashboards including At a glance")
    for path in files:
        board = json.loads(path.read_text())
        glance = path.stem == "glance"
        if glance:
            kinds = [item["type"] for item in board["panels"]]
            if kinds.count("stat") != 12 or kinds.count("timeseries") != 2:
                failures.append("At a glance must contain twelve stats and two charts")
        if path.stem == "workers":
            if [p["type"] for p in board["panels"] if p["type"] != "row"] != ["stat","bargauge","bargauge"]:
                failures.append("Workers needs one status strip and two comparisons")
        for panel in board["panels"]:
            for target in panel.get("targets",[]):
                count += 1
                expr = target["expr"].replace("$worker",".*").replace("$source",".*")
                name = f'{path.stem}: {panel["title"]} [{target["refId"]}]'
                try:
                    if target["instant"]:
                        rows = api("query",query=expr)["result"]
                    else:
                        rows = api("query_range",query=expr,start=end-(300 if glance else 900),end=end,step=5)["result"]
                    if path.stem == "workers":
                        names = {r["metric"].get("worker") for r in rows}
                        if panel["type"] == "stat":
                            offline = {r["metric"]["worker"] for r in rows if r["value"][1] == "-1"}
                            if names != roster | online or offline != roster - online:
                                failures.append("Incorrect worker status roster")
                        elif not online and not rows:
                            print("No online worker counters:",name)
                            continue
                        if not online <= names:
                            failures.append("Missing worker readings: "+name)
                    if glance:
                        samples = [r["value"] if "value" in r else r["values"][-1] for r in rows]
                        if (len(samples) != 1 or not math.isfinite(float(samples[0][1]))
                                or (not target["instant"] and samples[0][0] != end)):
                            failures.append("Expected one current numeric series: "+name)
                        continue
                    if any(math.isfinite(float(v)) for r in rows for _,v in
                           (r["values"] if "values" in r else [r["value"]])):
                        continue
                    if (("container_" in expr and not args.resources) or
                            any(k in expr for k in ("quantile","p95","pipeline_claims",
                                "pipeline_processing_errors","worker_last_success_timestamp_seconds","pipeline:workers =="))):
                        print("Expected idle or optional:",name)
                    else:
                        failures.append("Empty "+name)
                except HTTPError as exc:
                    failures.append(f"{name} HTTP {exc.code} {exc.read().decode(errors='replace')[:500]}")
                except Exception as exc:
                    failures.append(name+" "+str(exc))
    print(count,"queries checked;",len(failures),"failures")
    for failure in failures:
        print(failure)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())

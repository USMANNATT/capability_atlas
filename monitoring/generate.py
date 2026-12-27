"""Generate Grafana's file format using Python's standard library."""
import json
from pathlib import Path

root = Path(__file__).parent / "grafana"
ds = {"type":"prometheus","uid":"prom"}
alerts = [
    ("WorkerDown","pipeline:workers - max(expected_workers)","lt",0,"1m","Fewer workers than expected","Check worker logs and restore replicas."),
    ("QueueBacklog","pipeline:ready","gt",20,"2m","More than 20 batches waiting","Check database health before adding workers."),
    ("DeadLetterGrowing","delta(pipeline:dead[2m])","gt",0,"0s","Dead letters increased","Inspect failed batches before replay."),
    ("HighFailureRate","pipeline:error_ratio","gt",.1,"10s","Over 10% of attempts failed","Inspect processing errors by stage."),
    ("HighBatchLatency","max(worker:batch_p95_seconds)","gt",30,"30s","Slowest p95 exceeds 30 seconds","Check database load and batch sizes."),
    ("IngestionStale","time() - (max(ingestion_last_success_timestamp_seconds) or max(process_start_time_seconds{job=\"pushgateway\"}))","gt",7200,"1m","No collection success for two hours","Check ingestion-scheduler logs and per-source status."),
    ("AggregationStale","time() - (max(aggregation_last_success_timestamp_seconds) or max(process_start_time_seconds{job=\"pushgateway\"}))","gt",7200,"1m","Claims have not refreshed for two hours","Check claim scheduler logs."),
    ("DatabaseDown",'min(pg_up) or vector(0)',"lt",1,"10s","PostgreSQL is unavailable","Check postgres and exporter health."),
    ("AICircuitBreakerOpen","max(ai_circuit_breaker_open)","gt",0,"0s","AI requests paused","Check provider availability and request limits."),
    ("PendingBatchesOld","max(oldest_pending_batch_age_seconds)","gt",600,"1m","A pending retry is over ten minutes old","Inspect retry errors and queue consumers.")
]
rules = []
for name,expr,op,limit,delay,summary,action in alerts:
    a = dict(refId="A",datasourceUid="prom",relativeTimeRange={"from":60,"to":0},
             model=dict(refId="A",expr=expr,instant=True,range=False,datasource=ds,intervalMs=1000,maxDataPoints=43200))
    condition=dict(evaluator=dict(type=op,params=[limit]),operator={"type":"and"},
                   query={"params":["B"]},reducer={"type":"last","params":[]},type="query")
    b = dict(refId="B",datasourceUid="__expr__",relativeTimeRange={"from":0,"to":0},
             model=dict(refId="B",type="threshold",expression="A",conditions=[condition],
                        datasource={"type":"__expr__","uid":"__expr__"},intervalMs=1000,maxDataPoints=43200))
    rules.append(dict(uid="atlas-"+name.lower(),title=name,condition="B",data=[a,b],
        noDataState="OK",execErrState="Error",annotations=dict(summary=summary,description=action),
        labels=dict(severity="warning" if name in ("AICircuitBreakerOpen","HighBatchLatency","PendingBatchesOld") else "critical"),
        **{"for":delay}))
config=dict(apiVersion=1,groups=[dict(orgId=1,name="Health",folder="Atlas",interval="10s",rules=rules)])
(root/"provisioning/alerting/rules.yaml").write_text(json.dumps(config,indent=2)+"\n")

boards = {"overview":"Overview","workers":"Workers","queues":"Queues","ingestion":"Ingestion and sources",
          "data":"Data and database","ai":"AI enrichment","viva":"Viva board"}
colors = ["#387AC7","#9367CE","#00A5AB","#C15C9F"]
w = '{worker=~"$worker"}'
s = '{source=~"$source"}'
rate = lambda key: f"sum(rate({key}[1m]))"
published = rate("rabbitmq_global_messages_received_total")+" * 60"
delivered = rate("rabbitmq_global_messages_delivered_total")+" * 60"
acked = rate("rabbitmq_global_messages_acknowledged_total")+" * 60"
firing = 'sum(grafana_alerting_alerts{state="alerting"})'
expected = 'max(expected_workers)'
depth = 'pipeline:ready'
age = 'time() - max(ingestion_last_success_timestamp_seconds)'
agg = 'time() - max(aggregation_last_success_timestamp_seconds)'
worker_rate = 'worker:batches_per_minute'+w
db = 'min(pg_up)'
idle = 'Waiting for activity'
guide = {
    "glance":"",
    "overview":"Check workers, broker and database before scaling.",
    "workers":"Look for uneven load or repeated retries. Inspect worker logs.",
    "queues":"A sustained rise means workers are falling behind. Check consumers and database health.",
    "ingestion":"Check hourly cron, upstream availability and the collector log.",
    "data":"Investigate database availability, slow writes or validation errors.",
    "ai":"Check provider errors, cache and the daily budget. Templates remain available.",
    "viva":"Compare the change with demo markers. Restore stopped services and verify catch-up."
}
panels = []


def start(key):
    global board
    board = key
    panels.clear()


def row(title):
    global y,x
    y = max((p["gridPos"]["y"]+p["gridPos"]["h"] for p in panels),default=0)
    panels.append(dict(id=len(panels)+1,type="row",title=title,collapsed=False,panels=[],
                       gridPos=dict(x=0,y=y,w=24,h=1)))
    y += 1
    x = 0


def panel(title,expr,legend,unit="short",kind="timeseries",width=12,limits=None,
          note="",empty=idle,stack=False,height=7):
    global x,y
    if x+width>24:
        y = max(p["gridPos"]["y"]+p["gridPos"]["h"] for p in panels)
        x = 0
    series = expr if isinstance(expr,list) else [(legend,expr)]
    instant = kind in ("stat","table","bargauge","gauge")
    targets = [dict(refId=chr(65+i),expr=q,legendFormat=k,datasource=ds,instant=instant,
                    range=not instant,format="heatmap" if kind=="heatmap" else "time_series")
               for i,(k,q) in enumerate(series)]
    reverse = limits and limits[0]>limits[1]
    steps = [dict(value=None,color="red" if reverse else "green")]
    if limits:
        low,high=sorted(limits)
        steps.extend([dict(value=low,color="yellow"),dict(value=high,color="green" if reverse else "red")])
    defaults = dict(unit=unit,noValue=empty,thresholds=dict(mode="absolute",steps=steps),
                    color=dict(mode="thresholds" if limits or kind=="stat" else "palette-classic"))
    if unit=="bool":
        defaults.update(min=0,max=1)
    elif unit=="percentunit":
        defaults.update(min=0,max=1)
    elif unit!="signed":
        defaults["min"]=0
    else:
        defaults["unit"]="short"
    opts = dict(legend=dict(displayMode="list",placement="bottom",showLegend=True),
                tooltip=dict(mode="multi",sort="desc"))
    if kind=="timeseries":
        defaults["custom"]=dict(axisLabel=title.split(" · ")[0],lineWidth=2,fillOpacity=28 if stack else 7,
            showPoints="never",stacking=dict(mode="normal" if stack else "none",group="A"),
            thresholdsStyle=dict(mode="dashed" if limits else "off"))
    if instant:
        opts.update(reduceOptions=dict(calcs=["lastNotNull"],values=False,fields=""),
                    colorMode="background",graphMode="none",textMode="auto",orientation="auto")
    if kind=="state-timeline":
        opts.update(mergeValues=True,showValue="never")
        defaults["mappings"]=[dict(type="value",options={"0":{"text":"Idle","color":"blue"},
                                                       "1":{"text":"Busy","color":"green"}})]
    if kind=="heatmap":
        opts=dict(calculate=False,yAxis=dict(unit="s",axisLabel="Batch time (s)"),
                  color=dict(mode="scheme",scheme="Blues"),tooltip=dict(show=True))
    overrides=[dict(matcher=dict(id="byName",options=f"worker-{i}"),
                    properties=[dict(id="color",value=dict(mode="fixed",fixedColor=c))])
               for i,c in enumerate(colors,1)] if kind=="timeseries" else []
    p=dict(id=len(panels)+1,title=title,type=kind,description=(note+" "+guide[board]).strip(),
           gridPos=dict(x=x,y=y,w=width,h=height),targets=targets,datasource=ds,options=opts,
           fieldConfig=dict(defaults=defaults,overrides=overrides))
    if kind=="table":
        targets[0]["format"]="table"
        defaults["custom"]={"cellOptions":{"type":"color-background"}}
        p["transformations"]=[dict(id="organize",options=dict(
            excludeByName={k:True for k in ("Time","job","instance","__name__")},
            renameByName={"Value":"Time since success","source":"Source"}))]
    panels.append(p)
    x += width


def tile(title,q,unit="short",limits=None,width=6,note=""):
    panel(title,q,title,unit,"stat",width,limits,note,"No report yet",height=4)


def save():
    variables=[]
    for var,metric in [("worker","worker_info"),("source","pipeline_records|fetch_success")]:
        if any("$"+var in t["expr"] for p in panels for t in p.get("targets",[])):
            variables.append(dict(name=var,label=var.title(),type="query",datasource=ds,
                query='label_values({__name__=~"'+metric+'"}, '+var+')',includeAll=True,allValue=".*",
                multi=True,refresh=1,current={"text":"All","value":"$__all"}))
    if board == "ingestion":
        for variable in variables:
            if variable["name"]=="source":
                variable["query"]="label_values(source_health, source)"
    d=dict(uid="atlas-"+board,title=boards[board],tags=["Capability Atlas"],schemaVersion=39,
        timezone="browser",editable=False,refresh="5s",time={"from":"now-15m","to":"now"},
        links=[dict(type="link",title=v,url="/d/atlas-"+k,keepTime=True) for k,v in boards.items() if k!=board and k!="glance"],
        templating=dict(list=variables),panels=panels,
        annotations=dict(list=[dict(name="Demo",type="tags",tags=["atlas-demo"],enable=True,
                         datasource=dict(type="grafana",uid="-- Grafana --"),iconColor="#B877D9",
                         target=dict(type="tags",tags=["atlas-demo"],matchAny=False))]))
    if board in ("overview","glance"):
        other = "overview" if board == "glance" else "glance"
        d["links"] = [link for link in d["links"] if link["url"] != "/d/atlas-"+other]
        d["links"].insert(0, dict(type="link",title=boards[other],url="/d/atlas-"+other,keepTime=False))
    if board == "glance":
        d["time"]["from"] = "now-5m"
    if board == "overview":
        # A single number per status tile and clear labels for online vs expected.
        for p in panels:
            if p["type"] == "stat" and len(p["targets"]) == 1:
                p["options"]["textMode"] = "value"
    (root/"dashboards"/(board+".json")).write_text(json.dumps(d,indent=2,ensure_ascii=False)+"\n")


boards["glance"] = "At a glance"
start("overview")
row("Is it alive?")
panel("Workers up / expected",[("Online","pipeline:workers"),("Expected",expected)],"",
      kind="stat",width=6,height=4,note="Fewer online than expected means missing replicas.")
panels[-1]["options"]["textMode"]="value_and_name"
panels[-1]["fieldConfig"]["defaults"]["color"]=dict(mode="fixed",fixedColor="blue")
tile("Database reachable",db,"bool",(.99,.5),4,"False means the exporter cannot reach PostgreSQL.")
tile("Active alerts",firing,"short",(1,2),4,"Any alert needs review below.")
tile("Waiting batches",depth,"short",(10,20),5,"Over 20 for two minutes triggers an alert.")
tile("Batches per minute","pipeline:batches_per_minute","short",None,5,"A flat zero is normal only when the queue is empty.")
row("Is the data fresh?")
tile("Last ingestion · age",age,"s",(3600,7200),6,"Over two hours is stale.")
tile("Last aggregation · age",agg,"s",(3600,7200),6,"Over two hours is stale.")
tile("Dead letters","pipeline:dead","short",(1,2),6,"Inspect any quarantined message.")
tile("Failed attempts · 15 min","sum(increase(batches_failed_total[15m]))","short",(1,3),6,"Includes retries. Prometheus estimates increases.")
row("Is it keeping up?")
panel("Batches per minute · in vs out",[("Published",published),("Processed","pipeline:batches_per_minute")],"",note="A sustained gap signals accumulating work.")
panel("Waiting batches",depth,"Waiting",limits=(10,20),note="Over 20 for two minutes is a backlog.")
panel("Batches per minute · load sharing",worker_rate,"{{worker}}",stack=True,note="A missing color under load can indicate a disconnected worker.")
panel("Slowest 5% · batch time","worker:batch_p95_seconds"+w,"{{worker}}","s",limits=(15,30),note="95% finish within this duration. Investigate above 30 seconds.")
row("Is anything failing?")
panel("Failed attempts · share","pipeline:error_ratio","Failure ratio","percentunit",limits=(.05,.1),note="Over 10% is high.")
panels.append(dict(id=90,title="Which alerts are firing?",type="alertlist",gridPos=dict(x=12,y=y,w=12,h=7),
    description="Open firing alerts for the recovery note. An empty list means no firing rules.",
    options=dict(showOptions="current",maxItems=10,stateFilter=dict(firing=True,pending=False,noData=False,normal=False,error=True))))
row("Can people reach the dashboard?")
panel("Open WebSocket connections","active_websocket_connections","Connected","short",width=8,note="Zero with open browsers suggests a disconnect.")
panel("Refreshes sent per second",rate("websocket_messages_pushed_total"),"Refreshes",width=8,note="Expect updates after successful rebuilds.")
panel("HTTP requests per second","sum by(status)(rate(http_requests_total[1m]))","{{status}}",width=8,note="Check dashboard logs for 5xx responses.")
panel("HTTP response time · p95","histogram_quantile(.95,sum by(le)(rate(http_request_duration_seconds_bucket[1m])))","p95","s",width=24,limits=(.5,2),note="High latency makes field results slow to open.",empty="No recent HTTP requests")
save()

start("workers")
row("Who is working?")
panel("Worker activity","worker_busy"+w,"{{worker}}","short","state-timeline",24,note="Blue is idle, green busy. Long busy periods suggest a slow batch.")
panel("Records written per second","rate(rows_written_total"+w+"[1m])","{{worker}}","rps",note="Look for zero writes during sustained deliveries.")
panel("Skipped rows per minute","sum by(reason)(rate(records_skipped_total"+w+"[1m]))*60","{{reason}}",note="Investigate invalid rows. Duplicates and older rows are filtered intentionally.")
row("What needs attention?")
for title,key in [("Checksum failures","checksum_failures"),("Duplicate deliveries","duplicate_deliveries"),("Retry attempts","batches_retried"),("Database errors","db_errors")]:
    panel(title+" · 15 min","sum by(worker)(increase("+key+"_total"+w+"[15m]))","{{worker}}",width=6,
          limits=None if key=="duplicate_deliveries" else (1,3),note="An increase indicates replay or failed work. Check whether rows also grew.")
panel("Sent to dead letters · 15 min","sum by(worker)(increase(batches_dead_lettered_total"+w+"[15m]))","{{worker}}",limits=(1,2),note="Investigate quarantined batches. Prometheus estimates increases.")
panel("Time since last worker success","time() - (worker_last_success_timestamp_seconds"+w+" > 0)","{{worker}}","s",note="Long gaps are normal without work. Check consumers if the queue grows.",empty="No completed deliveries yet")
panel("Worker starts observed · 15 min","changes((max by(worker)(worker_started_timestamp_seconds"+w+"))[15m:5s])","{{worker}}",width=24,limits=(1,3),note="A change means the worker process restarted. First starts are excluded.")
panel("Time since worker start","time()-worker_started_timestamp_seconds"+w,"{{worker}}","s",note="A drop indicates a restart.")
panel("Batch duration distribution","sum by(le)(increase(batch_processing_seconds_bucket"+w+"[1m]))","{{le}}","s","heatmap",note="Darker cells at the top indicate slow batches.")
row("Are containers constrained? · optional resources profile")
for title,q,unit in [("CPU cores used","rate(container_cpu_usage_seconds_total","short"),("Working memory","container_memory_working_set_bytes","bytes")]:
    q+='''{container_label_com_docker_compose_service="worker"}'''+("[1m])" if unit=="short" else "")
    panel(title,'sum by(worker)(label_replace('+q+', "worker", "worker-$1", "container_label_com_docker_compose_container_number", "([0-9]+)"))',"{{worker}}",unit,
          note="Compare sustained growth with throughput and host capacity.",empty="Enable the resources profile")
save()

start("queues")
row("Where is the work?")
qfilter='{job="queues",queue!~".*[.]dead"}'
panel("Messages in the main queue",[(k,"sum(rabbitmq_queue_messages"+suffix+qfilter+")") for k,suffix in [("Ready","_ready"),("In progress","_unacked"),("Total","")]],"",note="Ready means waiting. In progress means delivered without an ACK.")
panel("Broker messages per minute",[("Published",published),("Delivered",delivered),("Acknowledged",acked)],"",note="If acknowledgements lag deliveries, inspect stuck workers.")
panel("Connected consumers","sum(rabbitmq_queue_consumers"+qfilter+")","Consumers",width=8,note="Should match the worker replica count.")
panel("Dead-letter queue","pipeline:dead","Messages",width=8,limits=(1,2),note="Check failed batches if this grows.")
panel("Redeliveries per minute",rate("rabbitmq_global_messages_redelivered_total")+" * 60","Redelivered",width=8,note="Expect a spike after a worker crash.")
panel("Waiting queue growth per second","queue:backlog_growth","Net change","signed",width=24,note="Positive values indicate a growing backlog.")
save()

def expected_scale(online):
    # Read the configured replica count into the scale maximum without drawing a second stat.
    online["targets"].append(dict(online["targets"][0],refId="B",expr="max(expected_workers) or vector(0)",
                                  instant=True,range=False,legendFormat="Expected"))
    online["transformations"]=[dict(id="configFromData",options=dict(configRefId="B",
        mappings=[dict(fieldName="Expected",handlerKey="max",reducerId="lastNotNull")]))]
    online["fieldConfig"]["defaults"]["thresholds"]["mode"]="percentage"


start("ingestion")
row("Is the pipeline keeping up?")
tile("Workers online","pipeline:workers",width=6,limits=(100,1),note="Compare this with the configured worker count.")
expected_scale(panels[-1])
tile("Batches waiting","max(pipeline:ready) or vector(0)",limits=(10,20),note="A growing queue means processing is behind.")
tile("Last aggregation · age",agg,"s",(3600,7200),note="A long delay means dashboard claims may be stale.")
tile("Failed sources",'count(source_health == 3) or vector(0)',limits=(.5,1),note="Look at the source status below to identify the failure.")
row("Which sources need attention?")
panel("Current status","source_health"+s,"{{source}}",kind="stat",width=24,height=5,
      note="A source is delayed when overdue by more than one minute or waiting for a provider pause.")
status = panels[-1]
status["options"].update(colorMode="value",textMode="value_and_name",justifyMode="center")
status["fieldConfig"]["defaults"]["mappings"]=[dict(type="value",options={
    str(code):dict(text=text,color=color) for code,text,color in [
        (-1,"Off","gray"),(0,"No run yet","gray"),(1,"Healthy","green"),
        (2,"Delayed","yellow"),(3,"Failed","red")]})]
for title,metric,sign in [("Time since last success","success",-1),("Next check in","due",1)]:
    q="source_"+metric+"_timestamp_seconds"+s
    expr="clamp_min(("+q+" - time()) * "+str(sign)+",0) and ("+q+" > 0)"
    panel(title,expr,"{{source}}","s","bargauge",12,note="Times follow each source's own interval. Disabled or unreported sources have no timer.",empty="No scheduled run yet")
row("How many checks ran?")
panel("Successful checks","source_runs_ok"+s,"{{source}}",note="Includes unchanged checks. Flat lines beyond the interval warrant investigation.")
panel("Failed checks","source_runs_failed"+s,"{{source}}",note="Repeated failures indicate a provider, storage or broker issue.")
panel("Check duration","source_duration_seconds"+s,"{{source}}","s",note="The latest attempt includes staging and publication. Watch for a sustained rise.")
panel("Checks with no changes","source_unchanged"+s,"{{source}}",note="These successful polls did not need a new queue message.")
row("What happened to the records?")
for key,title in [("fetched","Records read"),("inserted","New records stored"),
                  ("updated","Changed records stored"),("skipped","Duplicates, older or unchanged rows skipped")]:
    panel(title,"source_records_"+key+s,"{{source}}",note="Cumulative counts from completed per-source batches. Identical captures are skipped before parsing.")
row("What did the providers return?")
panel("Fetch time per source","fetch_duration_seconds"+s,"{{source}}","s",note="Rising fetch times can indicate upstream throttling.")
panel("Bytes downloaded per source","bytes_fetched"+s,"{{source}}","bytes",note="A sudden drop could signal a partial response.")
row("Did collection reach the queue?")
tile("Batches published · last run","batches_published",width=6,note="Zero is normal for a successful unchanged check.")
tile("Last collection succeeded","ingestion_last_run_success","bool",(.99,.5),6,"False means the collector failed.")
tile("Pending retries",'pipeline_batches{status="pending"}',limits=(1,5),note="Pending counts database retries only.")
tile("Oldest pending retry","oldest_pending_batch_age_seconds","s",(300,600),note="Check delivery retries above ten minutes.")
panel("Participating sources · batches published","source_batches_published"+s,"{{source}}",kind="bargauge",width=12,note="A changed source publishes one message. Unchanged polls publish none.")
panel("Aggregation succeeded · 1 means yes","aggregation_last_run_success","Success",width=12,limits=(.99,.5),note="Zero means the latest claims rebuild failed.")
panel("Job durations",[("Ingestion","ingestion_duration_seconds"),("Aggregation","aggregation_duration_seconds")],"","s",width=24,note="Compare durations with configured job intervals.")
save()

start("data")
row("Can workers store their results?")
tile("Database up",db,"bool",(.99,.5),6,"False means unavailable.")
tile("Connections","sum(pg_stat_activity_count)",limits=(60,90),note="Compare with PostgreSQL connection limits.")
tile("Transactions per second",rate("pg_stat_database_xact_commit"),note="A flat line during work suggests blocked commits.")
tile("Database size","sum(pg_database_size_bytes)","bytes",note="Watch for sustained growth near disk capacity.")
row("What has made it through?")
panel("Batches by status","pipeline_batches","{{status}}",note="Check failed and persistent processing batches.")
panel("Stored records by source and tier","pipeline_records"+s,"{{source}} · {{tier}}","short","bargauge",note="A missing source may indicate collection or validation failures.")
panel("Model claims by field","pipeline_claims","{{domain}}","short","bargauge",note="Counts include withheld claims. Look for unexpected missing domains.")
panel("Processing errors by stage","pipeline_processing_errors","{{stage}}",note="Increasing counts point to verification, parse or record validation problems.")
panel("Claims in the latest rebuild",[("Retained","claims_written"),("Insufficient evidence","claims_insufficient_evidence")],"",width=24,note="High withholding means more evidence is needed.")
save()

start("ai")
row("Is the optional helper responding?")
tile("Breaker open · 1 means paused","ai_circuit_breaker_open",limits=(.5,1),note="An open breaker pauses calls for the current run.")
tile("503 responses per minute",rate("ai_503_total")+"*60",limits=(.1,1),note="Provider unavailable. Inspect fallback use.")
tile("Cache share · answers and calls",rate("ai_cache_hits_total")+" / clamp_min("+rate("ai_calls_total")+",0.000001)","percentunit",note="Low reuse can increase spend. Zero when idle.")
tile("Daily limit used","max(ai_daily_calls_used)/max(ai_daily_cap)","percentunit",(.75,.95),note="Calls stop at 100% of budget.")
panel("Requests and cache hits per minute","sum by(status)(rate(ai_calls_total[1m]))*60","{{status}}",note="Check sustained retries or failures.")
panel("Response time · p95","histogram_quantile(.95,sum by(le)(rate(ai_call_latency_seconds_bucket[1m])))","p95","s",limits=(5,10),note="Above ten seconds approaches timeout.",empty="No recent AI calls")
row("Are the answers usable?")
panel("Rejected answers per minute","sum by(reason)(rate(ai_rejected_total[1m]))*60","{{reason}}",width=8,note="A rise indicates verification rejected output.")
panel("Last route · 1 means selected","ai_active_model","{{model}}",width=8,note="Both zero means no requests. Persistent fallback suggests primary issues.")
panel("Daily requests vs cap",[("Used","ai_daily_calls_used"),("Budget","ai_daily_cap")],"",width=8,note="At the limit the helper skips requests.")
save()

start("viva")
row("Did scaling improve throughput?")
panel("Batches per minute by replica count",[(str(n)+" worker"+("s" if n>1 else ""),"pipeline:batches_per_minute and (pipeline:workers == "+str(n)+")") for n in (1,4)],"",height=6,note="Compare the two annotated 50-batch windows at equal load.")
panel("Workers online vs expected",[("Online","pipeline:workers"),("Expected",expected)],"",height=6,note="A dip after a crash should recover.")
row("Does the backlog drain after recovery?")
panel("Database reachable · 1 means up",db,"Database",limits=(.99,.5),width=8,height=5,note="Zero during the simulated outage is expected.")
panel("Batches waiting",depth,"Ready",limits=(10,20),width=8,height=5,note="Should fall after the database returns.")
panel("Firing alerts",firing,"Active",limits=(1,2),width=8,height=5,note="Check Overview if alerts persist.")
row("Did replay change the stored data?")
panel("Delivery and replay events per minute",[("Delivered",delivered),("Duplicates",rate("duplicate_deliveries_total")+"*60"),("Redelivered",rate("rabbitmq_global_messages_redelivered_total")+"*60")],"",width=8,height=5,note="Replays should increase duplicates without growing stored rows.")
panel("Stored records","sum(pipeline_records)","Rows",width=8,height=5,note="Should remain constant on replay.")
panel("Messages quarantined","pipeline:dead","Dead letters",width=8,limits=(1,2),height=5,note="One poison message should add one.")
save()

# Each visible stat uses a range query so Grafana can draw its history.
def glance_stat(title, query, note, steps, unit="none", mapping=None):
    panel(title, f"({query}) or vector(0)", title, unit, "stat", 6,
          note=note, empty="Unavailable", height=5)
    item = panels[-1]
    item["targets"][0].update(instant=False, range=True)
    item["options"] = dict(
        graphMode="area", colorMode="value", justifyMode="center", textMode="value",
        orientation="horizontal", wideLayout=False, text=dict(valueSize=44),
        reduceOptions=dict(calcs=["last"], values=False, fields=""))
    defaults = item["fieldConfig"]["defaults"]
    defaults.update(decimals=0, color=dict(mode="thresholds"),
        thresholds=dict(mode="absolute", steps=[dict(value=n,color=c) for n,c in steps]),
        mappings=[dict(type="special",options=dict(match="null+nan",
            result=dict(text="Unavailable",color="gray")))])
    if mapping:
        defaults["mappings"].append(dict(type="value",options=mapping))
    return item


start("glance")
row("Is it alive?")
health = ' * '.join(f'({q} > bool 0)' for q in (
    'max(up{job="rabbitmq"})', 'max(pg_up)', 'sum(up{job="workers"})', 'max(up{job="api"})'))
glance_stat("Pipeline is up", health,
    "UP requires RabbitMQ, PostgreSQL, a reachable dashboard metrics endpoint and at least one worker. DOWN means a check failed or is missing.",
    [(None,"red"),(1,"green")],mapping={"0":dict(text="DOWN",color="red"),"1":dict(text="UP",color="green")})
online = glance_stat("Workers online", 'sum(up{job="workers"})',
    "Workers answering the latest checks. Yellow means fewer than expected. Red means none are reachable.",
    [(None,"red"),(1,"yellow"),(100,"green")])
expected_scale(online)
neutral = {"0":dict(text="0",color="gray")}
glance_stat("Batches waiting","max(pipeline:ready)",
    "Messages ready for a worker. Over 20 for two minutes triggers a backlog alert. A gray zero can also mean missing queue data.",
    [(None,"green"),(10,"yellow"),(21,"red")],mapping=neutral)
glance_stat("Failed batches (last 15 min)", "round(sum(increase(batches_dead_lettered_total[15m])))",
    "Estimated messages sent to the dead-letter queue after processing failed. Any positive count needs investigation. Retries are excluded.",
    [(None,"green"),(1,"red")],mapping=neutral)
row("What has it done?")
for title,query,note in [
        ("Records stored","sum(pipeline_records)",
         "Current records in PostgreSQL. An unexpected drop or zero can indicate a database or reporting problem."),
        ("Claims on the dashboard","clamp_min(max(claims_written) - max(claims_insufficient_evidence), 0)",
         "Claims meeting the evidence requirement at the latest rebuild. Zero can mean insufficient evidence or a missing report.")]:
    glance_stat(title,query,note,[(None,"yellow"),(1,"green")],mapping=neutral)
for job in ("ingestion","aggregation"):
    # Reserve exact zero for a missing timestamp. A new success rounds to 0 min ago.
    glance_stat("Last "+job,
        f"clamp_min((time() - max({job}_last_success_timestamp_seconds > 0)) / 60, 0.001)",
        "Minutes since the last successful "+job+". Yellow after two hours and red at four hours. Gray means no success timestamp is available.",
        [(None,"green"),(120.001,"yellow"),(240,"red")],"suffix: min ago",
        {"0":dict(text="No run yet",color="gray")})
row("Is work keeping up?")
panel("Batches waiting over time","max(pipeline:ready) or vector(0)","Waiting",
      note="The dashed line marks 20 waiting messages. More than 20 for two minutes triggers an alert.")
chart = panels[-1]["fieldConfig"]["defaults"]
chart["custom"].update(fillOpacity=24,axisLabel="Batches",thresholdsStyle=dict(mode="dashed"))
chart["thresholds"]["steps"].append(dict(value=20,color="red"))
panel("Batches published vs processed per minute",
      [("Published",published+" or vector(0)"),("Processed","max(pipeline:batches_per_minute) or vector(0)")],"",
      note="A sustained gap with more published than processed means backlog is growing. Replays and dead letters also count as broker traffic. Check waiting batches for the actual depth.")
panels[-1]["fieldConfig"]["defaults"]["custom"].update(axisLabel="Batches / min",fillOpacity=0)
save()

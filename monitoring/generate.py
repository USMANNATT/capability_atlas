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

boards = {"glance":"At a glance","workers":"Workers","queues":"Queues","ingestion":"Ingestion and sources",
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
agg = 'time() - max(aggregation_last_success_timestamp_seconds > 0)'
db = 'min(pg_up)'
idle = 'Waiting for activity'
guide = {
    "glance":"",
    "workers":"",
    "queues":"A sustained rise means workers are falling behind. Check consumers and database health.",
    "ingestion":"Check ingestion-scheduler logs, upstream availability and the collector log.",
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
    # Reserve a negative value for missing telemetry. All tile measurements are nonnegative.
    missing = "No run yet" if title in ("Last aggregation · age","Batches published · last run","Last collection succeeded") else "Metric unavailable"
    panel(title,f"(max({q}) >= 0) or vector(-1)",title,unit,"stat",width,limits,note,missing,height=4)
    panels[-1]["fieldConfig"]["defaults"]["mappings"] = [
        dict(type="value", options={"-1":dict(text=missing,color="gray")})]


def save():
    variables=[]
    for var,metric in [("worker","worker_info|worker_expected"),("source","pipeline_records|fetch_success")]:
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
        links=[dict(type="link",title=v,url="/d/atlas-"+k,keepTime=True) for k,v in boards.items() if k!=board],
        templating=dict(list=variables),panels=panels,
        annotations=dict(list=[dict(name="Demo",type="tags",tags=["atlas-demo"],enable=True,
                         datasource=dict(type="grafana",uid="-- Grafana --"),iconColor="#B877D9",
                         target=dict(type="tags",tags=["atlas-demo"],matchAny=False))]))
    if board == "glance":
        d["time"]["from"] = "now-5m"
    (root/"dashboards"/(board+".json")).write_text(json.dumps(d,indent=2,ensure_ascii=False)+"\n")


start("workers")
row("Are workers ready?")
# The roster survives worker stops and is independent of time range and filters.
worker_status = "max by(worker) (worker_busy) or (max by(worker) (worker_expected) * -1)"
panel("Current status",worker_status,"{{worker}}",kind="stat",width=24,height=5,
      note="Ready means online and idle. Busy means handling a delivery. Offline means a configured worker is not reporting. This strip always shows all configured workers.",
      empty="No worker readings")
status = panels[-1]
status["options"].update(colorMode="value",textMode="value_and_name",justifyMode="center")
status["fieldConfig"]["defaults"].update(color=dict(mode="fixed",fixedColor="gray"),
    mappings=[dict(type="value",options={
        "-1":dict(text="Offline",color="red"),"0":dict(text="Ready",color="green"),
        "1":dict(text="Busy",color="blue")})])
for title,metric in [("Batches processed","batches_processed_total"),("Records written","rows_written_total")]:
    panel(title,"max by(worker) ("+metric+w+")","{{worker}}","short","bargauge",12,
          empty="No live worker readings",note="Total since each worker started. Counts reset when that worker restarts.")
    panels[-1]["fieldConfig"]["defaults"]["decimals"]=0
save()

start("queues")
row("Where is the work?")
qfilter='{job="queues",queue!~".*[.]dead"}'
panel("Messages in the main queue",[(k,"sum(rabbitmq_queue_messages"+suffix+qfilter+")") for k,suffix in [("Ready","_ready"),("In progress","_unacked"),("Total","")]],"",note="Ready means waiting. In progress means delivered without an ACK.")
panel("Broker messages per minute",[("Published",published),("Delivered",delivered),("Acknowledged",acked)],"",note="If acknowledgements lag deliveries, inspect stuck workers.")
row("Can the workers keep up?")
panel("Waiting batches · change in one minute",
      "pipeline:ready - pipeline:ready offset 1m","Change","signed","stat",12,
      note="Current waiting batches minus the count one minute ago. Positive means more waiting; negative means draining. Zero means no net change, not necessarily an empty queue.",
      empty="Need two queue readings one minute apart")
change = panels[-1]
change["targets"][0].update(instant=False,range=True)
change["options"].update(graphMode="area",colorMode="value",textMode="value",
                         justifyMode="center",reduceOptions=dict(calcs=["last"],values=False,fields=""))
change["fieldConfig"]["defaults"].update(decimals=0,
    thresholds=dict(mode="absolute",steps=[dict(value=None,color="green"),dict(value=0,color="blue"),dict(value=1,color="yellow")]),
    mappings=[dict(type="value",options={"0":dict(text="0 · No change",color="blue")}),
              dict(type="special",options=dict(match="null+nan",result=dict(text="No comparison yet",color="gray")))])
panel("Workers handling batches vs connected",
      [("Handling a batch","sum(rabbitmq_queue_messages_unacked"+qfilter+")"),
       ("Connected","sum(rabbitmq_queue_consumers"+qfilter+")")],"",
      note="Each worker holds at most one delivery until acknowledgement. When both lines match above zero and waiting batches grow, all connected workers are occupied. Short deliveries can fall between scrapes.")
row("What needs attention?")
panel("Workers not connected","clamp_min(max(expected_workers) - sum(rabbitmq_queue_consumers"+qfilter+"), 0)","Below target",width=8,limits=(1,2),note="Difference between the configured worker target and connected consumers. A planned scale-down also increases this number.")
panel("Dead-letter queue","pipeline:dead","Messages",width=8,limits=(1,2),note="Check failed batches if this grows.")
panel("Redeliveries per minute",rate("rabbitmq_global_messages_redelivered_total")+" * 60","Redelivered",width=8,note="Expect a spike after a worker crash.")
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
tile("Failed sources",'sum(source_health == bool 3)',limits=(.5,1),note="Look at the source status below to identify the failure.")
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
row("What changed?")
for title,metric in [("New records stored","source_records_inserted"),
                     ("Duplicate, older or unchanged records skipped","source_records_skipped")]:
    panel(title,metric+s,"{{source}}","short","bargauge",12,
          note="Total from completed single-source batches. Unchanged captures skip processing entirely.")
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
save()

start("ai")
row("How much has the AI helper been used?")
tile("Requests today","ai_daily_calls_used",note="Requests recorded in PostgreSQL today. Zero means no budget has been used.")
tile("Service errors (503)","ai_503_total",limits=(1,3),note="Provider unavailable responses since the claim scheduler started.")
tile("Cache hits","ai_cache_hits_total",note="Answers reused since the claim scheduler started. Zero means no cached answers were served.")
tile("Daily limit used","max(ai_daily_calls_used)/(max(ai_daily_cap) > 0)","percentunit",(.75,.95),note="Calls stop at 100% of budget.")
for item in panels[1:]:
    item["options"].update(colorMode="value",textMode="value",justifyMode="center")
    item["fieldConfig"]["defaults"].update(decimals=0,noValue="No reading")
panel("Requests and cache hits per minute","sum by(status)(rate(ai_calls_total[1m]))*60","{{status}}",width=24,note="Check sustained retries or failures. A flat zero means no activity.")
save()

start("viva")
row("Did scaling improve throughput?")
panel("Batches per minute by replica count",[(str(n)+" worker"+("s" if n>1 else ""),"pipeline:batches_per_minute and (pipeline:workers == "+str(n)+")") for n in (1,4)],"",height=6,note="Compare the two annotated 50-batch windows at equal load.")
panel("Workers online vs expected",[("Online","pipeline:workers"),("Expected",expected)],"",height=6,note="A dip after a crash should recover.")
row("Does the backlog drain after recovery?")
panel("Database reachable · 1 means up",db,"Database",limits=(.99,.5),width=8,height=5,note="Zero during the simulated outage is expected.")
panel("Batches waiting",depth,"Ready",limits=(10,20),width=8,height=5,note="Should fall after the database returns.")
panel("Firing alerts",firing,"Active",limits=(1,2),width=8,height=5,note="Check At a glance if alerts persist.")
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
        "clamp_min((time() - max(source_success_timestamp_seconds > 0 or ingestion_last_success_timestamp_seconds > 0)) / 60, 0.001)" if job=="ingestion" else
        "clamp_min((time() - max(aggregation_last_success_timestamp_seconds > 0)) / 60, 0.001)",
        "Minutes since the last successful "+job+". Yellow after two hours and red at four hours. Gray means no success timestamp is available.",
        [(None,"green"),(120.001,"yellow"),(240,"red")],"suffix: min ago",
        {"0":dict(text="No run yet",color="gray")})
row("Is the data fresh?")
# Priority: failed or delayed, then waiting, then healthy. Ignore disabled sources.
freshness = "(max(source_health) > 1) or (min(source_health >= 0) == 0) or max(source_health >= 0)"
glance_stat("Scheduled sources", f"({freshness}) + 1",
    "Checks each enabled source against its own schedule. Open Ingestion and sources for individual times.",
    [(None,"gray"),(2,"green"),(3,"yellow"),(4,"red")],
    mapping={str(i):dict(text=t,color=c) for i,(t,c) in enumerate([
        ("Off or unavailable","gray"),("Waiting","gray"),("Fresh","green"),("Delayed","yellow"),("Failed","red")])})
for title,query,note in [
    ("Active alerts",firing,"Open the alert list below for details."),
    ("Dead letters","max(pipeline:dead)","Batches waiting for investigation after retries ran out."),
    ("Failed attempts · 15 min","round(sum(increase(batches_failed_total[15m])))","Includes retries, even if the batch later succeeded.")]:
    glance_stat(title,query,note,[(None,"green"),(1,"red")],mapping=neutral)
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

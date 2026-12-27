"""Generate the standalone demo board, using only the demo Prometheus UID."""
import json
from pathlib import Path

ds = dict(type="prometheus",uid="demo-prom")
panels = []
y = 0


def row(title):
    global y
    y = max((p["gridPos"]["y"]+p["gridPos"]["h"] for p in panels),default=0)
    panels.append(dict(type="row",title=title,collapsed=False,panels=[],
                       gridPos=dict(x=0,y=y,h=1,w=24)))
    y += 1


def draw(title,query,x,w,unit="short",steps=None,labels=None,chart=False,legend="",note=""):
    thresholds = [dict(value=None,color="gray"),dict(value=0,color="green")]
    thresholds += [dict(value=k,color=v) for k,v in (steps or [])]
    defaults=dict(unit=unit,min=0,noValue="No reading",color=dict(mode="thresholds"),
                  thresholds=dict(mode="absolute",steps=thresholds),
                  mappings=[dict(type="special",options=dict(match="null+nan",result=dict(text="—",color="gray")))])
    if labels:
        defaults["mappings"].append(dict(type="value",options={str(i):dict(text=t,color=c) for i,(t,c) in labels.items()}))
    options=dict(graphMode="area",colorMode="value",textMode="value_and_name" if legend else "value",
                 justifyMode="center",wideLayout=False,reduceOptions=dict(calcs=["last"],fields="",values=False))
    if chart:
        defaults.update(color=dict(mode="palette-classic"),custom=dict(lineWidth=2,fillOpacity=12,showPoints="never"))
        options=dict(legend=dict(showLegend=True,displayMode="list",placement="bottom"),tooltip=dict(mode="multi"))
    series = query if isinstance(query,list) else [(legend or title,query)]
    panels.append(dict(title=title,type="timeseries" if chart else "stat",datasource=ds,
        description=note or title+" · isolated synthetic workload only.",
        gridPos=dict(x=x,y=y,w=w,h=7 if chart else 5),options=options,
        targets=[dict(refId=chr(65+i),expr=q,legendFormat=name,datasource=ds,
                      instant=bool(legend and not chart),range=not (legend and not chart),format="time_series")
                 for i,(name,q) in enumerate(series)],fieldConfig=dict(defaults=defaults,overrides=[])))


row("01   System health")
workers='sum(up{job="workers"}) or vector(0)'
broker='max(up{job="queues"}) or vector(0)'
db='max(pipeline_state_up) or vector(0)'
gen='(max(demo_running) * max(up{job="generator"})) or vector(0)'
binary={0:("DOWN","red"),1:("UP","green")}
health=" * ".join(f"(({q}) > bool 0)" for q in [workers,broker,db,gen,'max(up{job="api"}) or vector(0)','max(up{job="enricher"}) or vector(0)'])
draw("Pipeline",health,0,5,labels=binary)
draw("Active workers",workers,5,5,labels={0:("0","red")})
draw("RabbitMQ",broker,10,4,labels=binary)
draw("PostgreSQL",db,14,5,labels=binary)
draw("Generator",gen,19,5,labels=binary,note="Down when stopped, backing off or at the configured workload limit.")
row("02   Live activity")
queue='{job="queues",queue="synthetic.batches"}'
waiting="sum(rabbitmq_queue_messages_ready"+queue+")"
processing="sum(rabbitmq_queue_messages_unacked"+queue+")"
dead='sum(rabbitmq_queue_messages_ready{job="queues",queue="synthetic.batches.dead"})'
warn=[(1,"red")]
for i,(name,q,steps) in enumerate([
    ("Generated","max(demo_generated_total)",None),("Waiting",waiting,[(5,"yellow"),(30,"red")]),
    ("Processing",processing,None),("Processed",'sum(pipeline_batches{status="done"})',None),
    ("Failed",'sum(pipeline_batches{status="failed"})',warn),("Dead letters",dead,warn)]):
    draw(name,q,4*i,4,steps=steps)

row("03   Performance")
def speed(metric):
    return f"sum(rate({metric}[1m])) * 60"


rows=speed("rows_written_total")
batches=speed("batches_processed_total")
generated=speed("demo_generated_total")
duration="sum(rate(batch_processing_seconds_sum[1m])) / (sum(rate(batch_processing_seconds_count[1m])) > 0)"
util="clamp_max(avg(rate(batch_processing_seconds_sum[1m])), 1)"
for i,(title,q,unit) in enumerate([
    ("Records / min",rows,"short"),("Batches / min",batches,"short"),("Mean time · 1 min",duration,"s"),
    ("Worker utilization",util,"percentunit"),("Stored records","max(demo_records_stored)","short"),
    ("Next batch","clamp_min(max(demo_next_timestamp_seconds) - time(),0) and (max(demo_running) == 1)","s")]):
    draw(title,q,i*4,4,unit,steps=[(.8,"yellow"),(.98,"red")] if i==3 else None)

row("04   Fault tolerance")
# One Grafana request, three separately labelled readings. Never invent a zero.
draw("RabbitMQ delivery status", [
    ("Waiting", waiting),
    ("With workers", processing),
    ("Delivered again", "sum(rabbitmq_queue_messages_redelivered_total"+queue+")"),
], 0, 24, "short", note=(
    "Waiting = ready in RabbitMQ. With workers = delivered but not acknowledged. "
    "Watch the third number before and after a crash: it goes up when RabbitMQ "
    "delivers an unfinished message again, including retries. It resets on broker "
    "restart or queue recreation."))
delivery = panels[-1]
delivery["options"].update(textMode="value_and_name", orientation="vertical",
                           text=dict(titleSize=20, valueSize=64), graphMode="none")
delivery["options"]["reduceOptions"]["calcs"] = ["lastNotNull"]
delivery["fieldConfig"]["defaults"].update(decimals=0)
delivery["fieldConfig"]["overrides"] = [
    dict(matcher=dict(id="byFrameRefID", options=ref),
         properties=[dict(id="color", value=dict(mode="fixed", fixedColor=color))])
    for ref,color in [("B","blue"),("C","yellow")]
]

row("05   Last five minutes")
for i,(title,q,unit) in enumerate([
    ("Batches per minute",[("Generated",generated),("Processed",batches)],"short"),
    ("Waiting batches",waiting,"short"),("Records written per minute",rows,"short"),
    ("Mean processing time",duration,"s"),
    ("Worker CPU · share of one core","max by(worker) (rate(demo_cpu_seconds[1m]))","percentunit"),
    ("Worker RAM","max by(worker) (demo_memory_bytes)","bytes")]):
    if i and i%2==0:
        y+=7
    draw(title,q,i%2*12,12,unit,chart=True,legend="{{worker}}" if i>=4 else "")

row("06   Worker health")
# Include recently scaled-up replicas even after they stop, as well as configured slots.
roster="max by(worker) (worker_expected) or max by(worker) (present_over_time(worker_info[6h]))"
offline=f"(({roster}) * -1)"
for i,(name,q,unit) in enumerate([
    ("Availability","max by(worker) (worker_busy)","short"),
    ("Batches since start","max by(worker) (batches_processed_total)","short"),
    ("Records / min","sum by(worker) (rate(rows_written_total[1m])) * 60","short"),
    ("Failed attempts","max by(worker) (batches_failed_total)","short"),
    ("Last success","time() - (max by(worker) (worker_last_success_timestamp_seconds) > 0)","s")]):
    if i in (1,3):
        y+=5
    labels={-1:("OFFLINE","red"),0:("Ready","green"),1:("Busy","blue")} if not i else {-1:("—","gray")}
    draw(name,f"({q}) or {offline}",0 if not i else (i-1)%2*12,24 if not i else 12,unit,
         labels=labels,legend="{{worker}}",steps=warn if i==3 else None)
for n,panel in enumerate(panels,1):
    # Keep existing chart links stable after merging the three delivery panels.
    panel["id"]=n if n <= 22 else n+2
board=dict(title="Capability Atlas — Live Demo",uid="atlas-live-demo",schemaVersion=39,
           time={"from":"now-5m","to":"now"},refresh="5s",editable=False,panels=panels)
Path(__file__).with_name("boards").joinpath("live.json").write_text(json.dumps(board,indent=2,ensure_ascii=False)+"\n")

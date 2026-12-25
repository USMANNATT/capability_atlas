"""In the isolated demo only, point real helper requests at our local stub."""
import sys
sys.path.insert(0,"/app")
from atlas.aggregation import helpers, claims
helpers.AI.update(url="http://stub:9000/",interval=0.01,backoff=0.01,daily_cap=500)
helpers.metrics.cap.set(500)
claims.SCHEDULE.update(poll_seconds=3,refresh_seconds=30)
claims.schedule()

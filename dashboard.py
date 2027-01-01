import os, json, hmac, base64
import boto3
from boto3.dynamodb.conditions import Key

db = boto3.resource("dynamodb")
monitors = db.Table("cw-monitors")
results = db.Table("cw-check-results")

PAGE = """<!doctype html>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>CloudWatchdog</title>
<style>
*{box-sizing:border-box}
body{margin:0;font-family:Inter,system-ui,sans-serif;background:#0b1120;color:#e2e8f0}
main{max-width:920px;margin:auto;padding:32px 16px}
h1{margin:0;font-size:28px}.sub,small{color:#94a3b8}
.banner{margin:24px 0;padding:16px;border-radius:12px;font-weight:600;background:#1e293b}
.banner.ok{background:#064e3b}.banner.bad{background:#7f1d1d}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px}
.card{background:#131c31;border:1px solid #24304a;border-radius:12px;padding:18px}
.stats b{display:block;font-size:28px;margin-top:6px}
.site{margin-top:12px}
.row{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
.name{font-weight:600;word-break:break-all}
.badge{padding:4px 12px;border-radius:99px;font-size:12px;font-weight:700;background:#334155}
.badge.UP{background:#10b981;color:#022c22}.badge.DOWN{background:#ef4444;color:#fff}
.bars{display:flex;gap:3px;height:28px;margin:14px 0 8px}
.bars i{flex:1;max-width:14px;border-radius:3px;background:#10b981}
.bars i.DOWN{background:#ef4444}
input{background:#0b1120;color:#e2e8f0;border:1px solid #334155;border-radius:8px;padding:10px;margin:4px}
button{background:#6366f1;color:#fff;border:0;border-radius:8px;padding:10px 16px;cursor:pointer}
button.remove{background:transparent;color:#94a3b8;border:1px solid #334155;padding:6px 12px}
details{margin-top:24px}summary{cursor:pointer;font-weight:600}
</style>
<main>
<h1>&#128054; CloudWatchdog</h1>
<div class="sub">Serverless uptime monitoring on AWS</div>
<div id="banner" class="banner">Loading...</div>
<div class="stats">
 <div class="card">Websites<b id="total">-</b></div>
 <div class="card">Average uptime<b id="avg">-</b></div>
 <div class="card">Average response<b id="speed">-</b></div>
</div>
<div id="sites"></div>
<details class="card"><summary>Admin</summary><p>
 <input id="pw" type="password" placeholder="Admin password">
 <input id="url" placeholder="https://...">
 <input id="kw" placeholder="Keyword on the page">
 <button id="add">Add website</button></p><p id="msg"></p>
</details>
<p><small id="updated"></small></p>
</main>
<script>
const $ = id => document.getElementById(id);
function el(tag, cls, text){
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
const average = a => a.length ? a.reduce((x, y) => x + y, 0) / a.length : null;
async function load(){
  const data = await (await fetch('?data=1')).json();
  const down = data.filter(s => s.state === 'DOWN').length;
  const known = data.filter(s => s.uptime !== null);
  $('banner').textContent = down ? down + ' website(s) down' : 'All monitored websites are operational';
  if (!known.length) $('banner').textContent = 'Waiting for the first results';
  $('banner').className = 'banner ' + (down ? 'bad' : known.length ? 'ok' : '');
  $('total').textContent = data.length;
  $('avg').textContent = known.length ? average(known.map(s => s.uptime)).toFixed(2) + '%' : '-';
  $('speed').textContent = known.length ? Math.round(average(known.map(s => s.ms))) + ' ms' : '-';
  $('sites').replaceChildren();
  for (const s of data){
    const card = el('div', 'card site'), top = el('div', 'row');
    const bars = el('div', 'bars'), bottom = el('div', 'row');
    top.append(el('span', 'name', s.url), el('span', 'badge ' + s.state, s.state));
    for (const h of s.history){
      const bar = el('i', h.state);
      bar.title = h.state + ' at ' + new Date(h.time).toLocaleString();
      bars.append(bar);
    }
    const info = s.uptime === null ? 'No checks yet'
      : s.uptime.toFixed(2) + '% uptime (recent checks) | ' + s.ms + ' ms';
    const remove = el('button', 'remove', 'Remove');
    remove.onclick = () => { if (confirm('Remove ' + s.url + '?')) send('delete', s.url); };
    bottom.append(el('small', '', info), remove);
    card.append(top, bars, bottom);
    $('sites').append(card);
  }
  $('updated').textContent = 'Last refreshed ' + new Date().toLocaleTimeString();
}
async function send(action, site){
  const r = await fetch('', {method: 'POST',
    headers: {'x-password': $('pw').value},
    body: JSON.stringify({action, url: site, keyword: $('kw').value})});
  const message = (await r.json()).message;
  $('msg').textContent = message;
  if (!r.ok) alert(message);
  load();
}
$('add').onclick = () => send('add', $('url').value);
load(); setInterval(load, 60000);
</script>"""

def reply(body, code=200, kind="application/json"):
    if kind == "application/json":
        body = json.dumps(body)
    return {"statusCode": code,
            "headers": {"Content-Type": kind + "; charset=utf-8"}, "body": body}

def status():
    out = []
    for m in monitors.scan()["Items"]:
        items = results.query(
            KeyConditionExpression=Key("url").eq(m["url"]),
            ScanIndexForward=False, Limit=288)["Items"]
        site = {"url": m["url"], "state": "Waiting", "uptime": None,
                "ms": None, "history": []}
        if items:
            site["state"] = items[0].get("confirmed", items[0]["state"])
            site["uptime"] = 100 * sum(i["state"] == "UP" for i in items) / len(items)
            site["ms"] = int(items[0]["response_ms"])
            site["history"] = [{"state": i["state"], "time": i["checked_at"]}
                               for i in reversed(items[:40])]
        out.append(site)
    return out

def lambda_handler(event, context):
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")

    if method == "GET":
        if "data" in (event.get("queryStringParameters") or {}):
            return reply(status())
        return reply(PAGE, kind="text/html")

    given = event.get("headers", {}).get("x-password", "")
    secret = os.environ.get("ADMIN_PASSWORD", "")
    if not secret or not hmac.compare_digest(given.encode(), secret.encode()):
        return reply({"message": "Wrong password"}, 401)

    body = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode()
    data = json.loads(body)
    url = data.get("url", "").strip()

    if data.get("action") == "delete":
        monitors.delete_item(Key={"url": url})
        return reply({"message": "Removed"})
    if not url.startswith(("http://", "https://")):
        return reply({"message": "URL must start with http:// or https://"}, 400)
    monitors.put_item(Item={"url": url, "keyword": data.get("keyword", "").strip()})
    return reply({"message": "Added. First result comes within 5 minutes."})
          # ---------- EC2 server health ----------
from datetime import datetime, timedelta, timezone

cloudwatch = boto3.client("cloudwatch")

def latest(namespace, metric):
    now = datetime.now(timezone.utc)
    points = cloudwatch.get_metric_statistics(
        Namespace=namespace, MetricName=metric,
        Dimensions=[{"Name": "InstanceId", "Value": os.environ["INSTANCE_ID"]}],
        StartTime=now - timedelta(minutes=20), EndTime=now,
        Period=300, Statistics=["Average"])["Datapoints"]
    if not points:
        return None
    return round(max(points, key=lambda p: p["Timestamp"])["Average"], 1)

PAGE = PAGE.replace('<div id="sites"></div>', """<h3>Test server health</h3>
<div class="stats">
 <div class="card">CPU<b id="cpu">-</b></div>
 <div class="card">Memory<b id="mem">-</b></div>
 <div class="card">Disk<b id="disk">-</b></div>
</div>
<div id="sites"></div>""") + """
<script>
async function loadServer(){
  const s = await (await fetch('?server=1')).json();
  for (const k of ['cpu','mem','disk'])
    $(k).textContent = s[k] === null ? 'No data' : s[k] + '%';
}
loadServer(); setInterval(loadServer, 60000);
</script>"""

page_handler = lambda_handler

def lambda_handler(event, context):
    if "server" in (event.get("queryStringParameters") or {}):
        return reply({"cpu": latest("AWS/EC2", "CPUUtilization"),
                      "mem": latest("CWAgent", "mem_used_percent"),
                      "disk": latest("CWAgent", "disk_used_percent")})
    return page_handler(event, context)

          # ---------- incident history ----------
incidents_table = db.Table("cw-incidents")

def incident_list():
    out = []
    for m in monitors.scan()["Items"]:
        for i in incidents_table.query(
                KeyConditionExpression=Key("url").eq(m["url"]),
                ScanIndexForward=False, Limit=5)["Items"]:
            seconds = i.get("duration_seconds")
            out.append({"url": i["url"], "start": i["started_at"],
                        "type": i.get("failure_type", "-"),
                        "cause": i.get("cause", "-"),
                        "seconds": None if seconds is None else int(seconds)})
    return sorted(out, key=lambda i: i["start"], reverse=True)[:10]

PAGE = PAGE.replace('<details class="card">',
                    '<div id="incidents"></div><details class="card">') + """
<script>
async function loadIncidents(){
  const list = await (await fetch('?incidents=1')).json();
  $('incidents').replaceChildren(el('h3', '', 'Recent incidents'));
  if (!list.length) $('incidents').append(el('p', 'sub', 'No incidents recorded'));
  for (const i of list){
    const card = el('div', 'card site');
    const lasted = i.seconds === null ? 'Ongoing'
      : 'Lasted ' + Math.floor(i.seconds / 60) + ' min ' + i.seconds % 60 + ' sec';
    card.append(el('div', 'name', i.url),
      el('div', '', i.type + ' | ' + lasted),
      el('small', '', new Date(i.start).toLocaleString() + ' | Likely cause: ' + i.cause));
    $('incidents').append(card);
  }
}
loadIncidents(); setInterval(loadIncidents, 60000);
</script>"""

previous_handler = lambda_handler

def lambda_handler(event, context):
    if "incidents" in (event.get("queryStringParameters") or {}):
        return reply(incident_list())
    return previous_handler(event, context)

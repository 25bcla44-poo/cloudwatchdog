import json
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone
import boto3
from boto3.dynamodb.conditions import Key

table = boto3.resource("dynamodb").Table("cw-check-results")
sns = boto3.client("sns")
TOPIC_ARN = "arn:aws:sns:ap-south-1:YOUR_ACCOUNT_ID:cw-alerts"

def lambda_handler(event, context):
    if "Records" in event:                # messages from the queue
        return [check(json.loads(r["body"])) for r in event["Records"]]
    return check(event)                   # manual test or old schedule

def check(monitor):
    url = monitor["url"]
    expected = int(monitor.get("expected_status", 200))
    keyword = monitor.get("keyword")

    status, body, error = None, "", None
    start = time.time()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "CloudWatchdog/1.0 (+https://github.com/25bcla44-poo/cloudwatchdog)"})
        with urllib.request.urlopen(req, timeout=10) as response:
            status = response.status
            body = response.read(100_000).decode("utf-8", "ignore")
    except urllib.error.HTTPError as e:
        status = e.code
    except Exception as e:
        error = str(e)

    is_up = status == expected and (not keyword or keyword in body)
    result = {
        "url": url,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "state": "UP" if is_up else "DOWN",
        "status": status,
        "response_ms": round((time.time() - start) * 1000),
        "error": error,
    }

    items = table.query(
        KeyConditionExpression=Key("url").eq(url),
        ScanIndexForward=False,
        Limit=1,
    )["Items"]
    last = items[0] if items else {}
    old = last.get("confirmed", "UP")

    if is_up:
        result["confirmed"] = "UP"
    elif last.get("state") == "DOWN":
        result["confirmed"] = "DOWN"
    else:
        result["confirmed"] = old

    table.put_item(Item=result)

    if result["confirmed"] != old:
        sns.publish(
            TopicArn=TOPIC_ARN,
            Subject=f"CloudWatchdog: site is {result['confirmed']}",
            Message=f"URL: {url}\nStatus: {status}\nError: {error}\n"
                    f"Time (UTC): {result['checked_at']}",
        )
    return result

        # ---------- likely cause for the test server ----------
import os
from datetime import timedelta

cloudwatch = boto3.client("cloudwatch")
send_email = sns.publish

def latest(namespace, metric):
    now = datetime.now(timezone.utc)
    points = cloudwatch.get_metric_statistics(
        Namespace=namespace, MetricName=metric,
        Dimensions=[{"Name": "InstanceId", "Value": os.environ["INSTANCE_ID"]}],
        StartTime=now - timedelta(minutes=20), EndTime=now,
        Period=300, Statistics=["Average"])["Datapoints"]
    if not points:
        return 0
    return max(points, key=lambda p: p["Timestamp"])["Average"]

def likely_cause(message):
    try:
        if latest("CWAgent", "mem_used_percent") > 90:
            return "Memory almost full"
        if latest("CWAgent", "disk_used_percent") > 90:
            return "Disk almost full"
        if latest("AWS/EC2", "CPUUtilization") > 90:
            return "CPU overload"
    except Exception as e:
        print("Could not read server metrics:", e)
    if "Connection refused" in message:
        return "Web service is not running"
    if "timed out" in message:
        return "Server unreachable (stopped or network problem)"
    return "Unknown"

def publish_with_cause(**email):
    server = os.environ.get("SERVER_URL", "")
    if "DOWN" in email["Subject"] and f"URL: {server}\n" in email["Message"]:
        email["Message"] += "\nLikely cause: " + likely_cause(email["Message"])
    return send_email(**email)

sns.publish = publish_with_cause

       # ---------- incident history ----------
incidents = boto3.resource("dynamodb").Table("cw-incidents")
real_send = send_email

def failure_type(status, error):
    if status != "None":
        if status.startswith("5"):
            return "Server error (5xx)"
        if status.startswith("4"):
            return "Client error (4xx)"
        return "Keyword missing" if status == "200" else "Unexpected status"
    if "timed out" in error:
        return "Timeout"
    if "Name or service not known" in error:
        return "DNS failure"
    if "SSL" in error or "CERTIFICATE" in error:
        return "SSL failure"
    if "Connection refused" in error:
        return "Connection refused"
    return "Connection error"

def newest(db_table, url, count):
    return db_table.query(KeyConditionExpression=Key("url").eq(url),
                          ScanIndexForward=False, Limit=count)["Items"]

def save_incident(subject, message):
    info = dict(line.split(": ", 1) for line in message.split("\n") if ": " in line)
    url, now = info["URL"], info["Time (UTC)"]
    if subject.endswith("DOWN"):
        checks = newest(table, url, 2)          # the two failed checks
        incidents.put_item(Item={
            "url": url,
            "started_at": checks[-1]["checked_at"],
            "failure_type": failure_type(info["Status"], info["Error"]),
            "cause": info.get("Likely cause", "Not analysed"),
        })
    else:
        last = newest(incidents, url, 1)
        if last and "ended_at" not in last[0]:
            started = datetime.fromisoformat(last[0]["started_at"])
            seconds = (datetime.fromisoformat(now) - started).total_seconds()
            incidents.update_item(
                Key={"url": url, "started_at": last[0]["started_at"]},
                UpdateExpression="SET ended_at = :e, duration_seconds = :d",
                ExpressionAttributeValues={":e": now, ":d": int(seconds)})

def record_and_send(**email):
    try:
        save_incident(email["Subject"], email["Message"])
    except Exception as e:
        print("Could not save incident:", e)
    return real_send(**email)

send_email = record_and_send

  # ---------- safe auto-restart ----------
ssm = boto3.client("ssm")
original_check = check
MAX_RESTARTS = 3
COOLDOWN_MINUTES = 9

def heal(result):
    url = result["url"]
    if url != os.environ.get("SERVER_URL") or result["confirmed"] != "DOWN":
        return
    if "Connection refused" not in str(result["error"]):
        return                              # a restart only helps a stopped service
    found = incidents.query(KeyConditionExpression=Key("url").eq(url),
                            ScanIndexForward=False, Limit=1,
                            ConsistentRead=True)["Items"]
    if not found or "ended_at" in found[0]:
        return
    incident = found[0]
    key = {"url": url, "started_at": incident["started_at"]}
    attempts = int(incident.get("restart_attempts", 0))
    now = datetime.now(timezone.utc)
    last = incident.get("last_restart_at")
    if last and now - datetime.fromisoformat(last) < timedelta(minutes=COOLDOWN_MINUTES):
        return                              # give the last restart time to work

    if attempts >= MAX_RESTARTS:
        if "escalated" not in incident:
            real_send(TopicArn=TOPIC_ARN,
                      Subject="CloudWatchdog: manual action needed",
                      Message=f"URL: {url}\nStill down after {attempts} restart attempts.")
            incidents.update_item(Key=key, UpdateExpression="SET escalated = :y",
                                  ExpressionAttributeValues={":y": True})
        return

    # record the attempt first; the condition stops two copies both restarting
    incidents.update_item(
        Key=key,
        UpdateExpression="SET restart_attempts = :new, last_restart_at = :now",
        ConditionExpression="attribute_not_exists(restart_attempts) OR restart_attempts = :old",
        ExpressionAttributeValues={":new": attempts + 1, ":old": attempts,
                                   ":now": now.isoformat()})
    ssm.send_command(InstanceIds=[os.environ["INSTANCE_ID"]],
                     DocumentName="AWS-RunShellScript",
                     Parameters={"commands": ["systemctl restart nginx"]})
    print(f"Restart attempt {attempts + 1} sent for {url}")

def check(monitor):
    result = original_check(monitor)
    try:
        heal(result)
    except Exception as e:
        print("Auto-restart failed:", e)
    return result

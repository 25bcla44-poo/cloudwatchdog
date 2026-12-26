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
        with urllib.request.urlopen(url, timeout=10) as response:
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

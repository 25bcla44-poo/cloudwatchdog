import json
import boto3

table = boto3.resource("dynamodb").Table("cw-monitors")
sqs = boto3.client("sqs")
QUEUE_URL = "https://sqs.ap-south-1.amazonaws.com/YOUR_ACCOUNT_ID/cw-checks"

def lambda_handler(event, context):
    monitors = []
    page = table.scan()
    monitors.extend(page["Items"])
    while "LastEvaluatedKey" in page:     # read any remaining pages
        page = table.scan(ExclusiveStartKey=page["LastEvaluatedKey"])
        monitors.extend(page["Items"])

    for monitor in monitors:              # one message per website
        sqs.send_message(
            QueueUrl=QUEUE_URL,
            MessageBody=json.dumps(monitor, default=int),
        )
    return {"sent": len(monitors)}

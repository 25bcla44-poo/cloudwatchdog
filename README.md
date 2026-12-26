
# CloudWatchdog

Serverless website uptime monitor on AWS.

## Flow
EventBridge Scheduler -> Dispatcher Lambda -> SQS -> Health Check Lambda
-> DynamoDB (history) and SNS (email alerts)

## Features
- Checks every website in a table every 5 minutes
- Keyword check, so a wrong page with status 200 counts as DOWN
- Confirms 2 failures in a row before alerting
- Emails on failure and recovery

## Planned
- Two-region confirmation
- Dashboard with uptime %
- Smaller IAM permissions

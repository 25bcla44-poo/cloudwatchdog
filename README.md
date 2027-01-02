# CloudWatchdog

A serverless uptime monitoring, incident management and self-healing platform on AWS.

It checks websites every 5 minutes, sends an email when one goes down, records each incident, and can restart a stopped web service on my EC2 test server.

## Dashboard

![CloudWatchdog dashboard](dashboard.png)


## Architecture

```mermaid
flowchart LR
    S[EventBridge Scheduler<br/>every 5 min] --> D[cw-dispatcher<br/>Lambda]
    M[(cw-monitors)] --> D
    D --> Q[SQS<br/>cw-checks]
    Q --> H[cw-health-check<br/>Lambda]
    H -->|GET request| W[Websites]
    H --> R[(cw-check-results<br/>cw-incidents)]
    H --> N[SNS email alerts]
    H -->|SSM restart| E[EC2 server<br/>nginx]
    E -->|CPU, memory, disk| C[CloudWatch]
    C --> H
    C --> B[cw-dashboard<br/>Lambda URL]
    R --> B
    B <--> M
```

## Features

- **Health checks:** status code, keyword and response time
- **Fewer false alarms:** a site is DOWN only after 2 failed checks in a row
- **Email alerts:** sent only when the state changes (DOWN or recovered)
- **Likely cause:** simple rules using the error and server CPU, memory and disk
- **Incident history:** failure type, cause, duration and restart attempts
- **Safe auto-restart:** restarts nginx only when the connection is refused, at most 3 times with a cooldown, then asks for manual action
- **Dashboard:** current status, check history, server health, recent incidents, and password-protected add/remove of monitors

## Tech stack

Python, AWS Lambda, EventBridge Scheduler, SQS, DynamoDB, SNS, EC2, CloudWatch, Systems Manager

## Test results

I stopped nginx on the test server to create real failures.

| Test | Result |
|---|---|
| Time from stopping nginx to alert email | 8 min 36 s |
| Auto-restart | Restart sent right after the DOWN alert; site was UP at the next check, 5 minutes later |
| Incident duration with auto-restart | 10 min |

## Design decisions

- **SQS between dispatcher and checker:** each website is checked independently, so one slow site does not delay the others.
- **2-failure confirmation:** trades slower detection for fewer false alerts.
- **Conditional write before restart:** stops two Lambda copies from restarting the server at the same time.

## Setup

| DynamoDB table | Partition key | Sort key |
|---|---|---|
| cw-monitors | url | |
| cw-check-results | url | checked_at |
| cw-incidents | url | started_at |

- Replace `YOUR_ACCOUNT_ID` in `dispatcher.py` and `health_check.py`.
- Health check environment variables: `INSTANCE_ID`, `SERVER_URL`
- Dashboard environment variables: `INSTANCE_ID`, `ADMIN_PASSWORD`

## Limitations

- Runs in a single region (ap-south-1)
- 5-minute check interval
- Only the "web service not running" cause has been tested on the server
- The 3-attempt limit and escalation were tested with local stubs, not on AWS
- Lambda functions use a broad IAM role
- The dashboard status page is publicly readable
- No automated tests or infrastructure-as-code yet

## Next improvements

- Dead-letter queue
- Smaller IAM permissions
- Unit tests
- AWS SAM template

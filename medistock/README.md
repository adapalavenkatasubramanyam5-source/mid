# MediStock

MediStock is a Flask inventory dashboard for tracking medicine batches, stock thresholds, expiry dates, and stock movements. It runs locally with SQLite demo data and can use DynamoDB and SNS when deployed to AWS. This is a project scaffold/demo; validate it with your facility’s security, privacy, and operational requirements before storing real healthcare inventory data.

## Run locally

Requires Python 3.10 or later.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:FLASK_SECRET_KEY = 'replace-with-a-long-random-value'
python app.py
```

Open `http://127.0.0.1:5000`. The first visit creates a local database and sample inventory. Demo sign-in:

- Email: `admin@medistock.local`
- Password: `ChangeMe123!`

The demo admin credentials are for local demonstration only. Change or remove them before any shared deployment. Use a unique secret key in each environment.

## Features

- Dashboard with inventory health, stock movement, expiry and low-stock alerts.
- Search, sort, filter, pagination, and CSV export.
- Create and edit medicine records; admin-only deletion.
- Record stock received, dispensed, or adjusted, with reasons for adjustments.
- Password-hashed login, session settings, CSRF checks, and role-based delete access.
- Responsive sidebar dashboard with keyboard-accessible dialogs and JavaScript interactions.
- Optional DynamoDB persistence and SNS notification on a transition into low stock.

## AWS setup

### DynamoDB

Create one DynamoDB table with partition key `pk` (String) and sort key `sk` (String). Set `DYNAMODB_TABLE` to its name and `AWS_REGION` to its region. The app uses records like:

| Entity | `pk` | `sk` |
| --- | --- | --- |
| Medicine | `MED#<uuid>` | `DETAIL` |
| User | `USER#<email>` | `PROFILE` |
| Stock movement | `MOVE#<uuid>` | `DETAIL` |

The current scaffold reads dashboard data with table scans, which is suitable only for a small demonstration. For larger inventories, add purpose-built indexes and query by facility and date. In DynamoDB mode, create the first admin account through the table before sign-in: item keys `pk=USER#admin@example.org`, `sk=PROFILE`, plus `entity=user`, `email`, `name`, `password` (Werkzeug password hash), and `role=admin`. Do not store a plaintext password.

Attach an EC2 instance profile role. Example policy (replace table ARN and region; SNS permission can be omitted when alerts are disabled):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {"Effect":"Allow","Action":["dynamodb:GetItem","dynamodb:PutItem","dynamodb:DeleteItem","dynamodb:Scan"],"Resource":"arn:aws:dynamodb:ap-south-1:ACCOUNT_ID:table/MediStock"},
    {"Effect":"Allow","Action":["sns:Publish"],"Resource":"arn:aws:sns:ap-south-1:ACCOUNT_ID:MediStockLowStock"}
  ]
}
```

The role supplies credentials automatically; do not put AWS access keys in `.env`, source code, or the browser.

### SNS email alerts

Create an SNS Standard topic, add and confirm an email subscription, then set `SNS_TOPIC_ARN`. The app sends one email when a stock action moves a medicine from above its threshold to at/below it. It does not send repeated messages while the medicine remains low. Check the SNS topic's delivery configuration and subscription confirmation before expecting email.

### EC2 deployment

1. Launch a supported Linux EC2 instance and attach the IAM instance profile.
2. Install Python and clone/copy this project.
3. Install dependencies with `pip install -r requirements.txt`.
4. Set `FLASK_SECRET_KEY`, `FLASK_ENV=production`, `DYNAMODB_TABLE`, `AWS_REGION`, `SNS_TOPIC_ARN`, and optionally `EXPIRY_WARNING_DAYS` in the server environment.
5. Start with `gunicorn --bind 0.0.0.0:8000 app:app`; put a TLS-enabled reverse proxy in front and allow only required network traffic.
6. Create the admin user in DynamoDB before first sign-in. Use HTTPS and restrict access to authorized staff.

## Notes and limitations

- SQLite is the local demo mode. AWS mode is selected when `DYNAMODB_TABLE` is set.
- Supplier display is derived from supplier names on medicine records; dedicated supplier editing is not included yet.
- In-app alerts are computed from current stock/expiry data. The reviewed marker is stored in this browser only.
- Chart.js and the font are loaded from CDNs. For offline/private deployments, vendor those assets locally.
- Implement backup/restore, audit retention, stronger account provisioning, rate limiting, and production monitoring before operational use.

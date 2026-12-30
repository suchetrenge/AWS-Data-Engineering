# Dev billing context API

## 1. Create the Lambda role and function

1. Create `pl-dev-context-role` in IAM with Lambda service trust. Grant
   `dynamodb:BatchGetItem` on `pl-dev-rates` and `pl-dev-contracts` in dev.
   Grant standard log group, stream, and event permissions scoped to
   `/aws/lambda/pl-dev-context`. Execution permissions do not include table writes.
2. Package the [context function](../../src/pageledger/context_api/handler.py):

```bash
context_zip=$(mktemp -d)/pageledger-context.zip
(cd src && zip -r "$context_zip" pageledger -x '*/__pycache__/*' '*.pyc')
printf '%s\n' "$context_zip"
```

3. Create Lambda `pl-dev-context` in **ap-south-1**, using Python 3.12,
   x86_64, the existing role, 256 MB, and a 30-second timeout. Set reserved
   concurrency to 4 where quota allows.
4. Upload the ZIP and set the handler to
   `pageledger.context_api.handler.lambda_handler`. Set `PL_ENV=dev`,
   `PL_CONTRACTS_TABLE=pl-dev-contracts`, and `PL_RATES_TABLE=pl-dev-rates`.

Test in the Lambda console with this proxy-shaped event:

```json
{"body":"{\"keys\":[{\"tenant_id\":\"meridian-legal\",\"contract_version\":\"v1\"}]}"}
```

Expect status 200 and a `results` array inside the response body with rate
`document-v1`, INR, and a decimal string for the per-page price. Missing keys
return an error per key. Unavailable reads return 503.

## 2. Deploy the IAM route

1. In **API Gateway → Create API**, select **REST API** and **Regional**.
   Name it `pl-dev-api`.
2. Under the root resource create `billing-context`, then its child `batch`.
3. Create a **POST** method on `/billing-context/batch`. Use **Lambda proxy
   integration** with `pl-dev-context` and grant API Gateway permission to
   invoke that Lambda when prompted.
4. Set **Method request → Authorization** to **AWS_IAM**. Leave API keys
   disabled and deploy to a new stage named `v1`.
5. In stage settings set throttling to 20 requests per second and burst 40.
   Record the URL locally as
   `https://API_ID.execute-api.ap-south-1.amazonaws.com/v1/billing-context/batch`.
6. Grant `execute-api:Invoke` on
   `arn:aws:execute-api:ap-south-1:ACCOUNT_ID:API_ID/v1/POST/billing-context/batch`
   to the local Glue profile identity and, if using managed Glue, the Glue role.

## 3. Verify the signed endpoint

Use the same code that the job uses to sign requests. Set the endpoint and profile
in your terminal with their dev values before running the check.

```bash
export AWS_PROFILE=YOUR_DEV_PROFILE
export PL_CONTEXT_URL=https://API_ID.execute-api.ap-south-1.amazonaws.com/v1/billing-context/batch
uv run python - <<'PY'
import os

import boto3

from pageledger.pricing import lookup

rows = lookup(boto3.Session(), "ap-south-1", os.environ["PL_CONTEXT_URL"],
              [("meridian-legal", "v1")])
assert rows[("meridian-legal", "v1")]["rate_id"] == "document-v1"
print("Signed billing context lookup passed")
PY
```

If a request returns 403, verify the stage deployment, method authorization,
endpoint, and the invoking identity's policy.

Next: [Redshift Serverless warehouse](10-dev-redshift.md).

# Local preparation — Glue 5.0 Docker runtime

Previous: [Dev S3 bucket](02-dev-s3.md) · Next: [Kinesis connectivity test](04-kinesis-connectivity.md)

## Outcome and prerequisites

Start the existing Glue Compose service and check libraries, credentials and
S3 access. Kinesis can be created afterward. Use a Bash/WSL terminal, Docker
with Compose v2.24 or later, AWS CLI v2, Python 3 on the host, and the authorized
`pl-dev-local` profile from [the IAM guide](01-dev-iam.md).

Allow roughly 8 GB RAM for local Spark and 15–20 GB free disk for Docker
layers. The repository pins `public.ecr.aws/glue/aws-glue-libs:5.0.10`, from
the Glue 5.0 line with Spark 3.5.4 and Python 3.11. Keep Glue/PySpark inside
the container; use the host Python environment for application code and tests.
[AWS Glue 5.0 Docker walkthrough](https://aws.amazon.com/blogs/big-data/develop-and-test-aws-glue-5-0-jobs-locally-using-a-docker-container/).

## 1. Enable Docker Desktop integration with WSL

On Windows:

1. Start Docker Desktop.
2. Open **Settings → General** and enable **Use the WSL 2 based engine**.
3. Open **Settings → Resources → WSL Integration**.
4. Enable the distribution where the repository is used.
5. Apply changes and restart if prompted.
6. Open that distribution's terminal and run:

```bash
docker version
docker compose version
docker info
```

`docker version` must show a reachable server. The repository uses
`env_file.required`, requiring Compose v2.24+. On Linux, use a running Docker
Engine with Compose meeting that minimum.

## 2. Configure host AWS authentication

Check AWS CLI v2:

```bash
aws --version
```

Use the [official installation guide](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html)
if missing. If the account uses IAM Identity Center, configure the profile
in the same WSL/Linux environment where Compose will run:

```bash
aws configure --profile pl-dev-local

aws --profile pl-dev-local sts get-caller-identity
```
OR 
```bash
aws configure sso --profile pl-dev-local
aws sso login --profile pl-dev-local
aws sts get-caller-identity --profile pl-dev-local
```

Select the authorized dev account and permission set; set default Region to
`ap-south-1` and output to `json`. Enter SSO details interactively and keep them
out of repository docs. Confirm the returned identity is in the dev account.

An existing approved named profile may be used instead; substitute its name
below. Compose mounts the current Linux user's `~/.aws` to
`/home/hadoop/.aws`. A profile configured only in the Windows user directory
will not appear in this mount automatically.

## 3. Prepare the local environment file

Change to the actual repository root. All paths below are relative to it.
Create the local file once; if present, edit it without overwriting settings:

```bash
cp -n local/glue/.env.example local/glue/.env
```

Set these values in `local/glue/.env`, replacing `ACCOUNT_ID` locally:

```dotenv
AWS_PROFILE=pl-dev-local
AWS_REGION=ap-south-1
PL_ENV=dev
PL_STREAM_NAME=pl-dev-usage-stream
PL_DATA_BUCKET=pl-dev-data-ACCOUNT_ID
PL_WORKGROUP_NAME=pl-dev-workgroup
PL_DATABASE=pageledger
GLUE_GENERATION=local-001
GLUE_PROCESSING_VERSION=v1
GLUE_IMAGE=public.ecr.aws/glue/aws-glue-libs:5.0.10
```

The warehouse fields reserve Phase-2 settings; they do not create a warehouse.
Authentication comes from the mounted profile, so access keys and tokens do
not belong in this file. Check that it is ignored:

```bash
git check-ignore local/glue/.env
```

Expected output is its path. Resolve ignore settings before staging changes
if the command reports no match.

## 4. Define the Compose helper

From the repository root, define this Bash function. Define it again in each
new terminal:

```bash
dc() {
  docker compose \
    --env-file local/glue/.env \
    -f local/glue/docker-compose.yml \
    "$@"
}
```

Explicit `--env-file` supplies interpolation values such as `${AWS_PROFILE}`
and `${PL_DATA_BUCKET}`. The service's `env_file:` entry alone does not supply
these values. Exported host variables take precedence; remove unintended
host overrides if unexpected values reach the container.

Check the selected image:

```bash
dc config --images
```

Expected: `pageledger-glue-local:5.0`, built from the pinned Glue 5.0 base image.

## 5. Pull and start the runtime

```bash
dc build --pull
dc up -d
dc ps
```

The first build pulls the Glue base image (several gigabytes) and creates a
local image with a named `hadoop` user. Its default UID and GID are 1000;
if `id -u` or `id -g` on the host differs, set `GLUE_UID` and `GLUE_GID`
in `local/glue/.env`, then rebuild and recreate the container.
`glue-local` should remain
running. It is idle until a Spark command executes.

The application UI is available at <http://localhost:4040> while Spark runs.
If that port is occupied inside the container, check the Spark logs for a
fallback port from 4041–4056. The optional history UI port 18080 is also
published, but the history server and event logging must be configured and
started separately. All ports bind to localhost only.

The service mounts `glue/`, `src/` and `docs/` read-only under
`/home/hadoop/workspace/`. Edit code on the host. AWS profiles are mounted
separately and must stay out of project files.

## 6. Verify Glue libraries, identity and S3

```bash
dc exec glue-local bash -lc \
  'python3.11 -c "import awsglue, pyspark; print(pyspark.__version__)"'
```

Expect Spark `3.5.4` or its Amazon build variant. Check container identity:

```bash
dc exec glue-local bash -lc \
  'python3.11 -c "import boto3; r=boto3.client(\"sts\").get_caller_identity(); print(r[\"Account\"], r[\"Arn\"])"'
```

Check bucket metadata and an allowed prefix:

```bash
dc exec glue-local bash -lc \
  'aws s3api get-bucket-location --bucket "$PL_DATA_BUCKET"'

dc exec glue-local bash -lc \
  'aws s3 ls "s3://$PL_DATA_BUCKET/checkpoints/"'
```

A null location constraint is normal for `ap-south-1`. Empty prefix listings
are valid; commands must complete without access errors. These checks verify
SDK/CLI credentials and basic S3 access. Document 04 separately checks Spark's
credential provider, Kinesis connector and checkpoint writes.

## Troubleshoot the Spark UI

Keep the Spark application running while checking the UI. Find the actual port
in its startup logs (`SparkUI` or `start SparkUI`) and test localhost using that
port; examples below assume 4040. An application that has exited has no live UI.

```bash
dc port glue-local 4040
dc exec glue-local bash -lc 'curl -sS -o /dev/null -w "%{http_code}\n" http://127.0.0.1:4040/'
curl -sS -o /dev/null -w "%{http_code}\n" http://127.0.0.1:4040/
```

`dc port` should show `127.0.0.1:4040`. A redirect (such as HTTP 302) is a
valid response. If the in-container request fails, check Spark's reported port
and whether the query is still running. If it works inside but not on the WSL
host, inspect Docker's port mapping and the container listener. If WSL can
reach the UI but Windows cannot, check Docker Desktop/WSL localhost forwarding.
For an in-container listener check, use `ss -ltn` if `ss` is installed; a UI
bound only to container loopback cannot be reached via Docker's port mapping.
Port 18080 is available only after a separately configured history server is
started; a live application does not start that server automatically.

## Completion checks and shutdown

- [ ] Docker daemon and compatible Compose are available.
- [ ] The expected image is selected and `glue-local` is running.
- [ ] Glue/PySpark imports succeed.
- [ ] Container identity belongs to the intended dev account.
- [ ] Bucket metadata and checkpoint-prefix listing succeed.

Stop the idle runtime when finished:

```bash
dc down
```

This stops local containers; AWS resources remain active. Continue with
[the Kinesis probe](04-kinesis-connectivity.md) once the stream exists.
Local Spark incurs no Glue DPU usage; AWS service charges continue.
[AWS local development reference](https://docs.aws.amazon.com/glue/latest/dg/develop-local-docker-image.html).

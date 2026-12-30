# Keep a named Hadoop user while matching the host owner of mounted AWS files.
ARG GLUE_IMAGE=public.ecr.aws/glue/aws-glue-libs:5.0.10
FROM ${GLUE_IMAGE}

USER root
ARG GLUE_UID=1000
ARG GLUE_GID=1000
# The Glue image SDK must support conditional S3 PutObject requests.
RUN python3.11 -m pip install --no-cache-dir \
    boto3==1.40.0 botocore==1.40.0 s3transfer==0.13.1
RUN set -eux; \
    glue_group="$(id -gn hadoop)"; \
    groupmod --non-unique --gid "${GLUE_GID}" "${glue_group}"; \
    usermod --non-unique --uid "${GLUE_UID}" --gid "${GLUE_GID}" hadoop; \
    chown "${GLUE_UID}:${GLUE_GID}" /home/hadoop; \
    mkdir -p /mnt/s3; \
    chown "${GLUE_UID}:${GLUE_GID}" /mnt/s3; \
    chmod 700 /mnt/s3
USER hadoop

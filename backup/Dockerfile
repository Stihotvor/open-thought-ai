# Nightly backup image. Build context: backup/
# The same image as the service `postgres`: pg_dump must not be older than the server.
FROM postgres:16-alpine
RUN apk add --no-cache curl jq
COPY --chmod=755 backup.sh /usr/local/bin/ota-backup
USER postgres
ENTRYPOINT ["ota-backup"]
CMD ["nightly"]

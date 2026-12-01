FROM bluenviron/mediamtx:1 AS mediamtx

FROM alpine:3.22
RUN apk add --no-cache ca-certificates curl
COPY --from=mediamtx /mediamtx /mediamtx

ENTRYPOINT ["/mediamtx"]

# Build context: the firmware/ directory. IDF 5.5.2 matches dependencies.lock.
FROM espressif/idf:v5.5.2 AS build
WORKDIR /fw
COPY . /fw
# export.sh finds IDF_PATH from its own location. This works in bash, not in sh.
SHELL ["/bin/bash", "-c"]
ARG FW_NAME=open-thought-ai
ARG FW_VERSION=0.1.0
RUN . "$IDF_PATH/export.sh" \
    && idf.py set-target esp32c3 \
    && idf.py build \
    && cd build \
    && python -m esptool --chip esp32c3 merge_bin -o merged.bin @flash_args \
    && python /fw/tools/make_manifest.py --build-dir /fw/build --out /fw/build/manifest.json \
        --name "$FW_NAME" --version "$FW_VERSION"

FROM python:3.12-slim AS out
RUN mkdir /out
COPY --from=build /fw/build/merged.bin /fw/build/manifest.json /out/
# A new named volume copies this ownership on first mount.
RUN mkdir /firmware && chown 10001:10001 /firmware
USER 10001
CMD ["sh", "-c", "cp /out/merged.bin /out/manifest.json /firmware/"]

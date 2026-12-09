# Debian 13 (trixie) aarch64, come il Pi.
FROM arm64v8/debian:trixie
RUN apt-get update && apt-get install -y --no-install-recommends g++ libc6-dev git ca-certificates lv2-dev libjack-jackd2-dev libasound2-dev \
 && rm -rf /var/lib/apt/lists/*

# Cross-compilazione: Debian 13 (trixie) amd64 con il compilatore aarch64 e le librerie arm64 di trixie (come il Pi), niente qemu.
FROM --platform=linux/amd64 debian:trixie
RUN dpkg --add-architecture arm64 && apt-get update && apt-get install -y --no-install-recommends \
    build-essential autoconf automake libtool pkg-config gettext autopoint intltool autoconf-archive curl ca-certificates patch gcc-aarch64-linux-gnu g++-aarch64-linux-gnu libc6-dev-arm64-cross binutils-aarch64-linux-gnu libjack-jackd2-dev:arm64 libasound2-dev:arm64 \
 && rm -rf /var/lib/apt/lists/*

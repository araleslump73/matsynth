# Cross-compilazione: il compilatore e le prove girano a velocita' nativa (amd64); i binari escono per il Pi (arm64, Bookworm,
# stessa glibc del Pi). Niente qemu.
FROM --platform=linux/amd64 debian:bookworm
RUN dpkg --add-architecture arm64 && apt-get update && apt-get install -y --no-install-recommends \
        gcc libc6-dev gcc-aarch64-linux-gnu libc6-dev-arm64-cross binutils-aarch64-linux-gnu \
        libjack-jackd2-dev:arm64 libopus-dev:arm64 && rm -rf /var/lib/apt/lists/*

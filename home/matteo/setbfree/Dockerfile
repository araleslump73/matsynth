# Debian 13 (trixie) aarch64, come il Pi: stesse librerie del pacchetto setbfree 0.8.13+ds-1.
FROM arm64v8/debian:trixie
RUN sed -i 's/^Types: deb$/Types: deb deb-src/' /etc/apt/sources.list.d/debian.sources \
 && apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev make pkg-config patch dpkg-dev libjack-jackd2-dev ca-certificates \
 && rm -rf /var/lib/apt/lists/*

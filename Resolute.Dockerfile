FROM docker.io/library/ubuntu@sha256:d66b366dac61b575bee2aef07e9c26e8070096fbe84a3d4d3eb0da069b5d76db
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates dpkg-dev g++ gcc git gnupg gpgv libapt-pkg-dev libarchive-dev libssl-dev libxft2 libfontconfig1 libfreetype6 libx11-6 libxrender1 libxext6 procps systemd python3 && rm -rf /var/lib/apt/lists/*

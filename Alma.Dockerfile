FROM docker.io/library/almalinux@sha256:974135fa35c47f8406ae9f81e8479fe0c372bdd64244a48770848466ceb694ce
RUN dnf -y --setopt=gpgcheck=1 install gcc binutils glibc-devel findutils procps-ng && dnf clean all

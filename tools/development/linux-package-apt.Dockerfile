# Disposable regression dependencies, never a distributed application runtime.
FROM python@sha256:51dafde81dbdb6ebde285137a295cf18a47ca95234fe388a343719cb97305b3d
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    gcc g++ pkg-config libarchive-dev libapt-pkg-dev dpkg-dev gnupg gpgv git \
    systemd dbus dbus-user-session libpam-systemd procps \
    xterm pkexec xvfb xauth x11-utils xfonts-base libtk8.6 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt constraints.txt /fixture-dependencies/
RUN python3.14 -m venv /opt/brane-test-python && \
    /opt/brane-test-python/bin/python -m pip install --only-binary=:all: \
    -c /fixture-dependencies/constraints.txt -r /fixture-dependencies/requirements.txt && \
    /opt/brane-test-python/bin/python -m pip check && \
    useradd -m -U -u 10001 -d /brane-second-user -s /bin/bash brane-second-user && \
    chmod 0700 /brane-second-user && mkdir /core /fixture

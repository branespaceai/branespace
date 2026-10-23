# Disposable regression dependencies, never a distributed application runtime.
FROM quay.io/fedora/fedora:44@sha256:b96f024cecbe9515eb049107d2856e7ad923f7aac09a3c90e7a0d52a46fa3454
RUN dnf5 install -y gcc gcc-c++ pkgconf-pkg-config libarchive-devel libdnf5-devel \
    rpm-build rpm-sign gnupg2 createrepo_c python3 python3-pip git \
    systemd systemd-pam dbus-daemon util-linux shadow-utils findutils procps-ng && dnf5 clean all
COPY requirements.txt constraints.txt /fixture-dependencies/
RUN python3 -c 'import sys; assert sys.version_info[:2] == (3, 14)' && \
    python3 -m venv /opt/brane-test-python && \
    /opt/brane-test-python/bin/python -m pip install --only-binary=:all: \
    -c /fixture-dependencies/constraints.txt -r /fixture-dependencies/requirements.txt && \
    /opt/brane-test-python/bin/python -m pip check && \
    useradd -m -U -u 10001 -d /brane-second-user -s /bin/bash brane-second-user && \
    chmod 0700 /brane-second-user && mkdir /core /fixture
# Fedora uses mode 000 for shadow; Ubuntu hosted AppArmor confines unix_chkpwd
# without DAC_OVERRIDE. Root-only reading avoids that cross-distribution conflict
# while preserving real PAM account/session checks inside this offline fixture.
RUN chmod 0600 /etc/shadow
